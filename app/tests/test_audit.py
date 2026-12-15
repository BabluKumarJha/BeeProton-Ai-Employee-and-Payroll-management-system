"""Change history + backup & download (superuser only)."""

import io
import shutil
import tempfile
from datetime import date, time
from decimal import Decimal
from pathlib import Path

from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from django.core.management import call_command

from app import crypto
from app.models import (
    Attendance,
    AuditLog,
    DataBackup,
    Employee,
    HRPolicy,
    Location,
    Payroll,
)
from app.roles import ensure_roles
from app.services.hr_rules import evaluate_day


class AuditBase(TestCase):
    def setUp(self):
        ensure_roles()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.boss = User.objects.create_superuser("boss", "b@x.com", "pw12345")
        # HR manager with EVERY permission and admin access - still not a superuser
        self.hr = User.objects.create_user("hrmanager", "h@x.com", "pw12345", is_staff=True)
        self.hr.groups.add(Group.objects.get(name="HR Manager"))
        self.hr.user_permissions.set(Permission.objects.all())
        self.loc = Location.objects.create(name="Audit Shop", location_type="OUTLET")
        self.emp = Employee.objects.create(
            emp_id="A1", name="Audit Person", joining_date=date(2024, 1, 1),
            mobile_number="9000000010", ctc_pm=Decimal("20000"), designation="Cashier", location=self.loc,
        )


class ChangeHistoryTests(AuditBase):
    def test_edit_in_hr_panel_records_who_and_old_new(self):
        self.client.force_login(self.hr)
        url = reverse("app:employee_edit", args=[self.emp.pk])
        form = self.client.get(url).context["form"]
        data = {k: ("" if v is None else v) for k, v in form.initial.items() if k in form.fields}
        data.update({"ctc_pm": "22000", "designation": "Senior Cashier", "joining_date": "2024-01-01",
                     "location": self.loc.pk, "shift_rule": "", "date_of_birth": "", "exit_date": ""})
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        log = AuditLog.objects.filter(action="UPDATE", model_label="app.employee", object_id=str(self.emp.pk)).latest("id")
        self.assertEqual(log.username, "hrmanager")
        self.assertEqual(log.changes["CTC per month"], ["20000", "22000"])
        self.assertEqual(log.changes["Designation"], ["Cashier", "Senior Cashier"])
        self.assertEqual(log.path, url)

    def test_create_and_delete_logged(self):
        self.assertTrue(AuditLog.objects.filter(action="CREATE", model_label="app.employee", object_id=str(self.emp.pk)).exists())
        pk = self.loc.pk
        loc2 = Location.objects.create(name="Temp")
        loc2.delete()
        self.assertTrue(AuditLog.objects.filter(action="DELETE", object_repr="Temp").exists())
        self.assertTrue(Location.objects.filter(pk=pk).exists())

    def test_passwords_never_stored(self):
        self.emp.mobile_number = "9123456780"
        self.emp.current_address = "Flat 12, Secret Street"
        self.emp.save()
        log = AuditLog.objects.filter(model_label="app.employee", object_id=str(self.emp.pk)).latest("id")
        self.assertNotIn("9123456780", str(log.changes))
        self.assertNotIn("Secret Street", str(log.changes))
        self.assertIn("(hidden)", str(log.changes))
        self.boss.set_password("NewPass999")
        self.boss.save()
        log = AuditLog.objects.filter(model_label="auth.user", object_id=str(self.boss.pk)).latest("id")
        self.assertNotIn("NewPass999", str(log.changes))
        self.assertNotIn("pbkdf2", str(log.changes))

    def test_login_and_failed_login(self):
        self.client.post(reverse("app:login"), {"username": "hrmanager", "password": "wrong"})
        self.assertTrue(AuditLog.objects.filter(action="LOGIN_FAILED", object_repr="hrmanager").exists())
        self.client.post(reverse("app:login"), {"username": "hrmanager", "password": "pw12345"})
        self.assertTrue(AuditLog.objects.filter(action="LOGIN", username="hrmanager").exists())

    def test_group_membership_change_logged(self):
        self.hr.groups.remove(Group.objects.get(name="HR Manager"))
        log = AuditLog.objects.filter(model_label="auth.user", object_id=str(self.hr.pk)).latest("id")
        self.assertIn("HR Manager", str(log.changes))

    def test_attendance_import_rows_not_logged_but_manual_fix_is(self):
        HRPolicy.get_solo()
        before = AuditLog.objects.count()
        values = evaluate_day(self.emp, date(2026, 11, 2), "P", time(10, 0), time(20, 0))
        rec = Attendance.objects.create(employee=self.emp, attendance_date=date(2026, 11, 2), **values)
        self.assertEqual(AuditLog.objects.count(), before)
        rec.status = "A"
        rec.manual_override = True
        rec.save()
        self.assertTrue(AuditLog.objects.filter(model_label="app.attendance", object_id=str(rec.pk)).exists())

    def test_bulk_mark_paid_logged(self):
        Payroll.objects.create(employee=self.emp, year=2026, month=10, status=Payroll.Status.GENERATED)
        self.client.force_login(self.boss)
        self.client.post(reverse("app:payroll_mark_paid_bulk"), {"scope": "filter", "month": "10", "year": "2026"})
        log = AuditLog.objects.filter(action="ACTION", model_label="app.payroll").latest("id")
        self.assertIn("A1 10/2026", log.note)
        self.assertEqual(log.username, "boss")


class SuperuserOnlyTests(AuditBase):
    def setUp(self):
        super().setUp()
        cm = override_settings(HRM_BACKUP_DIR=self.tmp)
        cm.enable()
        self.addCleanup(cm.disable)

    def test_hr_manager_cannot_see_history_or_backups(self):
        self.client.force_login(self.hr)
        for name in ("admin:app_auditlog_changelist", "admin:app_databackup_changelist",
                     "admin:app_databackup_excel", "admin:app_databackup_json"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)
        self.assertEqual(self.client.post(reverse("admin:app_databackup_create")).status_code, 403)
        self.assertFalse(DataBackup.objects.exists())
        index = self.client.get(reverse("admin:index")).content.decode()
        self.assertNotIn("Change history", index)
        self.assertNotIn("Data backup", index)
        # nor in the HR panel sidebar
        self.assertNotIn("Audit Trail", self.client.get(reverse("app:payroll")).content.decode())

    def test_history_cannot_be_edited_even_by_superuser(self):
        self.client.force_login(self.boss)
        log = AuditLog.objects.first()
        self.assertEqual(self.client.post(reverse("admin:app_auditlog_delete", args=[log.pk]), {"post": "yes"}).status_code, 403)
        self.assertTrue(AuditLog.objects.filter(pk=log.pk).exists())


class BackupTests(TransactionTestCase):
    """Real database backup (needs autocommit, like the running app)."""

    def setUp(self):
        ensure_roles()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        cm = override_settings(HRM_BACKUP_DIR=self.tmp)
        cm.enable()
        self.addCleanup(cm.disable)
        self.boss = User.objects.create_superuser("boss", "b@x.com", "pw12345")
        Employee.objects.create(
            emp_id="B1", name="Backup Person", joining_date=date(2024, 1, 1),
            mobile_number="9000000011", ctc_pm=Decimal("20000"), designation="Cashier",
        )

    def test_superuser_backup_and_downloads(self):
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get(reverse("admin:app_auditlog_changelist")).status_code, 200)
        self.assertEqual(self.client.get(reverse("admin:app_databackup_changelist")).status_code, 200)

        self.client.post(reverse("admin:app_databackup_create"), {"note": "before month end"})
        backup = DataBackup.objects.get()
        self.assertTrue((Path(self.tmp) / backup.file_name).exists())
        self.assertGreater(backup.size_bytes, 0)

        r = self.client.get(reverse("admin:app_databackup_download", args=[backup.pk]))
        self.assertEqual(r.status_code, 200)
        data = b"".join(r.streaming_content)
        # Backups are encrypted on disk and in the download ...
        self.assertTrue(data.startswith(crypto.FILE_MAGIC))
        self.assertNotIn(b"SQLite format 3", data[:4096])
        self.assertNotIn(b"Backup Person", data)
        # ... and decrypt back to a working SQLite database.
        out = Path(self.tmp) / "restored.sqlite3"
        call_command("decrypt_backup", str(Path(self.tmp) / backup.file_name), "--out", str(out), stdout=io.StringIO())
        self.assertTrue(out.read_bytes().startswith(b"SQLite format 3"))

        r = self.client.get(reverse("admin:app_databackup_excel"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"PK"))
        r = self.client.get(reverse("admin:app_databackup_json"))
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'"app.employee"', r.content)

        self.assertEqual(AuditLog.objects.filter(action="BACKUP", username="boss").count(), 4)

    def test_scheduled_backup_command_keeps_n(self):
        from django.core.management import call_command

        for _ in range(3):
            call_command("backup_database", "--keep", "2", stdout=io.StringIO())
        self.assertEqual(DataBackup.objects.filter(kind="AUTO").count(), 2)
        self.assertEqual(len(list(Path(self.tmp).glob("*.sqlite3.enc"))), 2)
        self.assertEqual(len(list(Path(self.tmp).glob("*.sqlite3"))), 0)  # no plain copy left behind
