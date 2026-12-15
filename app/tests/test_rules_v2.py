"""
Tests for a fully customised rule set.

PeopleDesk ships with neutral defaults (see test_policy_defaults.py). These
tests set an example organisation's own values on the Policy Settings
(10-hour branch / plant shifts, 15 min grace, 4 marks = half day, one
permission a month, a Rs.100 late fine, offs per 7 days, 14:30 half-day
split ...) and check that every rule follows the settings:
  branch / plant paid offs, monthly-hours overtime, late fine, branch shifts,
  main-office late rule + permission, advances / loans, average-salary bonus,
  payslip e-mail (payroll / contract staff).

Run:  python manage.py test app
"""

import calendar
from datetime import date, time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase
from django.urls import reverse

from app.models import (
    AdvanceRecovery,
    Attendance,
    Employee,
    EmployeeAdvance,
    Holiday,
    HRPolicy,
    Location,
    Payroll,
    SalaryRevision,
    ShiftAssignment,
    ShiftRule,
)
from app.roles import ensure_roles
from app.services.hr_rules import evaluate_day
from app.services.payroll import (
    average_ctc,
    calculate_payroll,
    ops_offs_thresholds,
    save_payroll,
)

# An example organisation's own rules, entered on the Policy Settings page.
EXAMPLE_ORG_RULES = {
    "half_day_below_hours": Decimal("5"),
    "late_marks_per_half_day": 4,
    "office_grace_minutes": 15,
    "office_permissions_per_month": 1,
    "office_half_day_split": time(14, 30),
    "ops_shift_hours": Decimal("10"),
    "plant_shift_hours": Decimal("10"),
    "ops_days_per_paid_off": 7,
    "ops_late_fine": Decimal("100"),
    "ops_grace_minutes": 15,
    "ops_middle_shift_start": time(10, 0),
    "ops_middle_shift_end": time(20, 0),
    "factory_missing_punch_hours": Decimal("5"),
}


def use_example_org_rules():
    policy = HRPolicy.get_solo()
    for field, value in EXAMPLE_ORG_RULES.items():
        setattr(policy, field, value)
    policy.save()
    return HRPolicy.get_solo()


class RulesBase(TestCase):
    def setUp(self):
        ensure_roles()
        self.policy = use_example_org_rules()
        self.shop = Location.objects.create(
            name="Shop A", location_type="OUTLET",
            opening_time=time(7, 0),
        )
        self.factory = Location.objects.create(name="Factory X", location_type="FACTORY")
        self.office = Location.objects.create(name="HO X", location_type="HO")
        self.ho_shift = ShiftRule.objects.create(
            code="HOX", name="Head Office", shift_start=time(10, 0), shift_end=time(19, 0),
            required_hours=9, concession_minutes=15, weekly_off_day=6, weekly_off_is_fixed=True,
        )
        self.ops = Employee.objects.create(
            emp_id="O1", name="Outlet Person", joining_date=date(2024, 1, 1),
            mobile_number="9000000001", ctc_pm=Decimal("30000"), designation="Counter Sales",
            location=self.shop, shift_rule=self.ho_shift,
        )
        self.ho = Employee.objects.create(
            emp_id="H1", name="Office Person", joining_date=date(2024, 1, 1),
            mobile_number="9000000002", ctc_pm=Decimal("31000"), designation="Accounts",
            location=self.office, shift_rule=self.ho_shift,
        )

    def put(self, emp, d, status="", i=None, o=None):
        values = evaluate_day(emp, d, status, i, o, policy=self.policy)
        values["raw_status"] = status
        Attendance.objects.update_or_create(employee=emp, attendance_date=d, defaults=values)
        return values

    def work_days(self, emp, year, month, n, start=time(10, 0), end=time(20, 0)):
        """Work the first n days of the month (10 h), rest rotational off."""
        for d in range(1, calendar.monthrange(year, month)[1] + 1):
            day = date(year, month, d)
            if d <= n:
                self.put(emp, day, "P", start, end)
            else:
                self.put(emp, day, "WO")


class PaidOffTests(RulesBase):
    def test_thresholds(self):
        self.assertEqual(ops_offs_thresholds(30, 30, self.policy), [7, 14, 21, 26])
        self.assertEqual(ops_offs_thresholds(31, 31, self.policy), [7, 14, 21, 27])
        self.assertEqual(ops_offs_thresholds(28, 28, self.policy), [7, 14, 21, 24])

    def test_26_days_in_30_day_month_is_full_salary(self):
        self.work_days(self.ops, 2026, 11, 26)
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertEqual(s.earned_offs, 4)
        self.assertEqual(s.paid_days, 30)
        self.assertEqual(s.lop_days, 0)
        self.assertEqual(s.overtime_hours, 0)
        self.assertEqual(s.net_salary, 30000)

    def test_partial_offs(self):
        self.work_days(self.ops, 2026, 11, 20)  # 7 and 14 reached -> 2 offs
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertEqual(s.earned_offs, 2)
        self.assertEqual(s.paid_days, 22)
        self.assertEqual(s.attendance_deduction, 8000.0)  # 8 days x 1000

        self.work_days(self.ops, 2026, 11, 21)
        self.assertEqual(calculate_payroll(self.ops, 2026, 11).earned_offs, 3)
        self.work_days(self.ops, 2026, 11, 6)
        self.assertEqual(calculate_payroll(self.ops, 2026, 11).earned_offs, 0)

    def test_31_day_month_needs_27(self):
        self.ops.ctc_pm = Decimal("31000")
        self.ops.save()
        self.work_days(self.ops, 2026, 12, 26)
        s = calculate_payroll(self.ops, 2026, 12)
        self.assertEqual(s.earned_offs, 3)
        self.assertEqual(s.paid_days, 29)
        self.work_days(self.ops, 2026, 12, 27)
        s = calculate_payroll(self.ops, 2026, 12)
        self.assertEqual(s.earned_offs, 4)
        self.assertEqual(s.paid_days, 31)
        self.assertEqual(s.net_salary, 31000)

    def test_half_day_counts_half(self):
        self.work_days(self.ops, 2026, 11, 26)
        Attendance.objects.filter(employee=self.ops, attendance_date=date(2026, 11, 3)).update(status="HD")
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertEqual(s.credited_days, 25.5)
        self.assertEqual(s.earned_offs, 3)
        self.assertEqual(s.paid_days, 28.5)

    def test_no_attendance_is_flagged_not_zero(self):
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertTrue(s.no_attendance)
        self.assertEqual(s.net_salary, 30000)


class OvertimeTests(RulesBase):
    def test_10_hours_per_earned_leave(self):
        # 26 days worked -> 4 leaves -> 40 h; 21 days -> 3 leaves -> 30 h
        self.work_days(self.ops, 2026, 11, 26)
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertEqual(s.credited_hours, 260 + 40)
        self.work_days(self.ops, 2026, 11, 21)
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertEqual(s.earned_offs, 3)
        self.assertEqual(s.credited_hours, 210 + 30)

    def test_working_all_30_days_gives_40_hours_ot(self):
        self.work_days(self.ops, 2026, 11, 30)
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertEqual(s.paid_days, 30)
        self.assertEqual(s.ot_threshold_hours, 300)
        self.assertEqual(s.overtime_hours, 40)
        self.assertEqual(s.overtime_pay, 4000.0)  # 30000 / 300 x 40
        self.assertEqual(s.net_salary, 34000)

    def test_long_days_ot(self):
        self.work_days(self.ops, 2026, 11, 26, start=time(10, 0), end=time(21, 0))  # 11 h
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertEqual(s.overtime_hours, 26)   # 286 + 40 - 300
        self.assertEqual(s.overtime_pay, 2600.0)

    def test_31_day_month_rate_is_ctc_over_310(self):
        self.ops.ctc_pm = Decimal("31000")
        self.ops.save()
        self.work_days(self.ops, 2026, 12, 31)
        s = calculate_payroll(self.ops, 2026, 12)
        self.assertEqual(s.ot_threshold_hours, 310)
        self.assertEqual(s.overtime_hours, 40)
        self.assertEqual(s.overtime_pay, 4000.0)


class OutletAttendanceTests(RulesBase):
    MON = date(2026, 11, 2)

    def test_shop_shift_auto_detect_and_late(self):
        v = self.put(self.ops, self.MON, "P", time(7, 10), time(17, 0))
        self.assertFalse(v["is_late_mark"])
        self.assertTrue(v["applied_shift"].startswith("Opening 07:00-17:00"))
        v = self.put(self.ops, self.MON, "P", time(10, 20), time(20, 0))
        self.assertTrue(v["is_late_mark"])
        self.assertTrue(v["applied_shift"].startswith("Middle"))
        v = self.put(self.ops, self.MON, "P", time(10, 14), time(20, 0))
        self.assertFalse(v["is_late_mark"])

    def test_outlet_third_shift_from_closing_time(self):
        self.shop.closing_time = time(22, 0)
        self.shop.save()
        self.ops.refresh_from_db()
        from app.services.hr_rules import shop_shifts
        self.assertEqual(
            [(label, f"{a:%H:%M}", f"{b:%H:%M}") for label, a, b, *_ in shop_shifts(self.shop, self.policy)],
            [("Opening", "07:00", "17:00"), ("Middle", "10:00", "20:00"), ("Closing", "12:00", "22:00")],
        )
        v = self.put(self.ops, self.MON, "P", time(12, 14), time(22, 0))
        self.assertFalse(v["is_late_mark"])
        self.assertEqual(v["applied_shift"], "Closing 12:00-22:00")
        v = self.put(self.ops, self.MON, "P", time(12, 30), time(22, 0))
        self.assertTrue(v["is_late_mark"])
        self.assertEqual(v["late_minutes"], 30)
        # shop closing at 20:00 -> closing shift = middle shift, shown once
        self.shop.closing_time = time(20, 0)
        self.assertEqual(len(shop_shifts(self.shop, self.policy)), 2)

    def test_factory_no_late_marks(self):
        emp = Employee.objects.create(
            emp_id="F3", name="Factory Three", joining_date=date(2024, 1, 1),
            mobile_number="9000000006", ctc_pm=Decimal("20000"), designation="Production",
            location=self.factory,
        )
        v = self.put(emp, self.MON, "P", time(23, 40), time(9, 40))
        self.assertEqual(v["status"], "P")
        self.assertEqual(v["work_duration"], timedelta(hours=10))
        self.assertFalse(v["is_late_mark"])

    def test_late_fine_100_per_day_no_half_day(self):
        self.work_days(self.ops, 2026, 11, 26)
        for d in (3, 4, 5, 6, 7):
            self.put(self.ops, date(2026, 11, d), "P", time(10, 30), time(20, 30))
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertEqual(s.late_marks, 5)
        self.assertEqual(s.late_fine, 500.0)
        self.assertEqual(s.late_penalty_days, 0)
        self.assertEqual(s.net_salary, 29500)

    def test_holiday_is_working_day_for_outlets(self):
        Holiday.objects.create(holiday_date=self.MON, name="Diwali")
        self.assertEqual(self.put(self.ops, self.MON, "")["status"], "A")
        self.assertEqual(self.put(self.ops, self.MON, "P", time(10, 0), time(20, 0))["status"], "P")
        # head office still gets it off
        self.assertEqual(self.put(self.ho, self.MON, "")["status"], "H")

    def test_work_on_rotational_off_is_normal_day(self):
        v = self.put(self.ops, self.MON, "WO", time(10, 0), time(20, 0))
        self.assertEqual(v["status"], "P")
        self.assertEqual(v["extra_day_credit"], 0)

    def test_no_shop_timing_no_late(self):
        self.shop.opening_time = None
        self.shop.save()
        self.ops.refresh_from_db()
        v = self.put(self.ops, self.MON, "P", time(13, 0), time(23, 0))
        self.assertFalse(v["is_late_mark"])

    def test_factory_roster_night_shift(self):
        night = ShiftRule.objects.create(
            code="FN", name="Factory Night", shift_start=time(20, 0), shift_end=time(6, 0),
            required_hours=10, weekly_off_is_fixed=False, concession_minutes=15,
        )
        emp = Employee.objects.create(
            emp_id="F1", name="Factory Person", joining_date=date(2024, 1, 1),
            mobile_number="9000000003", ctc_pm=Decimal("20000"), designation="Production",
            location=self.factory,
        )
        ShiftAssignment.objects.create(employee=emp, shift_rule=night, start_date=date(2026, 11, 1),
                                       end_date=date(2026, 11, 10))
        v = self.put(emp, self.MON, "P", time(20, 25), time(6, 0))
        self.assertTrue(v["is_late_mark"])
        self.assertEqual(v["applied_shift"], "Factory Night")
        v = self.put(emp, self.MON, "P", time(20, 10), time(6, 0))
        self.assertFalse(v["is_late_mark"])


class MissingPunchTests(RulesBase):
    MON = date(2026, 11, 2)

    def make_factory_emp(self):
        return Employee.objects.create(
            emp_id="F2", name="Factory Two", joining_date=date(2024, 1, 1),
            mobile_number="9000000005", ctc_pm=Decimal("30000"), designation="Production",
            location=self.factory,
        )

    def test_only_in_or_only_out_is_half_day_for_everyone(self):
        fac = self.make_factory_emp()
        for emp in (self.ops, self.ho, fac):
            self.assertEqual(self.put(emp, self.MON, "P", time(10, 0), None)["status"], "HD")
            self.assertEqual(self.put(emp, self.MON, "P", None, time(19, 0))["status"], "HD")
            self.assertEqual(self.put(emp, self.MON, "A", time(10, 0), None)["status"], "HD")

    def test_factory_missing_punch_counts_5_hours(self):
        fac = self.make_factory_emp()
        self.work_days(fac, 2026, 11, 30)  # 300 h worked
        self.put(fac, date(2026, 11, 3), "P", time(10, 0), None)  # missing OUT
        s = calculate_payroll(fac, 2026, 11)
        self.assertEqual(s.half_day_absent_days, 1)
        self.assertEqual(s.missing_punch_hours, 5)
        # 290 worked + 5 missing-punch + 40 for 4 offs = 335 -> 35 h OT
        self.assertEqual(s.credited_hours, 335)
        self.assertEqual(s.overtime_hours, 35)

    def test_outlet_missing_punch_counts_0_hours(self):
        self.work_days(self.ops, 2026, 11, 30)
        self.put(self.ops, date(2026, 11, 3), "P", time(10, 0), None)
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertEqual(s.missing_punch_hours, 0)
        self.assertEqual(s.credited_hours, 330)


class Factory24hTests(RulesBase):
    def setUp(self):
        super().setUp()
        self.fac = Employee.objects.create(
            emp_id="F9", name="Night Worker", joining_date=date(2024, 1, 1),
            mobile_number="9000000009", ctc_pm=Decimal("30000"), designation="Production",
            location=self.factory,
        )

    def test_pairing(self):
        from datetime import datetime
        from app.services.hr_rules import pair_factory_punches

        dt = datetime
        days = pair_factory_punches([
            dt(2026, 11, 2, 20, 0), dt(2026, 11, 3, 6, 0),      # night: Mon -> Tue
            dt(2026, 11, 3, 21, 0), dt(2026, 11, 4, 1, 0),      # Tue night, break
            dt(2026, 11, 4, 1, 30), dt(2026, 11, 4, 7, 0),      # back after 30 min
            dt(2026, 11, 5, 8, 0),                               # only IN
            dt(2026, 11, 6, 9, 0), dt(2026, 11, 6, 19, 0),      # day shift
        ], self.policy)
        self.assertEqual(days[date(2026, 11, 2)][:2], (dt(2026, 11, 2, 20, 0), dt(2026, 11, 3, 6, 0)))
        self.assertNotIn(date(2026, 11, 4), days)
        self.assertEqual(days[date(2026, 11, 3)][:2], (dt(2026, 11, 3, 21, 0), dt(2026, 11, 4, 7, 0)))
        self.assertEqual(days[date(2026, 11, 5)][:2], (dt(2026, 11, 5, 8, 0), None))
        self.assertEqual(days[date(2026, 11, 6)][:2], (dt(2026, 11, 6, 9, 0), dt(2026, 11, 6, 19, 0)))

    def test_excel_rows_in_today_out_tomorrow(self):
        from app.services.hr_rules import repair_factory_overnight

        # As the device report shows a night shift: IN on Mon row, OUT on Tue row
        self.put(self.fac, date(2026, 11, 2), "P", time(20, 0), None)
        self.put(self.fac, date(2026, 11, 3), "P", time(6, 0), None)
        self.assertEqual(Attendance.objects.get(employee=self.fac, attendance_date=date(2026, 11, 2)).status, "HD")

        changed = repair_factory_overnight(self.fac, date(2026, 11, 2), date(2026, 11, 3))
        self.assertEqual(changed, 2)
        mon = Attendance.objects.get(employee=self.fac, attendance_date=date(2026, 11, 2))
        tue = Attendance.objects.get(employee=self.fac, attendance_date=date(2026, 11, 3))
        self.assertEqual((mon.status, mon.in_time, mon.out_time), ("P", time(20, 0), time(6, 0)))
        self.assertEqual(mon.work_duration, timedelta(hours=10))
        self.assertFalse(mon.missing_punch)
        self.assertTrue(mon.applied_shift.startswith("Night - OUT 03 Nov 06:00"))
        self.assertEqual(tue.status, "A")
        # running again changes nothing
        self.assertEqual(repair_factory_overnight(self.fac, date(2026, 11, 2), date(2026, 11, 3)), 0)

    def test_recalculate_repairs_old_imports(self):
        from app.services.hr_rules import recalculate_attendance

        self.put(self.fac, date(2026, 11, 2), "P", time(22, 0), None)
        self.put(self.fac, date(2026, 11, 3), "P", time(8, 0), time(22, 5))  # OUT of Mon + IN of Tue night
        self.put(self.fac, date(2026, 11, 4), "P", time(8, 0), None)
        recalculate_attendance(Attendance.objects.filter(employee=self.fac))
        rows = {a.attendance_date.day: a for a in Attendance.objects.filter(employee=self.fac)}
        self.assertEqual((rows[2].in_time, rows[2].out_time, rows[2].status), (time(22, 0), time(8, 0), "P"))
        self.assertEqual((rows[3].in_time, rows[3].out_time, rows[3].status), (time(22, 5), time(8, 0), "P"))
        self.assertEqual(rows[4].status, "A")

    def test_stray_punch_ignored_when_day_has_full_night_shift(self):
        from app.services.hr_rules import recalculate_attendance

        # real case: stray 00:11 tap, then night shift 23:11 -> 08:04 next day
        self.put(self.fac, date(2026, 8, 15), "P", time(0, 11), time(23, 11))
        self.put(self.fac, date(2026, 8, 16), "WOP", time(8, 4), None)
        recalculate_attendance(Attendance.objects.filter(employee=self.fac))
        d15 = Attendance.objects.get(employee=self.fac, attendance_date=date(2026, 8, 15))
        d16 = Attendance.objects.get(employee=self.fac, attendance_date=date(2026, 8, 16))
        self.assertEqual((d15.in_time, d15.out_time, d15.status), (time(23, 11), time(8, 4), "P"))
        self.assertEqual(d15.work_duration, timedelta(hours=8, minutes=53))
        self.assertEqual(d16.status, "WO")

    def test_live_punches_in_today_out_tomorrow(self):
        from app.models import PunchLog
        from app.services.biometric.punches import build_attendance
        from django.utils import timezone as tz
        from datetime import datetime

        mon, tue = date(2026, 11, 2), date(2026, 11, 3)
        for when in (datetime(2026, 11, 2, 20, 5), datetime(2026, 11, 3, 6, 10)):
            PunchLog.objects.create(
                employee_code="F9", employee=self.fac, source="API_PULL",
                punch_time=tz.make_aware(when, tz.get_current_timezone()),
            )
        build_attendance(mon, tue)
        a = Attendance.objects.get(employee=self.fac, attendance_date=mon)
        self.assertEqual((a.status, a.in_time, a.out_time), ("P", time(20, 5), time(6, 10)))
        self.assertFalse(Attendance.objects.filter(employee=self.fac, attendance_date=tue, status="HD").exists())
        # building only Tuesday must not treat the 06:10 OUT as a new IN
        build_attendance(tue, tue)
        self.assertFalse(Attendance.objects.filter(employee=self.fac, attendance_date=tue, status="HD").exists())


class HeadOfficeTests(RulesBase):
    def fill(self):
        for d in range(1, 31):
            day = date(2026, 11, d)
            if day.weekday() == 6:
                self.put(self.ho, day, "")
            else:
                self.put(self.ho, day, "P", time(10, 0), time(19, 0))

    def late(self, days, at):
        for d in days:
            self.put(self.ho, date(2026, 11, d), "P", at, time(19, 0))

    def test_sunday_off(self):
        self.assertEqual(self.put(self.ho, date(2026, 11, 1), "")["status"], "WO")

    def test_office_time_set_by_hr(self):
        self.office.opening_time, self.office.closing_time = time(10, 0), time(19, 0)
        self.office.save()
        self.ho.refresh_from_db()
        mon = date(2026, 11, 2)
        v = self.put(self.ho, mon, "P", time(10, 14), time(19, 0))
        self.assertFalse(v["is_late_mark"])
        self.assertEqual(v["applied_shift"], "Office 10:00-19:00")
        self.assertTrue(self.put(self.ho, mon, "P", time(10, 20), time(19, 0))["is_late_mark"])

        # HR changes office time to 09:30-18:30 and grace to 10 min
        self.office.opening_time, self.office.closing_time = time(9, 30), time(18, 30)
        self.office.save()
        self.ho.refresh_from_db()
        self.policy.office_grace_minutes = 10
        v = self.put(self.ho, mon, "P", time(9, 45), time(18, 30))
        self.assertTrue(v["is_late_mark"])
        self.assertEqual(v["late_minutes"], 15)
        self.assertFalse(self.put(self.ho, mon, "P", time(9, 39), time(18, 30))["is_late_mark"])
        self.assertEqual(self.put(self.ho, mon, "P", time(9, 30), time(18, 0))["early_leave_minutes"], 30)

    def test_office_weekly_off_from_hr_rules(self):
        self.policy.office_weekly_off_day = 5  # Saturday
        self.assertEqual(self.put(self.ho, date(2026, 11, 7), "")["status"], "WO")   # Saturday
        self.assertEqual(self.put(self.ho, date(2026, 11, 8), "")["status"], "A")    # Sunday now working

    def test_permission_forgives_one_late_within_hour(self):
        self.fill()
        self.late([2, 3, 4, 5], time(10, 30))  # 4 lates, one is a permission
        s = calculate_payroll(self.ho, 2026, 11)
        self.assertEqual(s.permissions_used, 1)
        self.assertEqual(s.effective_late_marks, 3)
        self.assertEqual(s.late_penalty_days, 0)
        self.late([6], time(10, 30))  # 5th late -> 4 counted -> half day
        s = calculate_payroll(self.ho, 2026, 11)
        self.assertEqual(s.late_penalty_days, 0.5)
        self.assertEqual(s.late_fine, 0)

    def test_8_counted_lates_full_day(self):
        self.fill()
        self.late([2, 3, 4, 5, 6, 7, 9, 10], time(11, 30))  # > 60 min, no permission
        s = calculate_payroll(self.ho, 2026, 11)
        self.assertEqual(s.permissions_used, 0)
        self.assertEqual(s.late_penalty_days, 1.0)


class BonusTests(RulesBase):
    def test_average_salary_bonus(self):
        emp = Employee.objects.create(
            emp_id="B1", name="Bonus Person", joining_date=date(2025, 1, 1),
            mobile_number="9000000004", ctc_pm=Decimal("10000"), designation="Cashier",
            location=self.shop,
        )
        emp._ctc_effective_from = date(2025, 7, 1)
        emp.ctc_pm = Decimal("12000")
        emp.save()
        self.assertEqual(SalaryRevision.objects.filter(employee=emp).count(), 2)
        self.assertEqual(average_ctc(emp, 2026, 1), Decimal("11000"))

        self.policy.bonus_payout = HRPolicy.BonusPayout.ANNIVERSARY
        self.policy.save()
        self.assertEqual(calculate_payroll(emp, 2026, 1, policy=self.policy).bonus_amount, 11000.0)
        self.assertEqual(calculate_payroll(emp, 2026, 2, policy=self.policy).bonus_amount, 0)

    def test_no_increase_full_salary(self):
        self.policy.bonus_payout = HRPolicy.BonusPayout.ANNIVERSARY
        self.policy.save()
        self.assertEqual(calculate_payroll(self.ops, 2027, 1, policy=self.policy).bonus_amount, 30000.0)


class AdvanceTests(RulesBase):
    def test_advance_and_loan_recovery(self):
        self.work_days(self.ops, 2026, 11, 26)
        self.work_days(self.ops, 2026, 12, 27)
        adv = EmployeeAdvance.objects.create(
            employee=self.ops, kind="ADVANCE", amount=Decimal("3000"), installment=Decimal("3000"),
            given_on=date(2026, 11, 5), recover_from=date(2026, 11, 1),
        )
        loan = EmployeeAdvance.objects.create(
            employee=self.ops, kind="LOAN", amount=Decimal("10000"), installment=Decimal("2500"),
            given_on=date(2026, 11, 5), recover_from=date(2026, 11, 20),
        )
        self.assertEqual(loan.recover_from, date(2026, 11, 1))

        p, _ = save_payroll(self.ops, 2026, 11)
        self.assertEqual(p.advance_deduction, Decimal("5500.00"))
        self.assertEqual(p.net_salary, Decimal("24500.00"))
        # re-generating the same month does not double-count
        p, _ = save_payroll(self.ops, 2026, 11)
        self.assertEqual(p.advance_deduction, Decimal("5500.00"))
        self.assertEqual(adv.outstanding, 0)
        self.assertEqual(loan.outstanding, Decimal("7500.00"))

        p, _ = save_payroll(self.ops, 2026, 12)
        self.assertEqual(p.advance_deduction, Decimal("2500.00"))
        self.assertEqual(AdvanceRecovery.objects.filter(advance=loan).count(), 2)

    def test_advance_never_makes_salary_negative(self):
        self.work_days(self.ops, 2026, 11, 3)
        EmployeeAdvance.objects.create(
            employee=self.ops, kind="ADVANCE", amount=Decimal("50000"), installment=Decimal("50000"),
            given_on=date(2026, 11, 1), recover_from=date(2026, 11, 1),
        )
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertEqual(s.net_salary, 0)
        self.assertGreater(s.advance_deduction, 0)

    def test_advances_page(self):
        admin = User.objects.create_superuser("advboss", "a@x.com", "pw")
        self.client.force_login(admin)
        r = self.client.post(reverse("app:advance_list"), {
            "employee": self.ops.pk, "kind": "ADVANCE", "amount": "2000",
            "given_on": "2026-11-05", "recover_from": "2026-11", "installment": "", "remarks": "",
        })
        self.assertEqual(r.status_code, 302)
        adv = EmployeeAdvance.objects.get(employee=self.ops)
        self.assertEqual(adv.installment, Decimal("2000"))
        self.assertContains(self.client.get(reverse("app:advance_list")), "Outlet Person")


class SalaryMailTests(RulesBase):
    def setUp(self):
        super().setUp()
        p = self.policy
        p.onroll_email_user = "hr@org.example"
        p.offroll_email_user = "slips.other@mail.example"
        p.company_name = "Example Org Pvt. Ltd."
        p.save()
        # SMTP passwords come from .env (settings), never from the database.
        overrides = self.settings(ONROLL_EMAIL_PASSWORD="x", OFFROLL_EMAIL_PASSWORD="y")
        overrides.enable()
        self.addCleanup(overrides.disable)
        self.ops.email = "ops@example.com"
        self.ops.employment_type = "OFF_ROLL"
        self.ops.save()
        self.ho.email = "ho@example.com"
        self.ho.save()
        self.work_days(self.ops, 2026, 11, 26)
        save_payroll(self.ops, 2026, 11)
        save_payroll(self.ho, 2026, 11)
        self.admin = User.objects.create_superuser("mailboss", "m@x.com", "pw")
        self.client.force_login(self.admin)

    def test_on_roll_and_off_roll_accounts(self):
        r = self.client.post(reverse("app:payroll_email_slips"), {
            "month": "11", "year": "2026", "scope": "filter", "only_unsent": "0",
        })
        self.assertEqual(r.status_code, 302)
        self.assertEqual(len(mail.outbox), 2)
        by_to = {m.to[0]: m for m in mail.outbox}
        on, off = by_to["ho@example.com"], by_to["ops@example.com"]
        self.assertIn("hr@org.example", on.from_email)
        self.assertIn("Example Org", on.subject + on.body)
        self.assertIn("slips.other@mail.example", off.from_email)
        self.assertNotIn("Example Org", off.subject + off.body + off.from_email)
        self.assertEqual(off.attachments[0][2], "application/pdf")
        self.assertTrue(Payroll.objects.get(employee=self.ops, month=11).slip_emailed_at)

        # only-unsent skips both now
        self.client.post(reverse("app:payroll_email_slips"), {
            "month": "11", "year": "2026", "scope": "filter", "only_unsent": "1",
        })
        self.assertEqual(len(mail.outbox), 2)

    def test_off_roll_pdf_has_no_company_name(self):
        import io
        try:
            from pypdf import PdfReader
        except ImportError:
            self.skipTest("pypdf not installed")

        from app.services.salary_mail import build_slip_pdf
        s = calculate_payroll(self.ops, 2026, 11)
        text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(build_slip_pdf(self.ops, s, self.policy))).pages)
        self.assertNotIn("Example Org", text)
        s = calculate_payroll(self.ho, 2026, 11)
        text = "".join(page.extract_text() for page in PdfReader(io.BytesIO(build_slip_pdf(self.ho, s, self.policy))).pages)
        self.assertIn("Example Org", text)

    def test_hr_rules_page_saves_locations(self):
        from app.forms import HRPolicyForm

        r = self.client.get(reverse("app:hr_rules"))
        self.assertContains(r, "Locations &amp; shop timings")
        self.assertContains(r, "Payslip email")

        form = HRPolicyForm(instance=self.policy)
        data = {}
        for name, field in form.fields.items():
            value = form.initial.get(name)
            if isinstance(value, bool):
                if value:
                    data[name] = "on"
                continue
            data[name] = "" if value is None else str(value)
        data["ops_late_fine"] = "150"
        locations = list(Location.objects.order_by("name"))
        data.update({"loc-TOTAL_FORMS": str(len(locations)), "loc-INITIAL_FORMS": str(len(locations)),
                     "loc-MIN_NUM_FORMS": "0", "loc-MAX_NUM_FORMS": "1000"})
        for i, loc in enumerate(locations):
            data[f"loc-{i}-id"] = str(loc.pk)
            data[f"loc-{i}-location_type"] = loc.location_type
            data[f"loc-{i}-opening_time"] = "08:00" if loc == self.shop else ""
            data[f"loc-{i}-closing_time"] = "23:00" if loc == self.shop else ""
        r = self.client.post(reverse("app:hr_rules"), data)
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        self.shop.refresh_from_db()
        self.assertEqual(self.shop.opening_time, time(8, 0))
        self.assertEqual(self.shop.closing_time, time(23, 0))
        self.assertEqual(HRPolicy.get_solo().ops_late_fine, Decimal("150"))



class OutletShiftRuleTests(RulesBase):
    """Outlet shifts as Shift rules - shared by time, linked to outlets."""

    MON = date(2026, 11, 2)

    def setUp(self):
        super().setUp()
        from app.services.outlet_shifts import link_automatic_rules

        self.shop.closing_time = time(22, 0)
        self.shop.save()
        self.shop2 = Location.objects.create(
            name="Shop B", location_type="OUTLET", opening_time=time(7, 0), closing_time=time(23, 0),
        )
        link_automatic_rules(self.shop, self.policy)
        link_automatic_rules(self.shop2, self.policy)
        self.ops2 = Employee.objects.create(
            emp_id="O2", name="Outlet Two", joining_date=date(2024, 1, 1),
            mobile_number="9000000020", ctc_pm=Decimal("30000"), designation="Counter Sales",
            location=self.shop2,
        )

    def test_rules_are_shared_by_time(self):
        opening = ShiftRule.objects.get(name="Opening 07:00-17:00")
        self.assertEqual(set(opening.outlets.all()), {self.shop, self.shop2})
        self.assertEqual(ShiftRule.objects.get(name="Middle 10:00-20:00").outlets.count(), 2)
        self.assertEqual(list(ShiftRule.objects.get(name="Closing 12:00-22:00").outlets.all()), [self.shop])
        self.assertEqual(list(ShiftRule.objects.get(name="Closing 13:00-23:00").outlets.all()), [self.shop2])

    def test_late_uses_linked_rule_and_its_grace(self):
        v = self.put(self.ops, self.MON, "P", time(12, 14), time(22, 0))
        self.assertEqual(v["applied_shift"], "Closing 12:00-22:00")
        self.assertFalse(v["is_late_mark"])
        rule = ShiftRule.objects.get(name="Closing 12:00-22:00")
        rule.concession_minutes = 5
        rule.save()
        self.assertTrue(self.put(self.ops, self.MON, "P", time(12, 14), time(22, 0))["is_late_mark"])

    def test_editing_rule_time_changes_all_its_outlets_and_name(self):
        rule = ShiftRule.objects.get(name="Opening 07:00-17:00")
        rule.shift_start, rule.shift_end = time(9, 0), time(19, 0)
        rule.save()
        rule.refresh_from_db()
        self.assertEqual(rule.name, "Opening 09:00-19:00")
        for emp in (self.ops, self.ops2):
            emp.refresh_from_db()
            v = self.put(emp, self.MON, "P", time(9, 10), time(19, 0))
            self.assertEqual(v["applied_shift"], "Opening 09:00-19:00")
            self.assertFalse(v["is_late_mark"])

    def test_outlet_linked_to_a_custom_rule(self):
        custom = ShiftRule.objects.create(
            code="BRANCHA-SPECIAL", name="Branch A special 09:00", shift_start=time(9, 0), shift_end=time(19, 0),
            required_hours=10, concession_minutes=15, weekly_off_is_fixed=False,
        )
        custom.outlets.add(self.shop)
        v = self.put(self.ops, self.MON, "P", time(9, 20), time(19, 0))
        self.assertEqual(v["applied_shift"], "Branch A special 09:00")
        self.assertTrue(v["is_late_mark"])
        # Shop B unaffected
        self.assertNotEqual(self.put(self.ops2, self.MON, "P", time(9, 20), time(19, 0))["applied_shift"], "Branch A special 09:00")

    def test_opening_change_on_hr_rules_moves_only_that_outlet(self):
        from app.services.outlet_shifts import relink_after_change

        self.shop.opening_time = time(8, 0)
        self.shop.save()
        relink_after_change([(self.shop, ["opening_time"])], self.policy)
        names = sorted(r.name for r in self.shop.outlet_shift_rules.all())
        self.assertEqual(names, ["Closing 12:00-22:00", "Middle 10:00-20:00", "Opening 08:00-18:00"])
        self.assertEqual(
            list(ShiftRule.objects.get(name="Opening 07:00-17:00").outlets.all()), [self.shop2],
        )

    def test_admin_pages(self):
        admin = User.objects.create_superuser("ruleboss", "r@x.com", "pw")
        self.client.force_login(admin)
        r = self.client.get(reverse("admin:app_shiftrule_changelist"))
        self.assertContains(r, "Opening 07:00-17:00")
        self.assertContains(r, "Shop A")
        rule = ShiftRule.objects.get(name="Middle 10:00-20:00")
        self.assertEqual(self.client.get(reverse("admin:app_shiftrule_change", args=[rule.pk])).status_code, 200)
        r = self.client.get(reverse("app:hr_rules"))
        self.assertContains(r, "Shift rules used")
        self.assertContains(r, "Closing 12:00-22:00")



class EarlyGoingTests(RulesBase):
    """Early going follows the same rule as late coming."""

    def setUp(self):
        super().setUp()
        self.office.opening_time, self.office.closing_time = time(10, 0), time(19, 0)
        self.office.save()
        self.ho.refresh_from_db()

    def fill_ho(self):
        for d in range(1, 31):
            day = date(2026, 11, d)
            self.put(self.ho, day, "" if day.weekday() == 6 else "P", None if day.weekday() == 6 else time(10, 0),
                     None if day.weekday() == 6 else time(19, 0))

    def test_early_mark_after_grace(self):
        mon = date(2026, 11, 2)
        v = self.put(self.ho, mon, "P", time(10, 0), time(18, 50))
        self.assertFalse(v["is_early_mark"])      # 10 min early, within 15 min grace
        v = self.put(self.ho, mon, "P", time(10, 0), time(18, 30))
        self.assertTrue(v["is_early_mark"])
        self.assertEqual(v["early_leave_minutes"], 30)

    def test_head_office_late_and_early_count_together(self):
        self.fill_ho()
        # 2 late + 2 early (all > 60 min, so no permission) = 4 marks -> half day
        self.put(self.ho, date(2026, 11, 2), "P", time(11, 30), time(19, 0))
        self.put(self.ho, date(2026, 11, 3), "P", time(11, 30), time(19, 0))
        self.put(self.ho, date(2026, 11, 4), "P", time(10, 0), time(17, 30))
        self.put(self.ho, date(2026, 11, 5), "P", time(10, 0), time(17, 30))
        s = calculate_payroll(self.ho, 2026, 11)
        self.assertEqual((s.late_marks, s.early_marks), (2, 2))
        self.assertEqual(s.permissions_used, 0)
        self.assertEqual(s.late_penalty_days, 0.5)
        # 4 more early -> 8 marks -> full day
        for d in (6, 7, 9, 10):
            self.put(self.ho, date(2026, 11, d), "P", time(10, 0), time(17, 30))
        self.assertEqual(calculate_payroll(self.ho, 2026, 11).late_penalty_days, 1.0)

    def test_permission_covers_early_going(self):
        self.fill_ho()
        self.put(self.ho, date(2026, 11, 2), "P", time(10, 0), time(18, 15))   # 45 min early -> permission
        for d in (3, 4, 5):
            self.put(self.ho, date(2026, 11, d), "P", time(11, 30), time(19, 0))
        s = calculate_payroll(self.ho, 2026, 11)
        self.assertEqual(s.permissions_used, 1)
        self.assertEqual(s.effective_late_marks, 3)
        self.assertEqual(s.late_penalty_days, 0)

    def test_outlet_fine_for_early_going(self):
        self.work_days(self.ops, 2026, 11, 26)
        self.put(self.ops, date(2026, 11, 3), "P", time(10, 0), time(19, 0))   # 60 min early
        self.put(self.ops, date(2026, 11, 4), "P", time(10, 30), time(19, 0))  # late AND early
        s = calculate_payroll(self.ops, 2026, 11)
        self.assertEqual((s.late_marks, s.early_marks), (1, 2))
        self.assertEqual(s.late_fine, 300.0)
        self.assertEqual(s.late_penalty_days, 0)


class EmployeeRollTabsTests(RulesBase):
    """Employees page: All / On roll / Off roll tabs."""

    def setUp(self):
        super().setUp()
        self.ops.employment_type = "OFF_ROLL"
        self.ops.email = "cash.person@mail.example"
        self.ops.save()
        self.ho.email = ""
        self.ho.is_pf = Decimal("1800")
        self.ho.save()
        self.boss = User.objects.create_superuser("tabboss", "t@x.com", "pw")
        self.client.force_login(self.boss)

    def test_tabs_filter_and_counts(self):
        url = reverse("app:employee_list")
        r = self.client.get(url)
        self.assertEqual(r.context["counts"]["off"], 1)
        self.assertEqual(r.context["counts"]["on"], 1)
        self.assertContains(r, "Outlet Person")
        self.assertContains(r, "Office Person")

        r = self.client.get(url + "?roll=OFF_ROLL")
        self.assertContains(r, "Outlet Person")
        self.assertNotContains(r, "Office Person")
        self.assertContains(r, "roll-badge roll-off")
        self.assertContains(r, "cash.person@mail.example")
        self.assertContains(r, "9000000001")  # mobile shown for off roll

        r = self.client.get(url + "?roll=ON_ROLL")
        self.assertContains(r, "Office Person")
        self.assertNotContains(r, "Outlet Person")
        self.assertContains(r, "roll-badge roll-on")
        self.assertContains(r, "PF &#8377;1800")
        self.assertContains(r, "No email")
        self.assertEqual(r.context["no_email"], 1)

    def test_salary_hidden_without_payroll_permission(self):
        from unittest import mock

        self.assertContains(self.client.get(reverse("app:employee_list") + "?roll=ON_ROLL"), "CTC / month")
        with mock.patch("app.views.user_can_view_payroll", return_value=False):
            r = self.client.get(reverse("app:employee_list") + "?roll=ON_ROLL")
        self.assertNotContains(r, "CTC / month")
        self.assertNotContains(r, "&#8377;31000")

    def test_add_employee_from_off_roll_tab(self):
        r = self.client.get(reverse("app:employee_create") + "?employment_type=OFF_ROLL")
        self.assertEqual(r.context["form"].initial.get("employment_type"), "OFF_ROLL")


class HeadOfficeHalfDaySessionTests(RulesBase):
    """Head office half day = 10:00-14:30 or 14:30-19:00 (split time, no grace).
    Late / early up to 120 min = mark; more = Half Day; less than a half = Absent + HR review."""

    def setUp(self):
        super().setUp()
        self.office.opening_time, self.office.closing_time = time(10, 0), time(19, 0)
        self.office.save()
        self.ho.refresh_from_db()
        self.mon = date(2026, 11, 2)

    def day(self, i, o):
        return self.put(self.ho, self.mon, "P", i, o)

    def assertDay(self, v, status, late=False, early=False, review=False):
        self.assertEqual(
            (v["status"], v["is_late_mark"], v["is_early_mark"], v["needs_review"]),
            (status, late, early, review),
        )

    def test_first_half(self):
        v = self.day(time(10, 0), time(14, 30))
        self.assertDay(v, "HD")
        self.assertEqual(v["applied_shift"], "Office 10:00-19:00 1st half")

    def test_second_half(self):
        v = self.day(time(14, 30), time(19, 0))
        self.assertDay(v, "HD")
        self.assertEqual(v["applied_shift"], "Office 10:00-19:00 2nd half")

    def test_left_at_4pm_is_half_day_no_mark(self):
        self.assertDay(self.day(time(10, 0), time(16, 0)), "HD")

    def test_up_to_two_hours_is_a_mark(self):
        self.assertDay(self.day(time(11, 30), time(19, 0)), "P", late=True)
        self.assertDay(self.day(time(10, 0), time(17, 0)), "P", early=True)   # exactly 120 min
        self.assertDay(self.day(time(10, 0), time(18, 15)), "P", early=True)

    def test_more_than_two_hours_late_is_half_day(self):
        self.assertDay(self.day(time(12, 1), time(19, 0)), "HD")

    def test_grace_still_applies_for_full_day(self):
        self.assertDay(self.day(time(10, 15), time(18, 45)), "P")

    def test_no_grace_on_split_time(self):
        self.assertDay(self.day(time(14, 31), time(19, 0)), "A", review=True)
        self.assertDay(self.day(time(10, 0), time(14, 29)), "A", review=True)
        self.assertDay(self.day(time(15, 30), time(19, 0)), "A", review=True)
        self.assertDay(self.day(time(10, 0), time(13, 0)), "A", review=True)

    def test_neither_half_complete_is_review(self):
        self.assertDay(self.day(time(12, 30), time(16, 30)), "A", review=True)

    def test_payroll_half_day_without_mark(self):
        for d in range(1, 31):
            dd = date(2026, 11, d)
            if dd.weekday() == 6:
                self.put(self.ho, dd, "")
            else:
                self.put(self.ho, dd, "P", time(10, 0), time(19, 0))
        self.day(time(14, 30), time(19, 0))
        s = calculate_payroll(self.ho, 2026, 11)
        self.assertEqual((s.late_marks, s.early_marks), (0, 0))
        self.assertEqual(s.lop_days, 0.5)
        self.assertEqual(s.late_penalty_days, 0)

    def test_setting_zero_keeps_old_rule(self):
        self.policy.office_half_day_after_minutes = 0
        v = self.day(time(14, 30), time(19, 0))
        self.assertEqual(v["status"], "HD")      # 5-hour rule
        self.assertTrue(v["is_late_mark"])
        self.assertFalse(v["needs_review"])

    def test_hr_edit_clears_review_flag(self):
        self.day(time(10, 0), time(13, 0))
        rec = Attendance.objects.get(employee=self.ho, attendance_date=self.mon)
        self.assertTrue(rec.needs_review)
        admin = User.objects.create_superuser("hradmin", "a@x.com", "pw12345!")
        self.client.force_login(admin)
        resp = self.client.post(
            reverse("app:attendance_edit", args=[rec.pk]),
            {"status": "HD", "in_time": "10:00", "out_time": "13:00", "remarks": "Bank work for office"},
        )
        self.assertIn(resp.status_code, (200, 302))
        rec.refresh_from_db()
        self.assertEqual(rec.status, "HD")
        self.assertFalse(rec.needs_review)
        self.assertTrue(rec.manual_override)


class FactoryShiftRuleTests(RulesBase):
    """Factory uses the Shift rules linked to it: 15 min grace, Rs.100 late / early fine,
    half day = less than 5 h of the 10 h shift."""

    def setUp(self):
        super().setUp()
        self.fac = Employee.objects.create(
            emp_id="F1", name="Factory Person", joining_date=date(2024, 1, 1),
            mobile_number="9000000003", ctc_pm=Decimal("30000"), designation="Helper",
            location=self.factory, shift_rule=self.ho_shift,
        )
        self.day_rule = ShiftRule.objects.create(
            code="FAC-DAY", name="Factory Day", shift_start=time(8, 0), shift_end=time(18, 0),
            required_hours=10, concession_minutes=15,
        )
        self.night_rule = ShiftRule.objects.create(
            code="FAC-NIGHT", name="Factory Night", shift_start=time(20, 0), shift_end=time(6, 0),
            required_hours=10, concession_minutes=15,
        )
        self.mon = date(2026, 11, 2)

    def link(self):
        self.day_rule.outlets.add(self.factory)
        self.night_rule.outlets.add(self.factory)

    def test_no_shift_linked_no_late(self):
        v = self.put(self.fac, self.mon, "P", time(9, 30), time(18, 0))
        self.assertFalse(v["is_late_mark"])

    def test_day_shift_grace(self):
        self.link()
        v = self.put(self.fac, self.mon, "P", time(8, 15), time(18, 0))
        self.assertFalse(v["is_late_mark"])
        self.assertEqual(v["applied_shift"], "Factory Day 08:00-18:00")
        v = self.put(self.fac, self.mon, "P", time(8, 16), time(18, 0))
        self.assertTrue(v["is_late_mark"])
        self.assertTrue(self.put(self.fac, self.mon, "P", time(8, 0), time(17, 40))["is_early_mark"])

    def test_night_shift_over_midnight(self):
        self.link()
        v = self.put(self.fac, self.mon, "P", time(20, 10), time(6, 0))
        self.assertEqual(v["applied_shift"], "Factory Night 20:00-06:00")
        self.assertFalse(v["is_late_mark"])
        self.assertFalse(v["is_early_mark"])
        self.assertEqual(v["status"], "P")
        v = self.put(self.fac, self.mon, "P", time(21, 0), time(6, 5))
        self.assertTrue(v["is_late_mark"])

    def test_half_day_below_5_hours(self):
        self.link()
        self.assertEqual(self.put(self.fac, self.mon, "P", time(8, 0), time(12, 59))["status"], "HD")
        self.assertEqual(self.put(self.fac, self.mon, "P", time(8, 0), time(13, 0))["status"], "P")

    def test_rs100_fine(self):
        self.link()
        self.work_days(self.fac, 2026, 11, 26, start=time(8, 0), end=time(18, 0))
        self.put(self.fac, date(2026, 11, 3), "P", time(8, 30), time(18, 0))   # late
        self.put(self.fac, date(2026, 11, 4), "P", time(8, 30), time(17, 0))   # late + early
        s = calculate_payroll(self.fac, 2026, 11)
        self.assertEqual((s.late_marks, s.early_marks), (2, 1))
        self.assertEqual(s.late_fine, 300.0)
        self.assertEqual(s.late_penalty_days, 0)
