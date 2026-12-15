"""
Data backup & download (superuser only - Django admin -> Data backup & download).

* create_backup()  - a full copy of the database, ENCRYPTED with the keys in
                     .env, saved in the "backups" folder (BACKUP_DIR).
                     SQLite: online copy of the database file (.sqlite3.enc).
                     PostgreSQL / MySQL: full JSON dump (.json.enc).
* export_excel()   - all BeeProton PeopleDesk data as one Excel file (one sheet per table).
* export_json()    - all data as JSON (Django dumpdata format).

Backups are useless without FIELD_ENCRYPTION_KEYS - keep a copy of the .env
file somewhere safe (NOT next to the backups).

Restore:
    python manage.py decrypt_backup backups/hrm_backup_....sqlite3.enc --out restored.sqlite3
    (stop the server, replace db.sqlite3 with restored.sqlite3, start again)
    JSON backups: decrypt, then `python manage.py loaddata restored.json`

Scheduled backup (Windows Task Scheduler / cron):
    python manage.py backup_database --keep 30
"""

import io
import json
import os
import sqlite3
import tempfile
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from app import crypto


def backup_dir():
    path = Path(getattr(settings, "HRM_BACKUP_DIR", settings.BASE_DIR / "backups"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def backup_path(record):
    """Absolute path of a DataBackup file (never outside the backup folder)."""
    path = (backup_dir() / Path(record.file_name).name).resolve()
    if path.parent != backup_dir().resolve():
        raise ValueError("Invalid backup file name.")
    return path


def _sqlite_copy(target):
    connection.ensure_connection()
    db_name = str(connection.settings_dict.get("NAME") or "")
    dest = sqlite3.connect(str(target))
    try:
        if connection.in_atomic_block and db_name and "memory" not in db_name:
            # Inside a transaction: read the file with its own connection.
            src = sqlite3.connect(db_name, timeout=30)
            try:
                src.backup(dest)
            finally:
                src.close()
        else:
            connection.connection.backup(dest)
    finally:
        dest.close()


def _json_dump(target):
    call_command(
        "dumpdata",
        exclude=["contenttypes", "auth.permission", "sessions", "admin.logentry", "app.punchsyncrun"],
        natural_foreign=True,
        natural_primary=True,
        output=str(target),
        verbosity=0,
    )


def create_backup(username="", kind="MANUAL", note=""):
    """Encrypted copy of the live database in the backups folder. Returns the DataBackup row."""
    from app.models import DataBackup

    stamp = timezone.localtime().strftime("%Y-%m-%d_%H%M%S")
    ext = ".sqlite3" if connection.vendor == "sqlite" else ".json"
    name = f"hrm_backup_{stamp}{ext}.enc"
    target = backup_dir() / name
    counter = 1
    while target.exists():
        name = f"hrm_backup_{stamp}_{counter}{ext}.enc"
        target = backup_dir() / name
        counter += 1

    fd, plain_path = tempfile.mkstemp(suffix=ext, prefix="hrm_backup_", dir=backup_dir())
    os.close(fd)
    try:
        if ext == ".sqlite3":
            _sqlite_copy(plain_path)
        else:
            _json_dump(plain_path)
        crypto.encrypt_file(plain_path, target)
    finally:
        try:
            os.remove(plain_path)
        except OSError:
            pass
    try:
        os.chmod(target, 0o600)
    except OSError:
        pass

    return DataBackup.objects.create(
        file_name=name,
        size_bytes=target.stat().st_size,
        kind=kind,
        created_by=username,
        note=note,
    )


def prune_backups(keep, kind="AUTO"):
    """Keep only the newest `keep` backups of this kind. Returns number removed."""
    from app.models import DataBackup

    removed = 0
    for record in DataBackup.objects.filter(kind=kind).order_by("-created_at")[keep:]:
        try:
            backup_path(record).unlink(missing_ok=True)
        except OSError:
            continue
        record.delete()
        removed += 1
    return removed


# ---------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------

EXCLUDE_MODELS = {"app.punchlog", "app.punchsyncrun"}  # very large, raw device data
SECRET_COLUMNS = {"password", "mobile_hash", "emergency_hash"}


def _cell(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.replace(tzinfo=None)
    if isinstance(value, (date, time)):
        return value
    if isinstance(value, timedelta):
        minutes = int(value.total_seconds() // 60)
        return f"{minutes // 60}:{minutes % 60:02d}"
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    if isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def export_excel():
    """All BeeProton PeopleDesk tables (and user accounts, without passwords) as an .xlsx file."""
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    wb.remove(wb.active)
    models = list(apps.get_app_config("app").get_models()) + [
        apps.get_model("auth", "User"), apps.get_model("auth", "Group"),
    ]
    used = set()
    for model in models:
        if model._meta.label_lower in EXCLUDE_MODELS:
            continue
        title = str(model._meta.verbose_name_plural).title()[:31].replace("/", "-").replace("&", "and")
        base, n = title, 2
        while title in used:
            title = f"{base[:28]}_{n}"
            n += 1
        used.add(title)
        ws = wb.create_sheet(title)

        fields = [f for f in model._meta.concrete_fields if f.name not in SECRET_COLUMNS]
        ws.append([str(f.verbose_name)[:1].upper() + str(f.verbose_name)[1:] for f in fields])
        for cell in ws[1]:
            cell.font = Font(bold=True)
        related = [f.name for f in fields if f.is_relation]
        for obj in model._default_manager.select_related(*related).iterator(chunk_size=2000):
            row = []
            for f in fields:
                if f.is_relation:
                    target = getattr(obj, f.name, None)
                    row.append(str(target) if target is not None else None)
                else:
                    row.append(_cell(f.value_from_object(obj)))
            ws.append(row)
        ws.freeze_panes = "A2"

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def export_json():
    """Full data dump (dumpdata format - includes password hashes, keep it safe)."""
    out = io.StringIO()
    call_command(
        "dumpdata", "app", "auth.user", "auth.group",
        exclude=["app.punchsyncrun"],
        natural_foreign=True, indent=1, stdout=out,
    )
    return out.getvalue().encode("utf-8")
