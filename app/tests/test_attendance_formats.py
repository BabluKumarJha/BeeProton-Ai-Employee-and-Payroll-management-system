"""
Attendance import in the public formats: punch-log sheet (CSV / XLSX)
and ZKTeco / eSSL ATTLOG (.dat). The sample files shipped in
static/samples/ must always import cleanly.
"""

import shutil
import tempfile
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from app.models import Attendance, Employee, HRPolicy, Location, PunchLog, ShiftRule
from app.roles import ensure_roles
from app.services.attendance_importer import (
    parse_attendance_file,
    parse_attlog_text,
    parse_punch_sheet,
)

SAMPLES = Path(settings.BASE_DIR) / "static" / "samples"


class ParserTests(TestCase):
    def test_attlog_sample(self):
        records, problems, label = parse_attendance_file(str(SAMPLES / "attendance_attlog_sample.dat"))
        self.assertEqual(label, "ZKTeco / eSSL ATTLOG")
        self.assertEqual(problems, [])
        self.assertEqual(len(records), 30)
        first = records[0]
        self.assertEqual(first["code"], "1005")
        self.assertEqual(first["time"], datetime(2026, 12, 1, 7, 56))
        self.assertEqual(first["direction"], "IN")

    def test_attlog_states(self):
        text = "1\t2026-12-01 09:00:00\t0\t1\t0\t0\n1\t2026-12-01 13:00:00\t2\t1\n1\t2026-12-01 13:30:00\t3\n1\t2026-12-01 18:00:00\t1"
        records, problems = parse_attlog_text(text)
        self.assertEqual([r["direction"] for r in records], ["IN", "OUT", "IN", "OUT"])
        self.assertEqual(problems, [])

    def test_attlog_bad_line_reported(self):
        records, problems = parse_attlog_text("1\t2026-12-01 09:00:00\t0\nnot a punch line")
        self.assertEqual(len(records), 1)
        self.assertEqual(len(problems), 1)

    def test_punch_log_csv_and_xlsx_samples(self):
        for name in ("attendance_punch_log_sample.csv", "attendance_punch_log_sample.xlsx"):
            records, problems, label = parse_attendance_file(str(SAMPLES / name))
            self.assertEqual(label, "Punch-log sheet", name)
            self.assertEqual(problems, [], name)
            self.assertEqual(len(records), 30, name)
            self.assertIn(records[0]["direction"], {"IN", "OUT"})

    def test_alias_headers_and_single_datetime_column(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "export.csv"
        path.write_text("Daily punches\nUser ID;Punch Time;Check Type\n0042;01/12/2026 09:05;Check-In\n0042;01/12/2026 18:10;C/Out\n")
        records, problems = parse_punch_sheet(str(path))
        self.assertEqual(problems, [])
        self.assertEqual(records[0]["code"], "0042")
        self.assertEqual(records[0]["time"], datetime(2026, 12, 1, 9, 5))
        self.assertEqual([r["direction"] for r in records], ["IN", "OUT"])

    def test_csv_without_header_that_is_attlog(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "log.csv"
        path.write_text("7,2026-12-01 09:00:00,0,1,0\n7,2026-12-01 18:00:00,1,1,0\n")
        records, _problems, label = parse_attendance_file(str(path))
        self.assertEqual(label, "ZKTeco / eSSL ATTLOG")
        self.assertEqual(len(records), 2)

    def test_missing_columns_explained(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        path = tmp / "wrong.csv"
        path.write_text("name,amount\nA,1\n")
        with self.assertRaisesMessage(ValueError, "emp_id"):
            parse_punch_sheet(str(path))


class ImportViewTests(TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        media = override_settings(MEDIA_ROOT=self.tmp)
        media.enable()
        self.addCleanup(media.disable)

        ensure_roles()
        HRPolicy.get_solo()
        shift = ShiftRule.objects.create(
            code="GS", name="General", shift_start=time(10, 0), shift_end=time(19, 0),
            required_hours=9, concession_minutes=15, weekly_off_day=6, weekly_off_is_fixed=True,
        )
        loc = Location.objects.create(name="Main Office")
        for code, name in (("1001", "Aarav"), ("1002", "Diya")):
            Employee.objects.create(
                emp_id=code, name=name, joining_date=date(2025, 1, 1), mobile_number="1",
                ctc_pm=Decimal("30000"), designation="Staff", location=loc, shift_rule=shift,
            )
        self.user = get_user_model().objects.create_superuser("boss", "b@example.com", "pw-12345-xyz")
        self.client.force_login(self.user)

    def upload(self, name):
        data = (SAMPLES / name).read_bytes()
        return self.client.post(
            reverse("app:attendance_import"),
            {"file": SimpleUploadedFile(name, data)},
            follow=True,
        )

    def test_attlog_upload_builds_attendance_and_is_idempotent(self):
        r = self.upload("attendance_attlog_sample.dat")
        self.assertContains(r, "ZKTeco / eSSL ATTLOG imported")
        rec = Attendance.objects.get(employee__emp_id="1001", attendance_date=date(2026, 12, 1))
        self.assertEqual(rec.in_time, time(9, 52))
        self.assertEqual(rec.out_time, time(18, 7))
        self.assertEqual(rec.status, "P")
        self.assertTrue(PunchLog.objects.filter(source=PunchLog.Source.FILE).exists())

        stored = PunchLog.objects.count()
        r = self.upload("attendance_attlog_sample.dat")
        self.assertContains(r, "0 new punch(es)")
        self.assertEqual(PunchLog.objects.count(), stored)

    def test_unknown_codes_are_reported_and_kept(self):
        r = self.upload("attendance_punch_log_sample.csv")
        self.assertContains(r, "Punch-log sheet imported")
        self.assertTrue(PunchLog.objects.filter(employee__isnull=True, employee_code="1005").exists())

    def test_wrong_extension_refused(self):
        r = self.client.post(
            reverse("app:attendance_import"),
            {"file": SimpleUploadedFile("report.pdf", b"%PDF-1.4")},
        )
        self.assertContains(r, "ZKTeco / eSSL ATTLOG .dat file")
        self.assertFalse(PunchLog.objects.exists())
