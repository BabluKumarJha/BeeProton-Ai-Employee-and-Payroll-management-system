"""
Recruitment tracker: candidates, agencies, stage rules, export, roles.

Run with:  python manage.py test app.tests.test_recruitment
"""

import io
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from app.models import Candidate, HRPolicy, Location, RecruitmentAgency
from app.roles import DATA_SCIENTIST, HR_EXECUTIVE, ensure_roles

S, P, X = "SELECTED", "PENDING", "REJECTED"


class RecruitmentBase(TestCase):
    def setUp(self):
        ensure_roles()
        HRPolicy.get_solo()
        self.branch_a = Location.objects.create(name="Branch A")
        self.agency = RecruitmentAgency.objects.create(name="Shree Manpower")
        self.other = RecruitmentAgency.objects.create(name="QuickStaff")
        self.admin = User.objects.create_superuser("boss", "b@x.com", "pw")

    def make(self, **kw):
        data = {"candidate_name": "Ravi Kumar", "position": "Cashier", "agency": self.agency}
        data.update(kw)
        return Candidate.objects.create(**data)

    def user_in(self, group):
        u = User.objects.create_user(group.replace(" ", "").lower(), password="pw")
        u.groups.add(Group.objects.get(name=group))
        self.client.force_login(u)
        return u

    def post_data(self, **kw):
        data = {
            "candidate_name": "Sunita Devi", "mobile_number": "9876543210", "email": "",
            "position": "Packer", "location": self.branch_a.pk, "agency": self.agency.pk,
            "received_on": "2026-11-20", "expected_salary": "15000",
            "availability": "NOTICE", "notice_period_days": "15",
            "resume_status": S, "screening": P, "round1": P, "round2": P,
            "status": "NOT_OFFERED", "offered_salary": "", "date_of_joining": "",
            "final_status": "IN_PROCESS", "remarks": "Good experience",
        }
        data.update(kw)
        return data


class CandidateRuleTests(RecruitmentBase):
    def test_rejection_sets_final_status(self):
        c = self.make(resume_status=S, screening=X)
        self.assertEqual(c.final_status, "REJECTED")
        self.assertEqual(c.rejected_at, "Screening")

    def test_offer_declined_sets_not_joined(self):
        c = self.make(resume_status=S, screening=S, round1=S, round2=S, status="DECLINED")
        self.assertEqual(c.final_status, "NOT_JOINED")

    def test_stage_cannot_skip(self):
        c = Candidate(candidate_name="A", position="B", resume_status=P, screening=S)
        with self.assertRaises(ValidationError) as ctx:
            c.full_clean()
        self.assertIn("screening", ctx.exception.message_dict)

    def test_joined_needs_date_and_no_rejection(self):
        c = Candidate(candidate_name="A", position="B", final_status="JOINED")
        with self.assertRaises(ValidationError) as ctx:
            c.full_clean()
        self.assertIn("date_of_joining", ctx.exception.message_dict)

    def test_immediate_clears_notice_days(self):
        c = self.make(availability="IMMEDIATE", notice_period_days=30)
        self.assertIsNone(c.notice_period_days)

    def test_current_stage(self):
        self.assertEqual(self.make().current_stage, "Resume pending")
        self.assertEqual(self.make(resume_status=S, screening=S).current_stage, "Round 1 pending")
        self.assertEqual(
            self.make(resume_status=S, screening=S, round1=S, round2=S).current_stage,
            "Ready for offer",
        )

    def test_agency_with_candidates_is_protected(self):
        self.make()
        self.client.force_login(self.admin)
        self.client.post(reverse("app:agency_delete", args=[self.agency.pk]))
        self.assertTrue(RecruitmentAgency.objects.filter(pk=self.agency.pk).exists())
        self.client.post(reverse("app:agency_delete", args=[self.other.pk]))
        self.assertFalse(RecruitmentAgency.objects.filter(pk=self.other.pk).exists())


class RecruitmentPageTests(RecruitmentBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def test_list_filters_and_summary(self):
        self.make(candidate_name="Ravi")
        self.make(candidate_name="Meena", agency=self.other, resume_status=S, screening=S,
                  round1=S, round2=S, status="ACCEPTED", final_status="JOINED",
                  date_of_joining=date(2026, 11, 1), offered_salary=Decimal("18000"))
        self.make(candidate_name="Walkin", agency=None)

        r = self.client.get(reverse("app:recruitment_list"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Ravi")
        self.assertContains(r, "Agency-wise performance")
        self.assertEqual(r.context["stats"]["joined"], 1)

        r = self.client.get(reverse("app:recruitment_list"), {"agency": "direct"})
        self.assertEqual([c.candidate_name for c in r.context["candidates"]], ["Walkin"])

        r = self.client.get(reverse("app:recruitment_list"), {"stage": "resume"})
        self.assertEqual({c.candidate_name for c in r.context["candidates"]}, {"Ravi", "Walkin"})

    def test_add_candidate(self):
        r = self.client.post(reverse("app:candidate_add"), self.post_data())
        self.assertEqual(r.status_code, 302)
        c = Candidate.objects.get(candidate_name="Sunita Devi")
        self.assertEqual(c.agency, self.agency)
        self.assertEqual(c.notice_period_days, 15)
        self.assertEqual(c.created_by, self.admin)

    def test_add_rejects_skipped_stage(self):
        r = self.client.post(reverse("app:candidate_add"), self.post_data(resume_status=P, round1=S))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(Candidate.objects.exists())

    def test_edit_and_create_employee_link(self):
        c = self.make(mobile_number="9123456780")
        r = self.client.post(
            reverse("app:candidate_edit", args=[c.pk]),
            self.post_data(candidate_name="Ravi Kumar", screening=S, round1=S, round2=S,
                           status="ACCEPTED", offered_salary="17000",
                           date_of_joining="2026-11-02", final_status="JOINED"),
        )
        self.assertEqual(r.status_code, 302)
        c.refresh_from_db()
        self.assertEqual(c.final_status, "JOINED")

        r = self.client.get(reverse("app:candidate_edit", args=[c.pk]))
        self.assertContains(r, "Create employee")

        r = self.client.get(reverse("app:employee_create"), {"candidate": c.pk})
        self.assertEqual(r.status_code, 200)
        form = r.context["form"]
        self.assertEqual(form.initial["name"], "Ravi Kumar")
        self.assertEqual(form.initial["designation"], "Packer")
        self.assertEqual(form.initial["ctc_pm"], Decimal("17000"))

    def test_export(self):
        self.make(expected_salary=Decimal("14000"))
        r = self.client.get(reverse("app:recruitment_export"))
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(io.BytesIO(r.content)).active
        header = [c.value for c in ws[1]]
        self.assertEqual(header[0], "Sr. No.")
        self.assertIn("By Agency", header)
        self.assertIn("Final Status", header)
        self.assertEqual(ws.cell(row=2, column=2).value, "Ravi Kumar")
        self.assertEqual(ws.cell(row=2, column=6).value, "Shree Manpower")

    def test_agency_pages(self):
        r = self.client.post(reverse("app:agency_add"), {"name": "  New   Agency ", "is_active": "on"})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(RecruitmentAgency.objects.filter(name="New Agency").exists())
        r = self.client.post(reverse("app:agency_add"), {"name": "new agency"})
        self.assertEqual(r.status_code, 200)  # duplicate name
        self.assertEqual(self.client.get(reverse("app:agency_list")).status_code, 200)

    def test_inactive_agency_hidden_on_new_candidate(self):
        self.other.is_active = False
        self.other.save()
        r = self.client.get(reverse("app:candidate_add"))
        self.assertNotIn(self.other, r.context["form"].fields["agency"].queryset)


class RecruitmentRoleTests(RecruitmentBase):
    def test_hr_executive_can_add_but_not_delete(self):
        self.user_in(HR_EXECUTIVE)
        self.assertEqual(self.client.get(reverse("app:recruitment_list")).status_code, 200)
        r = self.client.post(reverse("app:candidate_add"), self.post_data())
        self.assertEqual(r.status_code, 302)
        c = Candidate.objects.get()
        r = self.client.post(reverse("app:candidate_delete", args=[c.pk]))
        self.assertEqual(r.status_code, 403)

    def test_data_scientist_read_only(self):
        self.user_in(DATA_SCIENTIST)
        r = self.client.get(reverse("app:recruitment_list"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Recruitment")
        self.assertEqual(self.client.get(reverse("app:candidate_add")).status_code, 403)


class CandidateToEmployeeTests(RecruitmentBase):
    def test_creating_employee_links_candidate(self):
        from app.models import Employee
        self.client.force_login(self.admin)
        c = self.make(resume_status=S, screening=S, round1=S, round2=S, status="ACCEPTED",
                      final_status="JOINED", date_of_joining=date(2026, 11, 2),
                      offered_salary=Decimal("17000"), mobile_number="9123456780")
        url = reverse("app:employee_create") + f"?candidate={c.pk}"
        form = self.client.get(url).context["form"]
        data = {}
        for name, field in form.fields.items():
            value = form.initial.get(name, field.initial)
            if value is None:
                continue
            if hasattr(value, "pk"):
                value = value.pk
            if isinstance(value, bool):
                if value:
                    data[name] = "on"
                continue
            data[name] = value
        data.update({"emp_id": "NEW1", "employment_type": "ON_ROLL"})
        r = self.client.post(url, data)
        self.assertEqual(r.status_code, 302, getattr(r, "context", {}) and r.context["form"].errors)
        c.refresh_from_db()
        self.assertEqual(c.employee, Employee.objects.get(emp_id="NEW1"))


class CandidateProfileTests(RecruitmentBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def test_profile_page(self):
        c = self.make(mobile_number="9876543210", resume_status=S, screening=X, remarks="Weak communication")
        r = self.client.get(reverse("app:candidate_detail", args=[c.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Weak communication")
        self.assertContains(r, "https://wa.me/919876543210")
        self.assertContains(r, "Rejected at Screening")
        states = [s["state"] for s in r.context["steps"]]
        self.assertEqual(states, ["done", "bad", "upcoming", "upcoming", "upcoming", "bad"])

    def test_list_rows_link_to_profile(self):
        c = self.make()
        r = self.client.get(reverse("app:recruitment_list"))
        self.assertContains(r, reverse("app:candidate_detail", args=[c.pk]))

    def test_activity_shows_changes(self):
        c = self.make()
        self.client.post(reverse("app:candidate_edit", args=[c.pk]), self.post_data(candidate_name="Ravi Kumar"))
        r = self.client.get(reverse("app:candidate_detail", args=[c.pk]))
        self.assertTrue(any(a["changes"] for a in r.context["activity"]))

    def test_delete_from_profile_goes_to_list(self):
        c = self.make()
        back = reverse("app:candidate_detail", args=[c.pk])
        r = self.client.post(reverse("app:candidate_delete", args=[c.pk]), {"back": back})
        self.assertRedirects(r, reverse("app:recruitment_list"))

    def test_data_scientist_can_open_profile_without_edit(self):
        c = self.make()
        self.user_in(DATA_SCIENTIST)
        r = self.client.get(reverse("app:candidate_detail", args=[c.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, reverse("app:candidate_edit", args=[c.pk]))
