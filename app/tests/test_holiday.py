"""
Holiday calendar: list / add / import / export.

Run with:  python manage.py test app
"""

import io
from datetime import date, time
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from app.models import Attendance, Employee, Holiday, HRPolicy, Location, ShiftRule
from app.roles import DATA_SCIENTIST, HR_EXECUTIVE, ensure_roles
from app.services.holiday_importer import parse_date_value, parse_holiday_file, save_holiday_rows


def csv_file(text, name="holidays.csv"):
    return SimpleUploadedFile(name, text.encode("utf-8"), content_type="text/csv")


def xlsx_file(rows, name="holidays.xlsx"):
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile(name, buf.getvalue())


class HolidayBase(TestCase):
    def setUp(self):
        ensure_roles()
        HRPolicy.get_solo()
        self.branch_a = Location.objects.create(name="Branch A")
        self.branch_b = Location.objects.create(name="Branch B")
        self.admin = User.objects.create_superuser("boss", "b@x.com", "pw")


class HolidayParserTests(HolidayBase):
    def test_date_formats(self):
        self.assertEqual(parse_date_value("26-01-2026"), date(2026, 1, 26))
        self.assertEqual(parse_date_value("05/03/2026"), date(2026, 3, 5))  # day first
        self.assertEqual(parse_date_value("2026-03-05"), date(2026, 3, 5))
        self.assertEqual(parse_date_value("26 Jan 2026"), date(2026, 1, 26))
        self.assertEqual(parse_date_value("26th January", default_year=2027), date(2027, 1, 26))
        self.assertEqual(parse_date_value(46048), date(2026, 1, 26))  # Excel serial
        self.assertIsNone(parse_date_value("tomorrow-ish"))

    def test_csv_with_title_row_and_locations(self):
        rows, errors = parse_holiday_file(csv_file(
            "Holiday List 2026,,,\n"
            "Sr,Date,Day,Holiday Name,Location,Paid\n"
            "1,26-01-2026,Monday,Republic Day,All,Yes\n"
            "2,04-03-2026,Wednesday,Holi,\"branch a, Branch B\",\n"
            "3,20-10-2026,Tuesday,Diwali,,No\n"
            ",,,,,\n"
            "4,bad,,Oops,,\n"
            "5,21-10-2026,,Govardhan,Unknown Branch,\n"
        ))
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["locations"], [None])
        self.assertEqual(rows[1]["locations"], [self.branch_a, self.branch_b])
        self.assertFalse(rows[2]["is_paid"])
        self.assertEqual(len(errors), 2)
        self.assertIn("not understood", errors[0])
        self.assertIn("Unknown Branch", errors[1])

    def test_xlsx_with_date_cells(self):
        rows, errors = parse_holiday_file(xlsx_file([
            ["Date", "Occasion", "Outlet"],
            [date(2026, 8, 15), "Independence Day", None],
            [date(2026, 10, 2), "Gandhi Jayanti", "Branch B"],
        ]))
        self.assertEqual(errors, [])
        self.assertEqual(rows[0]["date"], date(2026, 8, 15))
        self.assertEqual(rows[1]["locations"], [self.branch_b])

    def test_missing_header(self):
        from app.services.holiday_importer import HolidayImportError

        with self.assertRaises(HolidayImportError):
            parse_holiday_file(csv_file("a,b\n1,2\n"))

    def test_reimport_does_not_duplicate(self):
        rows, _ = parse_holiday_file(csv_file("Date,Holiday\n26-01-2026,Republic Day\n"))
        first = save_holiday_rows(rows)
        second = save_holiday_rows(rows)
        self.assertEqual(first["created"], 1)
        self.assertEqual(second["created"], 0)
        self.assertEqual(second["unchanged"], 1)
        self.assertEqual(Holiday.objects.count(), 1)

        rows, _ = parse_holiday_file(csv_file("Date,Holiday\n26-01-2026,Gantantra Diwas\n"))
        kept = save_holiday_rows(rows, update_existing=False)
        self.assertEqual(kept["updated"], 0)
        self.assertEqual(Holiday.objects.get().name, "Republic Day")
        changed = save_holiday_rows(rows, update_existing=True)
        self.assertEqual(changed["updated"], 1)
        self.assertEqual(Holiday.objects.get().name, "Gantantra Diwas")


class HolidayViewTests(HolidayBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)
        shift = ShiftRule.objects.create(
            code="HO", name="HO", shift_start=time(10), shift_end=time(19),
            required_hours=9, weekly_off_day=6, weekly_off_is_fixed=True,
        )
        self.emp = Employee.objects.create(
            emp_id="T1", name="Test", joining_date=date(2024, 1, 1),
            mobile_number="9999999999", ctc_pm=Decimal("30000"),
            designation="Cashier", location=self.branch_a, shift_rule=shift,
        )

    def test_list_page(self):
        Holiday.objects.create(holiday_date=date(2026, 1, 26), name="Republic Day")
        Holiday.objects.create(holiday_date=date(2026, 3, 4), name="Holi", location=self.branch_b)
        r = self.client.get(reverse("app:holiday_list") + "?year=2026")
        self.assertContains(r, 'fw-semibold">Holi<')
        self.assertContains(r, "Import Holiday List")
        self.assertContains(r, "Add Holiday")
        # Branch A filter shows company-wide + Branch A only.
        r = self.client.get(reverse("app:holiday_list") + f"?year=2026&location={self.branch_a.pk}")
        self.assertContains(r, "Republic Day")
        self.assertNotContains(r, 'fw-semibold">Holi<')

    def test_add_single_and_recalculate_attendance(self):
        day = date(2026, 1, 26)
        Attendance.objects.create(employee=self.emp, attendance_date=day, status="A", raw_status="A")
        r = self.client.post(reverse("app:holiday_add"), {
            "holiday_date": "2026-01-26", "name": "Republic Day",
            "is_paid": "on", "recalculate": "on",
        })
        self.assertEqual(r.status_code, 302)
        h = Holiday.objects.get()
        self.assertIsNone(h.location)
        self.assertEqual(Attendance.objects.get().status, "H")

        # Same date + all locations again -> rejected.
        r = self.client.post(reverse("app:holiday_add"), {"holiday_date": "2026-01-26", "name": "Dup"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "already exists")
        self.assertEqual(Holiday.objects.count(), 1)

        # Deleting turns attendance back.
        self.client.post(reverse("app:holiday_delete", args=[h.pk]), {"recalculate": "1"})
        self.assertEqual(Attendance.objects.get().status, "A")

    def test_add_for_several_locations(self):
        self.client.post(reverse("app:holiday_add"), {
            "holiday_date": "2026-03-04", "name": "Holi",
            "locations": [self.branch_a.pk, self.branch_b.pk], "is_paid": "on",
        })
        self.assertEqual(Holiday.objects.filter(name="Holi").count(), 2)

    def test_import_view(self):
        r = self.client.post(reverse("app:holiday_import"), {
            "file": csv_file("Date,Holiday Name,Location\n26-01-2026,Republic Day,\n15-08-2026,Independence Day,Branch A\nxx,Bad,\n"),
            "update_existing": "on",
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Holiday.objects.count(), 2)
        page = self.client.get(r.url)
        self.assertContains(page, "Import report")
        self.assertContains(page, "1 skipped")

    def test_import_rejects_other_files(self):
        r = self.client.post(reverse("app:holiday_import"), {
            "file": SimpleUploadedFile("x.pdf", b"%PDF"),
        })
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Holiday.objects.count(), 0)

    def test_edit_and_bulk_delete(self):
        a = Holiday.objects.create(holiday_date=date(2026, 1, 26), name="RD")
        b = Holiday.objects.create(holiday_date=date(2026, 8, 15), name="ID")
        self.client.post(reverse("app:holiday_edit", args=[a.pk]), {
            "holiday_date": "2026-01-26", "name": "Republic Day", "location": "", "is_paid": "on",
        })
        a.refresh_from_db()
        self.assertEqual(a.name, "Republic Day")
        self.client.post(reverse("app:holiday_bulk_delete"), {"ids": [a.pk, b.pk]})
        self.assertEqual(Holiday.objects.count(), 0)

    def test_template_and_export_are_reimportable(self):
        r = self.client.get(reverse("app:holiday_template"))
        wb = load_workbook(io.BytesIO(r.content))
        self.assertEqual([c.value for c in wb["Holidays"][1]], ["Date", "Holiday Name", "Location", "Paid"])

        Holiday.objects.create(holiday_date=date(2026, 1, 26), name="Republic Day")
        Holiday.objects.create(holiday_date=date(2026, 3, 4), name="Holi", location=self.branch_b, is_paid=False)
        r = self.client.get(reverse("app:holiday_export") + "?year=2026")
        Holiday.objects.all().delete()
        rows, errors = parse_holiday_file(SimpleUploadedFile("h.xlsx", r.content))
        self.assertEqual(errors, [])
        save_holiday_rows(rows)
        self.assertEqual(Holiday.objects.count(), 2)
        self.assertFalse(Holiday.objects.get(name="Holi").is_paid)


class HolidayPermissionTests(HolidayBase):
    def _user(self, group):
        u = User.objects.create_user(group.replace(" ", ""), password="pw")
        u.groups.add(Group.objects.get(name=group))
        self.client.force_login(u)
        return u

    def test_data_scientist_read_only(self):
        self._user(DATA_SCIENTIST)
        r = self.client.get(reverse("app:holiday_list"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Import Holiday List")
        r = self.client.post(reverse("app:holiday_add"), {"holiday_date": "2026-01-26", "name": "X"})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Holiday.objects.count(), 0)

    def test_hr_executive_can_add_but_not_delete(self):
        self._user(HR_EXECUTIVE)
        self.client.post(reverse("app:holiday_add"), {"holiday_date": "2026-01-26", "name": "X"})
        h = Holiday.objects.get()
        r = self.client.post(reverse("app:holiday_delete", args=[h.pk]))
        self.assertEqual(r.status_code, 403)
