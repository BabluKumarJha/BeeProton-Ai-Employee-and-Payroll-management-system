"""
Run with:  python manage.py test app
"""

from datetime import date, time, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from app.models import (
    Attendance,
    Employee,
    EmployeeLogin,
    Holiday,
    HRPolicy,
    LeaveRequest,
    Location,
    Payroll,
    ShiftRule,
)
from app.roles import HR_EXECUTIVE, HR_MANAGER, ensure_roles
from app.services.hr_rules import evaluate_day
from app.services.payroll import calculate_payroll, save_payroll


class Base(TestCase):
    def setUp(self):
        ensure_roles()
        self.policy = HRPolicy.get_solo()
        self.loc = Location.objects.create(name="Test Outlet")
        self.shift = ShiftRule.objects.create(
            code="HO", name="Head Office",
            shift_start=time(10, 0), shift_end=time(19, 0),
            required_hours=9, concession_minutes=15,
            weekly_off_day=6, weekly_off_is_fixed=True,
        )
        self.emp = Employee.objects.create(
            emp_id="T1", name="Test Person", joining_date=date(2024, 1, 1),
            mobile_number="9999999999", ctc_pm=Decimal("30000"),
            designation="Cashier", location=self.loc, shift_rule=self.shift,
        )

    def day(self, d, status="", i=None, o=None):
        return evaluate_day(self.emp, d, status, i, o, policy=self.policy)

    def save_day(self, d, status="", i=None, o=None):
        v = self.day(d, status, i, o)
        v["raw_status"] = status
        return Attendance.objects.create(employee=self.emp, attendance_date=d, **v)


class AttendanceRuleTests(Base):
    MON = date(2026, 8, 3)

    def test_full_day(self):
        self.assertEqual(self.day(self.MON, "P", time(10, 0), time(19, 0))["status"], "P")

    def test_under_four_hours_is_half_day_by_default(self):
        self.assertEqual(self.day(self.MON, "P", time(10, 0), time(13, 59))["status"], "HD")
        self.assertEqual(self.day(self.MON, "P", time(10, 0), time(14, 0))["status"], "P")

    def test_missing_punch_is_half_day(self):
        v = self.day(self.MON, "P", time(10, 0), None)
        self.assertEqual(v["status"], "HD")
        self.assertTrue(v["missing_punch"])

    def test_late_mark_after_grace(self):
        self.assertFalse(self.day(self.MON, "P", time(10, 15), time(19, 0))["is_late_mark"])
        v = self.day(self.MON, "P", time(10, 16), time(19, 0))
        self.assertTrue(v["is_late_mark"])
        self.assertEqual(v["late_minutes"], 16)

    def test_flexible_shift_never_late(self):
        self.shift.is_flexible = True
        self.shift.save()
        self.emp.refresh_from_db()
        self.assertFalse(self.day(self.MON, "P", time(13, 0), time(23, 0))["is_late_mark"])

    def test_worked_on_weekly_off_gets_extra_day(self):
        v = self.day(date(2026, 8, 2), "WOP", time(10, 0), time(19, 0))
        self.assertEqual(v["status"], "WOP")
        self.assertEqual(v["extra_day_credit"], Decimal("1.0"))

    def test_device_present_on_fixed_off_day_is_respected(self):
        # Rotational staff: device says P on Sunday -> normal working day.
        self.assertEqual(self.day(date(2026, 8, 2), "P", time(10, 0), time(19, 0))["status"], "P")

    def test_fixed_weekly_off_when_device_blank(self):
        self.assertEqual(self.day(date(2026, 8, 2), "")["status"], "WO")

    def test_holiday(self):
        Holiday.objects.create(holiday_date=self.MON, name="Festival")
        self.assertEqual(self.day(self.MON, "A")["status"], "H")

    def test_approved_leave(self):
        LeaveRequest.objects.create(
            employee=self.emp, leave_type="SICK", start_date=self.MON,
            end_date=self.MON, reason="x", status="APPROVED",
        )
        self.assertEqual(self.day(self.MON, "A")["status"], "L")

    def test_unpaid_leave_is_lop(self):
        LeaveRequest.objects.create(
            employee=self.emp, leave_type="UNPAID", start_date=self.MON,
            end_date=self.MON, reason="x", status="APPROVED",
        )
        self.assertEqual(self.day(self.MON, "A")["status"], "LOP")


class PayrollTests(Base):
    def fill_month(self, year=2026, month=8):
        import calendar
        for d in range(1, calendar.monthrange(year, month)[1] + 1):
            dt = date(year, month, d)
            if dt.weekday() == 6:
                self.save_day(dt, "WO")
            else:
                self.save_day(dt, "P", time(10, 0), time(19, 0))

    def test_full_attendance_full_pay(self):
        self.fill_month()
        s = calculate_payroll(self.emp, 2026, 8)
        self.assertEqual(s.lop_days, 0)
        self.assertEqual(s.net_salary, 30000)

    def test_absent_day_deducts_ctc_over_days_in_month(self):
        self.fill_month()
        Attendance.objects.filter(attendance_date=date(2026, 8, 3)).update(status="A")
        s = calculate_payroll(self.emp, 2026, 8)
        self.assertEqual(s.lop_days, 1)
        # August has 31 days -> per day = 30000 / 31
        self.assertEqual(s.attendance_deduction, 967.74)
        self.assertEqual(s.salary_days, 31)
        self.assertEqual(s.paid_days, 30)

    def test_three_late_marks_half_day_by_default(self):
        self.fill_month()
        Attendance.objects.filter(
            attendance_date__in=[date(2026, 8, 3), date(2026, 8, 4)]
        ).update(is_late_mark=True)
        self.assertEqual(calculate_payroll(self.emp, 2026, 8).late_penalty_days, 0)
        Attendance.objects.filter(attendance_date=date(2026, 8, 5)).update(is_late_mark=True)
        s = calculate_payroll(self.emp, 2026, 8)
        self.assertEqual(s.late_penalty_days, 0.5)
        self.assertEqual(s.attendance_deduction, 483.87)

    def test_weekly_off_work_paid(self):
        self.fill_month()
        Attendance.objects.filter(attendance_date=date(2026, 8, 2)).delete()
        self.save_day(date(2026, 8, 2), "WOP", time(10, 0), time(19, 0))
        s = calculate_payroll(self.emp, 2026, 8)
        self.assertEqual(s.off_work_pay, 967.74)
        self.assertEqual(s.net_salary, 30967.74)

    def test_bonus_only_in_payout_month(self):
        self.assertEqual(calculate_payroll(self.emp, 2026, 8).bonus_amount, 0)
        self.assertEqual(calculate_payroll(self.emp, 2026, 10).bonus_amount, 30000.0)

    def test_pt_february(self):
        self.emp.is_pt = Decimal("200")
        self.emp.save()
        self.assertEqual(calculate_payroll(self.emp, 2026, 2).pt_deduction, 300.0)
        self.assertEqual(calculate_payroll(self.emp, 2026, 3).pt_deduction, 200.0)
        self.emp.is_pt = 0
        self.emp.save()
        self.assertEqual(calculate_payroll(self.emp, 2026, 2).pt_deduction, 0.0)

    def test_mid_month_joiner_prorated(self):
        self.emp.joining_date = date(2026, 6, 16)
        self.emp.save()
        s = calculate_payroll(self.emp, 2026, 6)  # 30-day month, 15 days not employed
        self.assertEqual(s.lop_days, 15)

    def test_save_payroll_and_lock(self):
        self.fill_month()
        p, action = save_payroll(self.emp, 2026, 8)
        self.assertEqual(action, "created")
        self.assertEqual(p.net_salary, Decimal("30000.00"))
        p.status = Payroll.Status.PAID
        p.save()
        _, action = save_payroll(self.emp, 2026, 8)
        self.assertEqual(action, "locked")


class AccessTests(Base):
    def setUp(self):
        super().setUp()
        self.hr = User.objects.create_user("hr", password="pw-12345!")
        self.hr.groups.add(Group.objects.get(name=HR_EXECUTIVE))
        self.mgr = User.objects.create_user("mgr", password="pw-12345!")
        self.mgr.groups.add(Group.objects.get(name=HR_MANAGER))
        self.emp_user = User.objects.create_user("t1", password="pw-12345!")
        EmployeeLogin.objects.create(employee=self.emp, user=self.emp_user, username="t1")

    def test_hr_executive_reaches_panel_not_payroll_generate(self):
        self.client.force_login(self.hr)
        self.assertEqual(self.client.get(reverse("app:home")).status_code, 200)
        r = self.client.post(reverse("app:payroll_generate"), {"month": 8, "year": 2026})
        self.assertEqual(r.status_code, 403)

    def test_manager_generates_payroll(self):
        self.client.force_login(self.mgr)
        r = self.client.post(reverse("app:payroll_generate"), {"month": 8, "year": 2026})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Payroll.objects.filter(employee=self.emp, month=8).exists())

    def test_employee_cannot_open_hr_pages_or_other_slips(self):
        self.client.force_login(self.emp_user)
        r = self.client.get(reverse("app:employee_list"))
        self.assertRedirects(r, reverse("app:employee_self_dashboard"))
        r = self.client.get(reverse("app:salary_slip_download", args=[self.emp.pk]))
        self.assertEqual(r.status_code, 302)

    def test_employee_applies_leave_and_hr_approves(self):
        self.client.force_login(self.emp_user)
        self.client.post(reverse("app:employee_self_dashboard"), {
            "leave_type": "CASUAL", "start_date": "2026-08-10",
            "end_date": "2026-08-11", "reason": "family",
        })
        leave = LeaveRequest.objects.get(employee=self.emp)
        self.assertEqual(leave.status, "PENDING")

        self.save_day(date(2026, 8, 10), "A")
        self.client.force_login(self.hr)
        self.client.post(reverse("app:leave_approve", args=[leave.pk]))
        leave.refresh_from_db()
        self.assertEqual(leave.status, "APPROVED")
        self.assertEqual(leave.reviewed_by, "hr")
        self.assertEqual(
            Attendance.objects.get(employee=self.emp, attendance_date=date(2026, 8, 10)).status,
            "L",
        )

    def test_employee_logout_is_post(self):
        self.client.force_login(self.emp_user)
        self.client.post(reverse("app:employee_logout"))
        r = self.client.get(reverse("app:employee_self_dashboard"))
        self.assertEqual(r.status_code, 302)


class MonthlyHoursTests(Base):
    def test_total_hours_for_selected_month(self):
        from app.services.payroll import format_hours

        Attendance.objects.create(employee=self.emp, attendance_date=date(2026, 8, 3),
                                  status="P", in_time=time(10, 0), out_time=time(19, 30),
                                  work_duration=timedelta(minutes=570))
        # Night shift crossing midnight.
        Attendance.objects.create(employee=self.emp, attendance_date=date(2026, 8, 4),
                                  status="P", in_time=time(20, 2), out_time=time(6, 22))
        # Missing punch with a bogus device duration -> not counted.
        Attendance.objects.create(employee=self.emp, attendance_date=date(2026, 8, 5),
                                  status="HD", in_time=time(10, 11), missing_punch=True,
                                  work_duration=timedelta(minutes=828))
        # Other month -> not counted.
        Attendance.objects.create(employee=self.emp, attendance_date=date(2026, 7, 31),
                                  status="P", in_time=time(10, 0), out_time=time(19, 0))

        s = calculate_payroll(self.emp, 2026, 8, policy=self.policy)
        self.assertEqual(s.total_work_minutes, 570 + 620)
        self.assertEqual(s.total_hours_display, "19:50")
        self.assertEqual(s.worked_days, 2)
        self.assertEqual(s.avg_hours_display, "9:55")
        self.assertEqual(len(s.month_attendance), 3)
        self.assertEqual(format_hours(65), "1:05")

        User.objects.create_superuser("hrboss", "h@x.com", "pw")
        self.client.login(username="hrboss", password="pw")
        r = self.client.get(reverse("app:employee_profile", args=[self.emp.pk]) + "?year=2026&month=8")
        self.assertContains(r, "19:50")
        self.assertContains(r, "August 2026")


class PayrollPageTests(Base):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser("payboss", "p@x.com", "pw")
        self.client.force_login(self.admin)
        self.p1, _ = save_payroll(self.emp, 2026, 8)
        other = Employee.objects.create(
            emp_id="T2", name="Second Person", joining_date=date(2024, 1, 1),
            mobile_number="9999999998", ctc_pm=Decimal("25000"),
            designation="Cashier", location=self.loc, shift_rule=self.shift,
        )
        self.p2, _ = save_payroll(other, 2026, 8)
        self.p3, _ = save_payroll(other, 2026, 7)

    def test_default_opens_latest_month_and_filters(self):
        r = self.client.get(reverse("app:payroll"))
        self.assertEqual(r.context["selected_month"], 8)
        self.assertEqual(len(r.context["payroll_records"]), 2)
        r = self.client.get(reverse("app:payroll") + "?month=&year=&q=second")
        self.assertEqual(len(r.context["payroll_records"]), 2)

    def test_mark_paid_returns_to_same_row_and_filter(self):
        back = reverse("app:payroll") + "?month=8&year=2026"
        r = self.client.post(reverse("app:payroll_mark_paid", args=[self.p1.pk]), {"next": back})
        self.assertEqual(r.url, back + f"#row-{self.p1.pk}")
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.status, Payroll.Status.PAID)
        # Undo
        self.client.post(reverse("app:payroll_mark_unpaid", args=[self.p1.pk]), {"next": back})
        self.p1.refresh_from_db()
        self.assertEqual(self.p1.status, Payroll.Status.GENERATED)
        self.assertIsNone(self.p1.paid_on)
        # Unsafe next is ignored
        r = self.client.post(reverse("app:payroll_mark_paid", args=[self.p1.pk]), {"next": "https://evil.com/"})
        self.assertTrue(r.url.startswith(reverse("app:payroll")))

    def test_bulk_mark_paid(self):
        self.client.post(reverse("app:payroll_mark_paid_bulk"), {"scope": "selected", "ids": [self.p2.pk]})
        self.p2.refresh_from_db()
        self.p1.refresh_from_db()
        self.assertEqual(self.p2.status, "PAID")
        self.assertEqual(self.p1.status, "GENERATED")
        self.client.post(reverse("app:payroll_mark_paid_bulk"), {"scope": "filter", "month": "8", "year": "2026"})
        self.p1.refresh_from_db()
        self.p3.refresh_from_db()
        self.assertEqual(self.p1.status, "PAID")
        self.assertEqual(self.p3.status, "GENERATED")  # July untouched


class EmployeeExitTests(Base):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser("exitboss", "e@x.com", "pw")
        self.client.force_login(self.admin)

    def test_disable_requires_reason(self):
        url = reverse("app:employee_disable", args=[self.emp.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        r = self.client.post(url, {"exit_date": "2026-10-10"})
        self.assertEqual(r.status_code, 200)  # form shown again with errors
        self.emp.refresh_from_db()
        self.assertTrue(self.emp.is_active)

        r = self.client.post(url, {
            "exit_date": "2026-10-10", "reason": "TERMINATED_THEFT",
            "rehire_eligible": "NO", "remarks": "Cash shortage of Rs 5000 at counter",
            "confirm": "on",
        })
        self.assertEqual(r.status_code, 302)
        self.emp.refresh_from_db()
        self.assertFalse(self.emp.is_active)
        self.assertEqual(self.emp.exit_date, date(2026, 10, 10))
        self.assertEqual(self.emp.rehire_eligible, "NO")
        log = self.emp.status_logs.get()
        self.assertEqual(log.reason, "TERMINATED_THEFT")
        self.assertEqual(log.created_by, self.admin)
        page = self.client.get(reverse("app:employee_profile", args=[self.emp.pk]))
        self.assertContains(page, "Do NOT rehire")
        self.assertContains(page, "Cash shortage")

    def test_old_post_without_reason_cannot_disable(self):
        # Edit form no longer has is_active.
        from app.forms import EmployeeHRForm
        self.assertNotIn("is_active", EmployeeHRForm().fields)

    def test_rehire_and_no_rehire_guard(self):
        self.client.post(reverse("app:employee_disable", args=[self.emp.pk]), {
            "exit_date": "2026-01-31", "reason": "TERMINATED_MISCONDUCT",
            "rehire_eligible": "NO", "remarks": "Fight with customer", "confirm": "on",
        })
        url = reverse("app:employee_enable", args=[self.emp.pk])
        r = self.client.post(url, {"mode": "REHIRE", "rejoin_date": "2026-09-01", "remarks": "Owner approved"})
        self.assertEqual(r.status_code, 200)
        self.emp.refresh_from_db()
        self.assertFalse(self.emp.is_active)

        r = self.client.post(url, {
            "mode": "REHIRE", "rejoin_date": "2026-09-01", "remarks": "Owner approved",
            "override_no_rehire": "on",
        })
        self.assertEqual(r.status_code, 302)
        self.emp.refresh_from_db()
        self.assertTrue(self.emp.is_active)
        self.assertIsNone(self.emp.exit_date)
        self.assertEqual(self.emp.joining_date, date(2026, 9, 1))
        latest = self.emp.status_logs.first()
        self.assertEqual(latest.action, "ENABLED")
        self.assertIn("Previous service: 01-01-2024 to 31-01-2026", latest.remarks)

    def test_new_employee_with_ex_employee_mobile_warns(self):
        self.client.post(reverse("app:employee_disable", args=[self.emp.pk]), {
            "exit_date": "2026-01-31", "reason": "ABSCONDING",
            "rehire_eligible": "REVIEW", "remarks": "Did not come back after Diwali", "confirm": "on",
        })
        data = {
            "emp_id": "T9", "name": "Same Person", "joining_date": "2026-10-01",
            "mobile_number": "+91 9999999999", "designation": "Cashier",
            "ctc_pm": "20000", "yearly_bonus": "0", "is_pf": "0", "is_esic": "0", "is_pt": "0",
        }
        r = self.client.post(reverse("app:employee_create"), data)
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "former employee")
        self.assertFalse(Employee.objects.filter(emp_id="T9").exists())
        data["confirm_former_employee"] = "1"
        r = self.client.post(reverse("app:employee_create"), data)
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Employee.objects.filter(emp_id="T9", is_active=True).exists())


class SalarySlipTests(Base):
    def test_slip_has_full_company_name_and_logo(self):
        from app.salary_slip_pdf import _logo_path, render_salary_slip_pdf
        from app.services.payroll import calculate_payroll as calc

        self.assertTrue(_logo_path().exists())
        # No organisation name is built in - it comes from HR Rules or ORG_NAME.
        self.assertEqual(HRPolicy.get_solo().company_name, "")
        pdf = render_salary_slip_pdf(self.emp, calc(self.emp, 2026, 8), company_name="Example Org Pvt. Ltd.",
                                     company_tagline="Example Group").getvalue()
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"/Subtype /Image", pdf)


class LoginPortalTests(Base):
    """An admin who is also an employee gets only employee rights via the employee login."""

    def setUp(self):
        super().setUp()
        from app.services.employee_accounts import create_employee_login

        self.boss = User.objects.create_superuser("boss1", "b1@x.com", "Pass@12345")
        # The admin is also employee T1 - link the same account.
        EmployeeLogin.objects.create(employee=self.emp, user=self.boss, username="boss1")
        self.other = Employee.objects.create(
            emp_id="T3", name="Other Person", joining_date=date(2024, 1, 1),
            mobile_number="8888888888", ctc_pm=Decimal("20000"),
            designation="Cashier", location=self.loc, shift_rule=self.shift,
        )
        self.other_creds = create_employee_login(self.other, password="Other@1234")

    HR_URLS = ["app:home", "app:employee_list", "app:payroll", "app:attendance_list",
               "app:holiday_list", "app:hr_rules", "app:leave_list", "app:biometric"]

    def test_admin_via_employee_login_has_employee_rights_only(self):
        r = self.client.post(reverse("app:employee_login"), {"username": "boss1", "password": "Pass@12345"})
        self.assertRedirects(r, reverse("app:employee_self_dashboard"), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse("app:employee_self_dashboard")).status_code, 200)
        for name in self.HR_URLS:
            r = self.client.get(reverse(name))
            self.assertEqual(r.status_code, 302, name)
            self.assertEqual(r.url, reverse("app:employee_self_dashboard"), name)
        r = self.client.get(reverse("app:employee_profile", args=[self.other.pk]))
        self.assertEqual(r.status_code, 302)
        r = self.client.get(reverse("app:salary_slip_download", args=[self.other.pk]))
        self.assertEqual(r.status_code, 302)
        r = self.client.get("/admin/")
        self.assertEqual(r.status_code, 302)
        # The portal page shows no HR menu / admin link.
        page = self.client.get(reverse("app:employee_self_dashboard")).content.decode()
        self.assertNotIn(reverse("app:employee_list"), page)
        self.assertNotIn("Django Admin", page)

    def test_same_admin_via_hr_login_has_full_access(self):
        r = self.client.post(reverse("app:login"), {"username": "boss1", "password": "Pass@12345"})
        self.assertEqual(r.status_code, 302)
        for name in self.HR_URLS:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        self.assertEqual(self.client.get(reverse("app:employee_profile", args=[self.other.pk])).status_code, 200)

    def test_switching_from_employee_portal_to_hr_login_asks_again(self):
        self.client.post(reverse("app:employee_login"), {"username": "boss1", "password": "Pass@12345"})
        r = self.client.get(reverse("app:login"))
        self.assertEqual(r.status_code, 200)  # login form shown, old session ended
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_normal_employee_cannot_open_hr_pages(self):
        self.client.post(reverse("app:employee_login"), {
            "username": self.other_creds["username"], "password": "Other@1234"})
        for name in self.HR_URLS:
            self.assertNotEqual(self.client.get(reverse(name)).status_code, 200, name)
        r = self.client.get(reverse("app:employee_profile", args=[self.emp.pk]))
        self.assertNotEqual(r.status_code, 200)
        # HR login refuses a normal employee.
        self.client.logout()
        r = self.client.post(reverse("app:login"), {
            "username": self.other_creds["username"], "password": "Other@1234"})
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_hr_account_without_employee_profile_cannot_use_employee_login(self):
        User.objects.create_superuser("pureadmin", "p@x.com", "Pass@12345")
        r = self.client.post(reverse("app:employee_login"), {"username": "pureadmin", "password": "Pass@12345"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Please use the HR login")
        self.assertNotIn("_auth_user_id", self.client.session)



class SalaryDaysPerMonthTests(Base):
    def test_days_follow_the_calendar(self):
        self.assertEqual(self.policy.salary_days_basis, HRPolicy.SalaryDaysBasis.CALENDAR)
        for (year, month), days in {
            (2026, 7): 31, (2026, 8): 31, (2026, 6): 30, (2026, 9): 30,
            (2026, 2): 28, (2028, 2): 29,
        }.items():
            s = calculate_payroll(self.emp, year, month, policy=self.policy)
            self.assertEqual(s.days_in_month, days)
            self.assertEqual(s.salary_days, days, (year, month))
            self.assertAlmostEqual(s.daily_rate, round(30000 / days, 2), places=2)

    def test_fixed_basis_still_available(self):
        self.policy.salary_days_basis = HRPolicy.SalaryDaysBasis.FIXED
        self.policy.fixed_salary_days = 26
        self.policy.save()
        s = calculate_payroll(self.emp, 2026, 8, policy=self.policy)
        self.assertEqual(s.salary_days, 26)


class BonusForecastTests(Base):
    """Policy default: 12 months service, paid every October, 1 x CTC."""

    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser("bonusboss", "bb@x.com", "pw")
        self.client.force_login(self.admin)
        # self.emp joined 2024-01-01 -> eligible.
        self.new = Employee.objects.create(
            emp_id="N1", name="New Joiner", joining_date=date(2025, 12, 15),
            mobile_number="7777777777", ctc_pm=Decimal("20000"),
            designation="Helper", location=self.loc, shift_rule=self.shift,
        )
        self.almost = Employee.objects.create(
            emp_id="N2", name="Almost There", joining_date=date(2025, 11, 10),
            mobile_number="6666666666", ctc_pm=Decimal("18000"), yearly_bonus=Decimal("15000"),
            designation="Helper", location=self.loc, shift_rule=self.shift,
        )

    def test_forecast_statuses_and_amounts(self):
        from app.services.bonus_forecast import build_forecast

        rows = build_forecast([self.emp, self.new, self.almost], self.policy, 2026, 10, date(2026, 10, 16))
        by_id = {r["employee"].emp_id: r for r in rows}
        self.assertEqual(by_id["T1"]["status"], "eligible")
        self.assertEqual(by_id["T1"]["amount"], Decimal("30000.00"))
        # Eligible 10 Nov 2026 -> misses Oct 2026, next bonus Oct 2027 (manual 15000)
        self.assertEqual(by_id["N2"]["status"], "soon")
        self.assertEqual(by_id["N2"]["days_short"], 10)
        self.assertEqual(by_id["N2"]["next_payout"]["label"], "Oct 2027")
        self.assertEqual(by_id["N2"]["next_payout"]["amount"], Decimal("15000.00"))
        # Eligible 15 Dec 2026 -> also within 3 months
        self.assertEqual(by_id["N1"]["status"], "soon")

    def test_matches_payroll(self):
        from app.services.bonus_forecast import build_forecast

        for emp in (self.emp, self.new, self.almost):
            row = build_forecast([emp], self.policy, 2026, 10, date(2026, 10, 1))[0]
            self.assertEqual(row["amount"], Decimal(str(calculate_payroll(emp, 2026, 10).bonus_amount)))

    def test_page_and_export(self):
        r = self.client.get(reverse("app:bonus_forecast") + "?month=10&year=2026")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Almost There")
        self.assertContains(r, "Misses by 10 days")
        self.assertContains(r, "30,000")
        r = self.client.get(reverse("app:bonus_forecast") + "?month=10&year=2026&status=eligible")
        self.assertNotContains(r, "Almost There")
        r = self.client.get(reverse("app:bonus_forecast_export") + "?month=10&year=2026")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"PK"))

    def test_inr_filter(self):
        from app.templatetags.hrm_format import inr
        self.assertEqual(inr(12345678), "1,23,45,678")
        self.assertEqual(inr(999), "999")
        self.assertEqual(inr(1500.5, 2), "1,500.50")

    def test_needs_payroll_permission(self):
        u = User.objects.create_user("exec2", password="pw")
        self.client.force_login(u)
        self.assertNotEqual(self.client.get(reverse("app:bonus_forecast")).status_code, 200)
