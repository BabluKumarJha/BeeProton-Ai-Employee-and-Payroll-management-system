"""
Work from home (head office / office staff only).

Run:  python manage.py test app.tests.test_wfh
"""

from datetime import date, time
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from unittest import mock

from app.models import (
    Attendance, Employee, HRPolicy, LeaveRequest, Location, PunchLog, WFHDayLog, WorkFromHome,
)
from app.roles import HR_EXECUTIVE, DATA_SCIENTIST, ensure_roles
from app.services.hr_rules import evaluate_day, sync_wfh_day, sync_wfh_to_attendance

WED = date(2026, 12, 2)
THU = date(2026, 12, 3)
SUN = date(2026, 12, 6)


class WFHBase(TestCase):
    def setUp(self):
        # Fixed "today" (Wednesday 2 Dec 2026) so the tests don't depend on the real date.
        patcher = mock.patch("django.utils.timezone.localdate", return_value=WED)
        patcher.start()
        self.addCleanup(patcher.stop)
        ensure_roles()
        self.policy = HRPolicy.get_solo()
        self.office = Location.objects.create(
            name="Head Office", location_type="HO",
            opening_time=time(10, 0), closing_time=time(19, 0),
        )
        self.shop = Location.objects.create(name="Shop A", location_type="OUTLET", opening_time=time(7, 0))
        self.ho = Employee.objects.create(
            emp_id="H1", name="Office Person", joining_date=date(2024, 1, 1),
            mobile_number="9000000002", ctc_pm=Decimal("31000"), designation="Accounts",
            location=self.office,
        )
        self.ops = Employee.objects.create(
            emp_id="O1", name="Outlet Person", joining_date=date(2024, 1, 1),
            mobile_number="9000000001", ctc_pm=Decimal("20000"), designation="Counter Sales",
            location=self.shop,
        )

    def wfh(self, emp=None, start=WED, end=WED, day_type="FULL", status="APPROVED"):
        return WorkFromHome.objects.create(
            employee=emp or self.ho, start_date=start, end_date=end,
            day_type=day_type, reason="Test", status=status,
        )

    def day(self, d, i=None, o=None, emp=None, status=""):
        return evaluate_day(emp or self.ho, d, status, i, o, policy=self.policy)


class WFHModelTests(WFHBase):
    def test_outlet_staff_cannot_get_wfh(self):
        with self.assertRaises(ValidationError) as ctx:
            self.wfh(emp=self.ops)
        self.assertIn("employee", ctx.exception.message_dict)

    def test_overlapping_requests_blocked(self):
        self.wfh(start=WED, end=THU)
        with self.assertRaises(ValidationError):
            self.wfh(start=THU, end=THU, status="PENDING")

    def test_rejected_request_does_not_block(self):
        self.wfh(status="REJECTED")
        self.wfh(status="PENDING")  # no error

    def test_overlap_with_leave_blocked(self):
        LeaveRequest.objects.create(
            employee=self.ho, start_date=WED, end_date=WED, reason="x", status="APPROVED",
        )
        with self.assertRaises(ValidationError):
            self.wfh()


class WFHRuleTests(WFHBase):
    """HR Rules: WFH attendance = Approval only."""

    def setUp(self):
        super().setUp()
        self.policy.wfh_attendance_mode = HRPolicy.WFHAttendanceMode.APPROVAL
        self.policy.save()

    def test_no_wfh_no_punch_is_absent(self):
        self.assertEqual(self.day(WED)["status"], "A")

    def test_full_day_wfh_no_punch_is_present(self):
        self.wfh()
        v = self.day(WED)
        self.assertEqual(v["status"], "P")
        self.assertTrue(v["work_from_home"])
        self.assertFalse(v["is_late_mark"])
        self.assertEqual(v["applied_shift"], "Work from home")

    def test_half_day_wfh_no_punch_is_half_day(self):
        self.wfh(day_type="HALF")
        v = self.day(WED)
        self.assertEqual((v["status"], v["work_from_home"]), ("HD", True))

    def test_half_day_wfh_plus_office_half_is_present(self):
        self.wfh(day_type="HALF")
        # Morning at home, came to office for the 2nd half.
        v = self.day(WED, time(14, 25), time(19, 5))
        self.assertEqual((v["status"], v["work_from_home"]), ("P", True))

    def test_pending_wfh_does_not_count(self):
        self.wfh(status="PENDING")
        self.assertEqual(self.day(WED)["status"], "A")

    def test_sunday_inside_wfh_stays_weekly_off(self):
        self.wfh(start=WED, end=SUN)
        v = self.day(SUN)
        self.assertEqual((v["status"], v["work_from_home"]), ("WO", False))

    def test_came_to_office_on_wfh_day_is_normal_day(self):
        self.wfh()
        v = self.day(WED, time(10, 0), time(19, 0))
        self.assertEqual((v["status"], v["work_from_home"]), ("P", False))


class WFHSyncTests(WFHBase):
    def setUp(self):
        super().setUp()
        self.policy.wfh_attendance_mode = HRPolicy.WFHAttendanceMode.APPROVAL
        self.policy.save()

    def test_approve_updates_existing_absent_day(self):
        values = self.day(WED)
        Attendance.objects.create(employee=self.ho, attendance_date=WED, **values)
        w = self.wfh()
        sync_wfh_to_attendance(w)
        rec = Attendance.objects.get(employee=self.ho, attendance_date=WED)
        self.assertEqual((rec.status, rec.work_from_home), ("P", True))

    def test_approve_creates_missing_past_day(self):
        w = self.wfh(start=date(2026, 11, 25), end=date(2026, 11, 25))
        _, _, created = sync_wfh_to_attendance(w)
        self.assertEqual(created, 1)
        rec = Attendance.objects.get(employee=self.ho, attendance_date=date(2026, 11, 25))
        self.assertEqual(rec.status, "P")

    def test_manual_override_not_touched(self):
        values = self.day(WED)
        Attendance.objects.create(employee=self.ho, attendance_date=WED, manual_override=True, **values)
        sync_wfh_to_attendance(self.wfh())
        self.assertEqual(Attendance.objects.get(employee=self.ho, attendance_date=WED).status, "A")

    def test_cancelled_in_admin_reverts_to_absent(self):
        Attendance.objects.create(employee=self.ho, attendance_date=WED, **self.day(WED))
        w = self.wfh()
        sync_wfh_to_attendance(w)
        w.status = WorkFromHome.Status.CANCELLED
        w.save()
        sync_wfh_to_attendance(w)
        rec = Attendance.objects.get(employee=self.ho, attendance_date=WED)
        self.assertEqual((rec.status, rec.work_from_home), ("A", False))


class WFHViewTests(WFHBase):
    def setUp(self):
        super().setUp()
        self.hr = User.objects.create_user("hrexec", password="pw-12345-xyz")
        self.hr.groups.add(Group.objects.get(name=HR_EXECUTIVE))
        self.ds = User.objects.create_user("ds", password="pw-12345-xyz")
        self.ds.groups.add(Group.objects.get(name=DATA_SCIENTIST))

    def test_hr_added_request_is_approved_with_no_actions(self):
        self.policy.wfh_attendance_mode = HRPolicy.WFHAttendanceMode.APPROVAL
        self.policy.save()
        Attendance.objects.create(employee=self.ho, attendance_date=WED, **self.day(WED))
        self.client.force_login(self.hr)
        resp = self.client.post(reverse("app:wfh_list"), {
            "employee": self.ho.pk, "start_date": "2026-12-02", "end_date": "2026-12-02",
            "day_type": "FULL", "reason": "Plumber at home",
        })
        self.assertEqual(resp.status_code, 302)
        w = WorkFromHome.objects.get()
        self.assertEqual((w.status, w.source, w.reviewed_by), ("APPROVED", "HR", "hrexec"))
        self.assertEqual(Attendance.objects.get(employee=self.ho, attendance_date=WED).status, "P")
        page = self.client.get(reverse("app:wfh_list")).content.decode()
        self.assertNotIn(reverse("app:wfh_approve", args=[w.pk]), page)
        self.assertNotIn(reverse("app:wfh_reject", args=[w.pk]), page)

    def test_employee_request_shows_approve_reject(self):
        w = self.wfh(status="PENDING")
        self.client.force_login(self.hr)
        page = self.client.get(reverse("app:wfh_list")).content.decode()
        self.assertIn(reverse("app:wfh_approve", args=[w.pk]), page)
        self.assertIn(reverse("app:wfh_reject", args=[w.pk]), page)

    def test_outlet_employee_not_offered(self):
        self.client.force_login(self.hr)
        resp = self.client.post(reverse("app:wfh_list"), {
            "employee": self.ops.pk, "start_date": "2026-12-02", "end_date": "2026-12-02",
            "day_type": "FULL", "reason": "x",
        })
        self.assertEqual(resp.status_code, 200)  # form re-shown with error
        self.assertFalse(WorkFromHome.objects.exists())

    def test_list_page_and_approve_reject(self):
        w1 = self.wfh(status="PENDING")
        w2 = self.wfh(start=THU, end=THU, status="PENDING")
        self.client.force_login(self.hr)
        self.assertEqual(self.client.get(reverse("app:wfh_list")).status_code, 200)
        self.client.post(reverse("app:wfh_approve", args=[w1.pk]))
        self.client.post(reverse("app:wfh_reject", args=[w2.pk]))
        w1.refresh_from_db(); w2.refresh_from_db()
        self.assertEqual((w1.status, w2.status), ("APPROVED", "REJECTED"))

    def test_data_scientist_cannot_approve(self):
        w = self.wfh(status="PENDING")
        self.client.force_login(self.ds)
        self.assertEqual(self.client.get(reverse("app:wfh_list")).status_code, 200)
        resp = self.client.post(reverse("app:wfh_approve", args=[w.pk]))
        self.assertEqual(resp.status_code, 403)
        w.refresh_from_db()
        self.assertEqual(w.status, "PENDING")


class WFHPortalTests(WFHBase):
    def setUp(self):
        super().setUp()
        from app.models import EmployeeLogin

        self.ho_user = User.objects.create_user("h1", password="pw-12345-xyz")
        EmployeeLogin.objects.create(employee=self.ho, user=self.ho_user, username="h1")
        self.ops_user = User.objects.create_user("o1", password="pw-12345-xyz")
        EmployeeLogin.objects.create(employee=self.ops, user=self.ops_user, username="o1")

    def test_office_employee_sees_form_and_applies(self):
        self.client.force_login(self.ho_user)
        r = self.client.get(reverse("app:employee_self_dashboard"))
        self.assertContains(r, "Ask to work from home")
        self.client.post(reverse("app:employee_self_dashboard"), {
            "form_type": "wfh", "wfh-start_date": "2026-12-02", "wfh-end_date": "2026-12-02",
            "wfh-day_type": "HALF", "wfh-reason": "Internet install",
        })
        w = WorkFromHome.objects.get(employee=self.ho)
        self.assertEqual((w.status, w.day_type), ("PENDING", "HALF"))

    def test_leave_form_still_works(self):
        self.client.force_login(self.ho_user)
        self.client.post(reverse("app:employee_self_dashboard"), {
            "leave_type": "CASUAL", "start_date": "2026-12-10",
            "end_date": "2026-12-10", "reason": "family",
        })
        self.assertTrue(LeaveRequest.objects.filter(employee=self.ho).exists())

    def test_outlet_employee_has_no_wfh(self):
        self.client.force_login(self.ops_user)
        r = self.client.get(reverse("app:employee_self_dashboard"))
        self.assertNotContains(r, "Ask to work from home")
        self.client.post(reverse("app:employee_self_dashboard"), {
            "form_type": "wfh", "wfh-start_date": "2026-12-02", "wfh-end_date": "2026-12-02",
            "wfh-day_type": "FULL", "wfh-reason": "x",
        })
        self.assertFalse(WorkFromHome.objects.exists())


class WFHLoginModeTests(WFHBase):
    """Default HR Rule: WFH attendance = Login / logout (same rules as office)."""

    def log(self, i, o=None, d=WED):
        return WFHDayLog.objects.create(employee=self.ho, work_date=d, login_time=i, logout_time=o)

    def test_default_mode_is_login(self):
        self.assertEqual(self.policy.wfh_attendance_mode, "LOGIN")

    def test_no_login_is_absent_and_flagged(self):
        self.wfh()
        v = self.day(WED)
        self.assertEqual((v["status"], v["needs_review"], v["work_from_home"]), ("A", True, False))
        self.assertEqual(v["applied_shift"], "WFH approved - no punch")

    def test_full_day_login_logout_is_present(self):
        self.wfh()
        self.log(time(9, 58), time(19, 2))
        v = self.day(WED)
        self.assertEqual((v["status"], v["work_from_home"], v["is_late_mark"]), ("P", True, False))
        self.assertEqual((v["in_time"], v["out_time"]), (None, None))  # biometric stays empty
        self.assertEqual((v["wfh_in_time"], v["wfh_out_time"]), (time(9, 58), time(19, 2)))

    def test_late_login_gets_late_mark(self):
        self.wfh()
        self.log(time(10, 40), time(19, 5))
        v = self.day(WED)
        self.assertEqual(v["status"], "P")
        self.assertTrue(v["is_late_mark"])

    def test_short_login_is_half_day(self):
        self.wfh()
        self.log(time(10, 0), time(14, 35))
        self.assertEqual(self.day(WED)["status"], "HD")

    def test_forgot_logout_follows_missing_punch_rule(self):
        self.wfh()
        self.log(time(10, 0))
        v = self.day(WED)
        self.assertTrue(v["missing_punch"])
        self.assertEqual(v["status"], self.policy.missing_punch_action)

    def test_home_morning_plus_office_afternoon_is_present(self):
        self.wfh(day_type="HALF")
        self.log(time(10, 0), time(14, 0))
        v = self.day(WED, time(15, 0), time(19, 0))  # office punches
        self.assertEqual((v["status"], v["work_from_home"]), ("P", True))
        self.assertEqual((v["in_time"], v["out_time"]), (time(15, 0), time(19, 0)))

    def test_login_without_approved_wfh_is_ignored(self):
        self.wfh(status="PENDING")
        self.log(time(10, 0), time(19, 0))
        self.assertEqual(self.day(WED)["status"], "A")

    def test_reevaluation_is_stable(self):
        self.wfh()
        log = self.log(time(10, 0), time(19, 0))
        rec = sync_wfh_day(self.ho, WED)
        self.assertEqual(rec.status, "P")
        log.logout_time = time(13, 0)  # HR correction
        log.save()
        rec = sync_wfh_day(self.ho, WED)
        rec.refresh_from_db()
        self.assertEqual(rec.status, "A")  # less than a half session
        self.assertEqual((rec.wfh_in_time, rec.wfh_out_time), (time(10, 0), time(13, 0)))


class WFHPortalLoginTests(WFHBase):
    def setUp(self):
        super().setUp()
        from app.models import EmployeeLogin

        self.user = User.objects.create_user("h1", password="pw-12345-xyz")
        EmployeeLogin.objects.create(employee=self.ho, user=self.user, username="h1")
        self.client.force_login(self.user)

    def at(self, d, hh, mm):
        from contextlib import ExitStack

        stack = ExitStack()
        stack.enter_context(mock.patch("app.views_wfh._today", return_value=d))
        stack.enter_context(mock.patch("app.views_wfh._now_time", return_value=time(hh, mm)))
        return stack

    def test_full_day_login_logout_with_note(self):
        self.wfh()
        with self.at(WED, 9, 55):
            page = self.client.get(reverse("app:employee_self_dashboard"))
            self.assertContains(page, "Punch in")
            self.client.post(reverse("app:wfh_punch_in"))
        with self.at(WED, 19, 4):
            self.client.post(reverse("app:wfh_punch_out"), {"work_summary": "Sales report done"})
        log = WFHDayLog.objects.get()
        self.assertEqual((log.login_time, log.logout_time), (time(9, 55), time(19, 4)))
        self.assertEqual(log.work_summary, "Sales report done")
        self.assertEqual(log.login_ip, "127.0.0.1")
        rec = Attendance.objects.get(employee=self.ho, attendance_date=WED)
        self.assertEqual((rec.status, rec.work_from_home), ("P", True))

    def test_note_is_optional(self):
        self.wfh()
        with self.at(WED, 10, 0):
            self.client.post(reverse("app:wfh_punch_in"))
        with self.at(WED, 19, 0):
            self.client.post(reverse("app:wfh_punch_out"))
        self.assertEqual(WFHDayLog.objects.get().work_summary, "")

    def test_cannot_login_without_approved_wfh(self):
        self.wfh(status="PENDING")
        with self.at(WED, 10, 0):
            page = self.client.get(reverse("app:employee_self_dashboard"))
            self.assertContains(page, "no approved work from home for today")
            self.client.post(reverse("app:wfh_punch_in"))
        self.assertFalse(WFHDayLog.objects.exists())

    def test_cannot_login_on_sunday(self):
        self.wfh(start=WED, end=SUN)
        with self.at(SUN, 10, 0):
            self.client.post(reverse("app:wfh_punch_in"))
        self.assertFalse(WFHDayLog.objects.exists())

    def test_login_twice_keeps_first_time_and_resume(self):
        self.wfh()
        with self.at(WED, 10, 0):
            self.client.post(reverse("app:wfh_punch_in"))
        with self.at(WED, 11, 0):
            self.client.post(reverse("app:wfh_punch_in"))
        with self.at(WED, 13, 0):
            self.client.post(reverse("app:wfh_punch_out"))
        with self.at(WED, 13, 5):
            self.client.post(reverse("app:wfh_punch_again"))
        with self.at(WED, 19, 0):
            self.client.post(reverse("app:wfh_punch_out"))
        log = WFHDayLog.objects.get()
        self.assertEqual((log.login_time, log.logout_time), (time(10, 0), time(19, 0)))

    def test_save_note_after_logout(self):
        self.wfh()
        with self.at(WED, 10, 0):
            self.client.post(reverse("app:wfh_punch_in"))
        with self.at(WED, 19, 0):
            self.client.post(reverse("app:wfh_punch_out"))
        with self.at(WED, 19, 30):
            self.client.post(reverse("app:wfh_portal_note"), {"work_summary": "Forgot: vendor calls"})
        self.assertEqual(WFHDayLog.objects.get().work_summary, "Forgot: vendor calls")

    def test_outlet_staff_cannot_login(self):
        from app.models import EmployeeLogin

        user = User.objects.create_user("o1", password="pw-12345-xyz")
        EmployeeLogin.objects.create(employee=self.ops, user=user, username="o1")
        self.client.force_login(user)
        with self.at(WED, 10, 0):
            self.client.post(reverse("app:wfh_punch_in"))
        self.assertFalse(WFHDayLog.objects.exists())


class WFHDailyLogPageTests(WFHBase):
    def setUp(self):
        super().setUp()
        self.hr = User.objects.create_user("hrexec", password="pw-12345-xyz")
        self.hr.groups.add(Group.objects.get(name=HR_EXECUTIVE))

    def test_daily_log_and_export(self):
        self.wfh()
        WFHDayLog.objects.create(
            employee=self.ho, work_date=WED, login_time=time(10, 0), logout_time=time(19, 0),
            work_summary="GST filing",
        )
        self.client.force_login(self.hr)
        page = self.client.get(reverse("app:wfh_list"), {"tab": "daily", "from": "2026-12-01", "to": "2026-12-31"})
        self.assertContains(page, "GST filing")
        resp = self.client.get(reverse("app:wfh_log_export"), {"from": "2026-12-01", "to": "2026-12-31"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp["Content-Type"].startswith("application/vnd.openxmlformats"))


class WFHPunchRecordTests(WFHPortalLoginTests):
    """Punch In / Punch Out are stored as the employee's raw punches."""

    def test_portal_sign_in_alone_is_not_a_punch(self):
        self.wfh()
        with self.at(WED, 10, 0):
            self.assertEqual(self.client.get(reverse("app:employee_self_dashboard")).status_code, 200)
        self.assertFalse(WFHDayLog.objects.exists())
        self.assertFalse(PunchLog.objects.exists())

    def test_punches_saved_in_punch_log(self):
        self.wfh()
        with self.at(WED, 10, 1):
            self.client.post(reverse("app:wfh_punch_in"))
        with self.at(WED, 13, 0):
            self.client.post(reverse("app:wfh_punch_out"))
        with self.at(WED, 13, 2):
            self.client.post(reverse("app:wfh_punch_again"))
        with self.at(WED, 19, 3):
            self.client.post(reverse("app:wfh_punch_out"))
        punches = list(PunchLog.objects.filter(employee=self.ho).order_by("punch_time"))
        self.assertEqual([p.direction for p in punches], ["IN", "OUT", "IN", "OUT"])
        self.assertTrue(all(p.source == "WFH" and p.device_serial == "WFH-PORTAL" for p in punches))
        from django.utils import timezone
        first = timezone.localtime(punches[0].punch_time)
        self.assertEqual((first.date(), first.hour, first.minute), (WED, 10, 1))

    def test_biometric_rebuild_ignores_wfh_punches(self):
        from app.services.biometric.punches import build_attendance

        self.wfh()
        with self.at(WED, 10, 0):
            self.client.post(reverse("app:wfh_punch_in"))
        with self.at(WED, 19, 0):
            self.client.post(reverse("app:wfh_punch_out"))
        build_attendance(WED, WED)
        rec = Attendance.objects.get(employee=self.ho, attendance_date=WED)
        # Office biometric IN / OUT stay empty; WFH punches shown separately.
        self.assertEqual((rec.in_time, rec.out_time), (None, None))
        self.assertEqual((rec.wfh_in_time, rec.wfh_out_time, rec.status), (time(10, 0), time(19, 0), "P"))


class WFHSecurityTests(WFHPortalLoginTests):
    """Regression tests for the Dec 2026 security / validation review."""

    def hr(self):
        user = User.objects.create_user("hrsec", password="pw-12345-xyz")
        user.groups.add(Group.objects.get(name=HR_EXECUTIVE))
        return user

    def test_fake_forwarded_for_header_is_ignored(self):
        self.wfh()
        with self.at(WED, 10, 0):
            r = self.client.post(reverse("app:wfh_punch_in"), HTTP_X_FORWARDED_FOR="not-an-ip")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(WFHDayLog.objects.get().login_ip, "127.0.0.1")
        with self.at(WED, 19, 0):
            self.client.post(reverse("app:wfh_punch_out"), HTTP_X_FORWARDED_FOR="8.8.8.8")
        self.assertEqual(WFHDayLog.objects.get().logout_ip, "127.0.0.1")  # not behind a proxy

    def test_excel_export_never_contains_formulas(self):
        from io import BytesIO
        from openpyxl import load_workbook

        self.wfh()
        with self.at(WED, 10, 0):
            self.client.post(reverse("app:wfh_punch_in"))
        with self.at(WED, 19, 0):
            self.client.post(reverse("app:wfh_punch_out"), {"work_summary": '=HYPERLINK("http://x","y")'})
        self.client.force_login(self.hr())
        r = self.client.get(reverse("app:wfh_log_export"), {"from": "2026-12-01", "to": "2026-12-31"})
        cell = load_workbook(BytesIO(r.content)).active.cell(row=2, column=8)
        self.assertEqual(cell.data_type, "s")
        self.assertEqual(cell.value, '=HYPERLINK("http://x","y")')

    def test_impossible_dates_in_filter_do_not_crash(self):
        self.client.force_login(self.hr())
        for params in ({"from": "2026-13-45"}, {"to": "2026-02-30"}, {"from": "2030-01-01", "to": "2020-01-01"}):
            params["tab"] = "daily"
            self.assertEqual(self.client.get(reverse("app:wfh_list"), params).status_code, 200)
            params.pop("tab")
            self.assertEqual(self.client.get(reverse("app:wfh_log_export"), params).status_code, 200)

    def test_reject_works_after_employee_moved_to_outlet(self):
        w = self.wfh(status="PENDING")
        self.ho.location = self.shop
        self.ho.save()
        self.client.force_login(self.hr())
        self.assertEqual(self.client.post(reverse("app:wfh_reject", args=[w.pk])).status_code, 302)
        w.refresh_from_db()
        self.assertEqual(w.status, "REJECTED")

    def test_double_punch_in_does_not_crash(self):
        self.wfh()
        from app import views_wfh

        real = views_wfh.portal_wfh_today

        def stale(emp, policy=None):  # the second tab still shows "Punch in"
            info = real(emp, policy)
            info["can_login"], info["log"] = True, None
            return info

        with self.at(WED, 10, 0):
            self.client.post(reverse("app:wfh_punch_in"))
            with mock.patch("app.views_wfh.portal_wfh_today", stale):
                self.assertEqual(self.client.post(reverse("app:wfh_punch_in")).status_code, 302)
        self.assertEqual(WFHDayLog.objects.count(), 1)
        self.assertEqual(PunchLog.objects.count(), 1)

    def test_too_long_note_is_refused_not_cut(self):
        self.wfh()
        with self.at(WED, 10, 0):
            self.client.post(reverse("app:wfh_punch_in"))
        with self.at(WED, 19, 0):
            self.client.post(reverse("app:wfh_punch_out"), {"work_summary": "a" * 2500})
        log = WFHDayLog.objects.get()
        self.assertIsNone(log.logout_time)  # still punched in, nothing lost
        with self.at(WED, 19, 1):
            self.client.post(reverse("app:wfh_portal_note"), {"work_summary": "b" * 2500})
        self.assertEqual(WFHDayLog.objects.get().work_summary, "")

    def test_request_limits(self):
        from app.forms import WorkFromHomeForm

        def form(start, end, employee=None):
            return WorkFromHomeForm(
                {"employee": self.ho.pk, "start_date": start, "end_date": end, "day_type": "FULL", "reason": "x"},
                employee=employee,
            )

        with mock.patch("django.utils.timezone.localdate", return_value=WED):
            self.assertFalse(form("2026-12-01", "2026-12-01", employee=self.ho).is_valid())  # past, portal
            self.assertTrue(form("2026-12-02", "2026-12-02", employee=self.ho).is_valid())
            self.assertFalse(form("2026-12-02", "2027-04-01", employee=self.ho).is_valid())  # > 31 days
            self.assertFalse(form("2027-03-01", "2027-03-05", employee=self.ho).is_valid())  # > 90 days ahead
            self.assertTrue(form("2026-11-20", "2026-11-20").is_valid())                      # HR backdates
            self.assertFalse(form("2026-09-01", "2026-09-01").is_valid())                     # > 60 days back
        long_reason = WorkFromHomeForm(
            {"start_date": "2026-12-02", "end_date": "2026-12-02", "day_type": "FULL", "reason": "x" * 1200},
            employee=self.ho,
        )
        self.assertFalse(long_reason.is_valid())

    def test_wfh_blocked_for_inactive_or_after_exit(self):
        self.ho.exit_date = date(2026, 12, 3)
        self.ho.save()
        with self.assertRaises(ValidationError):
            self.wfh(start=WED, end=date(2026, 12, 5))
        self.ho.exit_date = None
        self.ho.is_active = False
        self.ho.save()
        with self.assertRaises(ValidationError):
            self.wfh()

    def test_day_log_cannot_be_for_outlet_staff_or_future(self):
        with self.assertRaises(ValidationError):
            WFHDayLog.objects.create(employee=self.ops, work_date=WED, login_time=time(10, 0))
        with self.assertRaises(ValidationError):
            WFHDayLog.objects.create(employee=self.ho, work_date=date(2099, 1, 1), login_time=time(10, 0))

    def test_note_is_escaped_on_hr_page(self):
        self.wfh()
        WFHDayLog.objects.create(
            employee=self.ho, work_date=WED, login_time=time(10, 0), logout_time=time(19, 0),
            work_summary="<script>alert(1)</script>",
        )
        self.client.force_login(self.hr())
        page = self.client.get(reverse("app:wfh_list"), {"tab": "daily", "from": "2026-12-01", "to": "2026-12-31"})
        self.assertNotContains(page, "<script>alert(1)</script>")
        self.assertContains(page, "&lt;script&gt;alert(1)&lt;/script&gt;")
