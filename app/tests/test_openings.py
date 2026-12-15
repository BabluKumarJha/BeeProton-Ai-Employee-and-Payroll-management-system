"""
Open positions: auto close when filled, closed-by agency / date, manual close, filters, roles.

Run with:  python manage.py test app.tests.test_openings
"""

import io
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from app.models import Candidate, HRPolicy, JobOpening, Location, RecruitmentAgency
from app.roles import DATA_SCIENTIST, HR_EXECUTIVE, ensure_roles

S = "SELECTED"


class OpeningBase(TestCase):
    def setUp(self):
        ensure_roles()
        HRPolicy.get_solo()
        self.branch_c = Location.objects.create(name="Branch C")
        self.shree = RecruitmentAgency.objects.create(name="Shree Manpower")
        self.quick = RecruitmentAgency.objects.create(name="QuickStaff")
        self.admin = User.objects.create_superuser("boss", "b@x.com", "pw")
        self.today = timezone.localdate()
        self.opening = JobOpening.objects.create(
            title="Cashier", location=self.branch_c, vacancies=1, opened_on=self.today - timedelta(days=20),
        )

    def hire(self, opening=None, agency=None, doj=None, name="Ravi"):
        return Candidate.objects.create(
            candidate_name=name, position="", opening=opening or self.opening, agency=agency,
            resume_status=S, screening=S, round1=S, round2=S, status="ACCEPTED",
            final_status="JOINED", date_of_joining=doj or self.today - timedelta(days=2),
        )


class AutoCloseTests(OpeningBase):
    def test_last_hire_closes_opening_with_agency_and_date(self):
        doj = self.today - timedelta(days=3)
        c = self.hire(agency=self.shree, doj=doj)
        self.opening.refresh_from_db()
        self.assertEqual(self.opening.status, "CLOSED")
        self.assertEqual(self.opening.closed_on, doj)
        self.assertEqual(self.opening.closed_by_agency, self.shree)
        self.assertEqual(self.opening.closed_by_candidate, c)
        self.assertTrue(self.opening.auto_closed)
        self.assertEqual(self.opening.closed_by_name, "Shree Manpower")
        self.assertEqual(c.position, "Cashier")  # filled from the opening

    def test_two_vacancies_close_after_second_hire(self):
        self.opening.vacancies = 2
        self.opening.save()
        self.hire(agency=self.shree, name="A", doj=self.today - timedelta(days=5))
        self.opening.refresh_from_db()
        self.assertEqual(self.opening.status, "OPEN")
        self.hire(agency=None, name="B", doj=self.today - timedelta(days=1))
        self.opening.refresh_from_db()
        self.assertEqual(self.opening.status, "CLOSED")
        self.assertIsNone(self.opening.closed_by_agency)
        self.assertEqual(self.opening.closed_by_name, "Direct / walk-in")

    def test_undoing_hire_reopens_auto_closed(self):
        c = self.hire(agency=self.shree)
        c.final_status = "NOT_JOINED"
        c.save()
        self.opening.refresh_from_db()
        self.assertEqual(self.opening.status, "OPEN")
        self.assertIsNone(self.opening.closed_on)
        self.assertIsNone(self.opening.closed_by_agency)

    def test_on_hold_opening_not_auto_closed(self):
        self.opening.status = "ON_HOLD"
        self.opening.save()
        self.hire(agency=self.shree)
        self.opening.refresh_from_db()
        self.assertEqual(self.opening.status, "ON_HOLD")

    def test_moving_candidate_to_other_opening_reopens_old(self):
        c = self.hire(agency=self.shree)
        other = JobOpening.objects.create(title="Packer", vacancies=3)
        c.opening = other
        c.save()
        self.opening.refresh_from_db()
        self.assertEqual(self.opening.status, "OPEN")


class OpeningPageTests(OpeningBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def test_list_tabs_and_closed_by_filter(self):
        self.hire(agency=self.shree)
        JobOpening.objects.create(title="Packer", vacancies=2)
        r = self.client.get(reverse("app:opening_list"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual([o.title for o in r.context["openings"]], ["Packer"])  # default = open now
        r = self.client.get(reverse("app:opening_list"), {"status": "CLOSED", "closed_by": self.shree.pk})
        self.assertEqual([o.title for o in r.context["openings"]], ["Cashier"])
        self.assertContains(r, "Shree Manpower")
        self.assertEqual(r.context["closed_summary"][0]["closed"], 1)

    def test_add_and_detail(self):
        r = self.client.post(reverse("app:opening_add"), {
            "title": "Driver", "location": self.branch_c.pk, "vacancies": "2", "employment_type": "OFF_ROLL",
            "priority": "HIGH", "salary_min": "15000", "salary_max": "18000", "experience": "2 years",
            "opened_on": self.today.isoformat(), "target_date": "", "assigned_agencies": [self.shree.pk, self.quick.pk],
            "description": "Heavy licence", "status": "OPEN",
        })
        o = JobOpening.objects.get(title="Driver")
        self.assertRedirects(r, reverse("app:opening_detail", args=[o.pk]))
        self.assertEqual(o.assigned_agencies.count(), 2)
        r = self.client.get(reverse("app:opening_detail", args=[o.pk]))
        self.assertContains(r, "0 <small>of 2 filled</small>", html=False)

    def test_budget_validation(self):
        r = self.client.post(reverse("app:opening_add"), {
            "title": "X", "vacancies": "1", "priority": "MEDIUM", "salary_min": "20000", "salary_max": "10000",
            "opened_on": self.today.isoformat(), "status": "OPEN",
        })
        self.assertEqual(r.status_code, 200)
        self.assertFalse(JobOpening.objects.filter(title="X").exists())

    def test_manual_close_filled_and_reopen(self):
        c = Candidate.objects.create(candidate_name="Meena", position="Cashier", opening=self.opening, agency=self.quick)
        r = self.client.post(reverse("app:opening_close", args=[self.opening.pk]), {
            "outcome": "CLOSED", "closed_on": self.today.isoformat(),
            "closed_by_agency": "", "closed_by_candidate": c.pk, "close_remarks": "Filled",
        })
        self.assertRedirects(r, reverse("app:opening_detail", args=[self.opening.pk]))
        self.opening.refresh_from_db()
        self.assertEqual(self.opening.status, "CLOSED")
        self.assertEqual(self.opening.closed_by_agency, self.quick)  # taken from the hired candidate
        self.assertFalse(self.opening.auto_closed)

        self.client.post(reverse("app:opening_reopen", args=[self.opening.pk]))
        self.opening.refresh_from_db()
        self.assertEqual(self.opening.status, "OPEN")
        self.assertIsNone(self.opening.closed_by_agency)

    def test_cancel(self):
        self.client.post(reverse("app:opening_close", args=[self.opening.pk]), {
            "outcome": "CANCELLED", "closed_on": self.today.isoformat(), "closed_by_agency": self.shree.pk,
        })
        self.opening.refresh_from_db()
        self.assertEqual(self.opening.status, "CANCELLED")
        self.assertIsNone(self.opening.closed_by_agency)  # cancelled -> no agency

    def test_close_date_rules(self):
        r = self.client.post(reverse("app:opening_close", args=[self.opening.pk]), {
            "outcome": "CLOSED", "closed_on": (self.opening.opened_on - timedelta(days=1)).isoformat(),
        })
        self.assertEqual(r.status_code, 200)
        self.opening.refresh_from_db()
        self.assertEqual(self.opening.status, "OPEN")

    def test_export(self):
        self.hire(agency=self.shree)
        r = self.client.get(reverse("app:opening_export"), {"status": "all"})
        ws = load_workbook(io.BytesIO(r.content)).active
        header = [c.value for c in ws[1]]
        self.assertIn("Closed By (Agency)", header)
        row = [c.value for c in ws[2]]
        self.assertEqual(row[header.index("Closed By (Agency)")], "Shree Manpower")

    def test_candidate_add_from_opening(self):
        r = self.client.get(reverse("app:candidate_add"), {"opening": self.opening.pk})
        self.assertEqual(r.context["form"].initial["position"], "Cashier")
        r = self.client.post(reverse("app:candidate_add"), {
            "candidate_name": "New", "opening": self.opening.pk, "position": "", "location": "",
            "agency": self.shree.pk, "received_on": self.today.isoformat(), "availability": "IMMEDIATE",
            "resume_status": "PENDING", "screening": "PENDING", "round1": "PENDING", "round2": "PENDING",
            "status": "NOT_OFFERED", "final_status": "IN_PROCESS",
        })
        self.assertEqual(r.status_code, 302)
        c = Candidate.objects.get(candidate_name="New")
        self.assertEqual((c.position, c.location), ("Cashier", self.branch_c))

    def test_candidate_list_filtered_by_opening(self):
        Candidate.objects.create(candidate_name="In", position="Cashier", opening=self.opening)
        Candidate.objects.create(candidate_name="Out", position="Cashier")
        r = self.client.get(reverse("app:recruitment_list"), {"opening": self.opening.pk})
        self.assertEqual([c.candidate_name for c in r.context["candidates"]], ["In"])

    def test_agency_page_counts_positions_closed(self):
        self.hire(agency=self.shree)
        r = self.client.get(reverse("app:agency_list"))
        counts = {a.name: a.positions_closed for a in r.context["agencies"]}
        self.assertEqual(counts["Shree Manpower"], 1)


class OpeningRoleTests(OpeningBase):
    def login(self, group):
        u = User.objects.create_user(group.replace(" ", ""), password="pw")
        u.groups.add(Group.objects.get(name=group))
        self.client.force_login(u)

    def test_hr_executive_can_add_and_close(self):
        self.login(HR_EXECUTIVE)
        self.assertEqual(self.client.get(reverse("app:opening_add")).status_code, 200)
        self.assertEqual(self.client.get(reverse("app:opening_close", args=[self.opening.pk])).status_code, 200)
        r = self.client.post(reverse("app:opening_delete", args=[self.opening.pk]))
        self.assertEqual(r.status_code, 403)

    def test_data_scientist_read_only(self):
        self.login(DATA_SCIENTIST)
        self.assertEqual(self.client.get(reverse("app:opening_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("app:opening_detail", args=[self.opening.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("app:opening_add")).status_code, 403)
