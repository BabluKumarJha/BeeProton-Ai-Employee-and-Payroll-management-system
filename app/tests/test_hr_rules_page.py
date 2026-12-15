"""HR Rules page: tab layout, saving and errors."""

from collections import Counter

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from app.forms import HRPolicyForm
from app.hr_rules_layout import HR_RULE_TABS, all_layout_fields
from app.models import HRPolicy
from app.roles import DATA_SCIENTIST


def _post_data(policy, **changes):
    form = HRPolicyForm(instance=policy)
    data = {}
    for name in form.fields:
        value = form.initial.get(name)
        if isinstance(value, bool):
            if value:
                data[name] = "on"
            continue
        data[name] = "" if value is None else str(value)
    data.update({"loc-TOTAL_FORMS": "0", "loc-INITIAL_FORMS": "0",
                 "loc-MIN_NUM_FORMS": "0", "loc-MAX_NUM_FORMS": "1000"})
    data.update(changes)
    return data


class HrRulesLayoutTests(TestCase):
    def test_every_policy_field_is_on_exactly_one_tab(self):
        counts = Counter(all_layout_fields())
        self.assertEqual([n for n, c in counts.items() if c > 1], [])
        self.assertEqual(set(counts), set(HRPolicyForm().fields))

    def test_tab_keys_unique(self):
        keys = [t["key"] for t in HR_RULE_TABS]
        self.assertEqual(len(keys), len(set(keys)))


class HrRulesPageTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser("rulesadmin", "a@x.com", "pw")
        self.client.force_login(self.admin)
        self.policy = HRPolicy.get_solo()

    def test_page_shows_tabs_and_opens_requested_tab(self):
        r = self.client.get(reverse("app:hr_rules") + "?tab=email")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["active_tab"], "email")
        for tab in HR_RULE_TABS:
            self.assertContains(r, f'data-tab="{tab["key"]}"')
        self.assertContains(r, 'id="pane-email" data-pane="email" >', html=False)

    def test_unknown_tab_falls_back_to_first(self):
        r = self.client.get(reverse("app:hr_rules") + "?tab=<script>")
        self.assertEqual(r.context["active_tab"], HR_RULE_TABS[0]["key"])

    def test_save_returns_to_same_tab(self):
        r = self.client.post(reverse("app:hr_rules"), _post_data(self.policy, ops_late_fine="175", tab="outlet-factory"))
        self.assertRedirects(r, reverse("app:hr_rules") + "?tab=outlet-factory", fetch_redirect_response=False)
        self.assertEqual(str(HRPolicy.get_solo().ops_late_fine), "175.00")

    def test_error_opens_tab_with_the_error(self):
        r = self.client.post(reverse("app:hr_rules"), _post_data(self.policy, esic_wage_limit="abc", tab="head-office"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["active_tab"], "salary")
        self.assertContains(r, "Not saved")

    def test_view_only_user_has_no_save_or_apply(self):
        user = User.objects.create_user("analyst", password="pw")
        user.groups.add(Group.objects.get_or_create(name=DATA_SCIENTIST)[0])
        self.client.force_login(user)
        r = self.client.get(reverse("app:hr_rules"))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Save Policy Settings")
        self.assertNotContains(r, 'data-tab="apply"')
        self.assertContains(r, "View only")

    def test_apply_returns_to_apply_tab(self):
        r = self.client.post(reverse("app:hr_rules_apply"), {})
        self.assertRedirects(r, reverse("app:hr_rules") + "?tab=apply", fetch_redirect_response=False)


class BonusAnniversaryTests(TestCase):
    """Bonus with no fixed month: paid when the employee completes each year."""

    def setUp(self):
        from datetime import date
        from decimal import Decimal

        from app.models import Employee

        self.policy = HRPolicy.get_solo()
        self.policy.bonus_payout = HRPolicy.BonusPayout.ANNIVERSARY
        self.policy.bonus_eligibility_months = 12
        self.policy.save()
        self.emp = Employee.objects.create(
            emp_id="B1", name="Bonus One", joining_date=date(2025, 8, 22),
            mobile_number="9000000099", ctc_pm=Decimal("15000"), designation="Sales",
        )

    def test_paid_in_month_one_year_completes_then_every_year(self):
        from app.services.payroll import _bonus_for_month

        self.assertEqual(_bonus_for_month(self.emp, 2026, 7, self.policy)[0], 0)
        self.assertEqual(_bonus_for_month(self.emp, 2026, 8, self.policy)[0], 15000)
        self.assertEqual(_bonus_for_month(self.emp, 2026, 10, self.policy)[0], 0)
        self.assertEqual(_bonus_for_month(self.emp, 2027, 8, self.policy)[0], 15000)
        # Before one full year: nothing, even in the joining month.
        self.assertEqual(_bonus_for_month(self.emp, 2025, 8, self.policy)[0], 0)

    def test_fixed_month_box_hidden_for_anniversary(self):
        admin = User.objects.create_superuser("bonusadmin", "b@x.com", "pw")
        self.client.force_login(admin)
        r = self.client.get(reverse("app:hr_rules") + "?tab=bonus-leave")
        self.assertContains(r, 'data-show-if="bonus_payout" data-show-value="FIXED_MONTH" hidden')
        self.assertContains(r, "complete every year of service")

        self.policy.bonus_payout = HRPolicy.BonusPayout.FIXED_MONTH
        self.policy.save()
        r = self.client.get(reverse("app:hr_rules") + "?tab=bonus-leave")
        self.assertContains(r, 'data-show-if="bonus_payout" data-show-value="FIXED_MONTH">')
