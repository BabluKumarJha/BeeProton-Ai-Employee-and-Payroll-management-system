"""
Decrypt an encrypted backup (made by backup_database or the admin page).

    python manage.py decrypt_backup backups/hrm_backup_2026-01-01_020000.sqlite3.enc --out restored.sqlite3

Needs the same FIELD_ENCRYPTION_KEYS (.env) that were used for the backup.
"""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from app import crypto


class Command(BaseCommand):
    help = "Decrypt an encrypted BeeProton PeopleDesk backup file."

    def add_arguments(self, parser):
        parser.add_argument("file", help="Encrypted backup (.enc)")
        parser.add_argument("--out", help="Where to write the decrypted file (default: name without .enc)")

    def handle(self, *args, **opts):
        src = Path(opts["file"])
        if not src.is_file():
            raise CommandError(f"File not found: {src}")
        out = Path(opts["out"]) if opts.get("out") else src.with_suffix("") if src.suffix == ".enc" else None
        if out is None:
            raise CommandError("Give --out for files that do not end in .enc")
        if out.exists():
            raise CommandError(f"{out} already exists - choose another --out")
        try:
            crypto.decrypt_file(src, out)
        except ValueError as exc:
            if out.exists():
                out.unlink()
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS(f"Decrypted to {out}. It holds readable personal data - delete it when done."))
