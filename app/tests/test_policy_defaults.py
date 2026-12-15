"""
Neutral default rules: every organisation sets its own values, so a fresh
installation starts from plain, common values -
8-hour office and branch day, 9-hour plant day, 10 minutes grace,
3 late / early marks = half a day, half day below 4 hours, no late fine,
no permissions, half-day split in the middle of the office day.
"""

from datetime import date, time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.models import Attendance, Employee, HRPolicy, Location, ShiftRule
from app.roles import ensure_roles
from app.services.hr_rules import evaluate_day, office_split_time
from app.services.payroll import calculate_payroll


class DefaultValuesTests(TestCase):
    def test_fresh_policy_has_neutral_defaults(self):
        p = HRPolicy.get_solo()
        self.assertEqual(p.ops_shift_hours, Decimal("8"))
        self.assertEqual(p.plant_shift_hours, Decimal("9"))
        self.assertEqual(p.office_grace_minutes, 10)
        self.assertEqual(p.ops_grace_minutes, 10)
        self.assertEqual(p.late_marks_per_half_day, 3)
        self.assertEqual(p.half_day_below_hours, Decimal("4"))
        self.assertEqual(p.ops_late_fine, Decimal("0"))
        self.assertEqual(p.office_permissions_per_month, 0)
        self.assertIsNone(p.office_half_day_split)
        self.assertEqual(p.factory_missing_punch_hours, Decimal("4.5"))
        self.assertEqual(ShiftRule(code="X", name="X", shift_start=time(9), shift_end=time(17)).required_hours, 8)

    def test_split_is_the_middle_of_the_office_day(self):
        p = HRPolicy.get_solo()
        self.assertEqual(office_split_time(time(9, 0), time(17, 0), p), time(13, 0))
        self.assertEqual(office_split_time(time(10, 0), time(19, 0), p), time(14, 30))
        p.office_half_day_split = time(14, 0)
        self.assertEqual(office_split_time(time(9, 0), time(17, 0), p), time(14, 0))


class DailyHoursTests(TestCase):
    """Overtime base: 8 h a day for branch staff, 9 h a day for plant staff."""

    def setUp(self):
        ensure_roles()
        self.policy = HRPolicy.get_solo()
        self.policy.ops_overtime = True
        self.policy.save()
        shift = ShiftRule.objects.create(code="G", name="General", shift_start=time(9), shift_end=time(17))
        self.branch = Employee.objects.create(
            emp_id="B1", name="Branch", joining_date=date(2024, 1, 1), mobile_number="1",
            ctc_pm=Decimal("24000"), designation="Sales", shift_rule=shift,
            location=Location.objects.create(name="Branch", location_type="OUTLET"),
        )
        self.plant = Employee.objects.create(
            emp_id="P1", name="Plant", joining_date=date(2024, 1, 1), mobile_number="1",
            ctc_pm=Decimal("27000"), designation="Operator", shift_rule=shift,
            location=Location.objects.create(name="Plant", location_type="FACTORY"),
        )

    def fill(self, emp, start, end):
        for d in range(1, 31):
            day = date(2026, 9, d)
            values = evaluate_day(emp, day, "P", start, end, policy=self.policy)
            Attendance.objects.update_or_create(employee=emp, attendance_date=day, defaults=values)

    def test_branch_hours_base_is_8(self):
        self.fill(self.branch, time(9, 0), time(17, 0))       # exactly 8 h every day
        s = calculate_payroll(self.branch, 2026, 9)
        # worked hours + 8 h for every paid off
        self.assertEqual(s.credited_hours, 30 * 8 + s.earned_offs * 8)
        self.assertEqual(s.ot_threshold_hours, 240)   # 30 days x 8 h

    def test_plant_hours_base_is_9(self):
        self.fill(self.plant, time(8, 0), time(17, 0))        # exactly 9 h every day
        s = calculate_payroll(self.plant, 2026, 9)
        # worked hours + 9 h for every paid off
        self.assertEqual(s.credited_hours, 30 * 9 + s.earned_offs * 9)
        self.assertEqual(s.ot_threshold_hours, 270)   # 30 days x 9 h

    def test_no_late_fine_by_default(self):
        self.fill(self.branch, time(9, 45), time(17, 45))
        self.assertEqual(calculate_payroll(self.branch, 2026, 9).late_fine, 0)


class ResetDefaultsTests(TestCase):
    def setUp(self):
        ensure_roles()
        self.user = get_user_model().objects.create_superuser("boss", "b@example.com", "pw-12345-xyz")
        self.client.force_login(self.user)

    def test_restore_defaults_keeps_identity_and_email(self):
        p = HRPolicy.get_solo()
        p.company_name = "Acme Works"
        p.onroll_email_user = "hr@acme.example"
        p.ops_shift_hours = Decimal("10")
        p.ops_late_fine = Decimal("100")
        p.late_marks_per_half_day = 5
        p.save()
        r = self.client.post(reverse("app:hr_rules_reset"), follow=True)
        self.assertContains(r, "restored to the defaults")
        p = HRPolicy.get_solo()
        self.assertEqual(p.ops_shift_hours, Decimal("8"))
        self.assertEqual(p.ops_late_fine, Decimal("0"))
        self.assertEqual(p.late_marks_per_half_day, 3)
        self.assertEqual(p.company_name, "Acme Works")
        self.assertEqual(p.onroll_email_user, "hr@acme.example")

    def test_reset_needs_post_and_permission(self):
        self.assertEqual(self.client.get(reverse("app:hr_rules_reset")).status_code, 405)
        staff = get_user_model().objects.create_user("viewer", password="pw-12345-xyz")
        self.client.force_login(staff)
        self.assertIn(self.client.post(reverse("app:hr_rules_reset")).status_code, (302, 403))
        self.assertEqual(HRPolicy.get_solo().late_marks_per_half_day, 3)
