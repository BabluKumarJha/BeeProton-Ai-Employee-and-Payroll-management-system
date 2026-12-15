"""
Filter Employees page: filters, location type, sorting, chips, export.

Run with:  python manage.py test app.tests.test_employee_filters
"""

import io
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from app.models import Employee, HRPolicy, Location
from app.roles import DATA_SCIENTIST, ensure_roles
from app.templatetags.hrm_format import initials, tenure


class EmployeeFilterTests(TestCase):
    def setUp(self):
        ensure_roles()
        HRPolicy.get_solo()
        self.ho = Location.objects.create(name="Head Office", location_type="HO")
        self.outlet = Location.objects.create(name="Branch A", location_type="OUTLET")
        self.factory = Location.objects.create(name="Factory", location_type="FACTORY")
        mk = lambda emp_id, name, loc, **kw: Employee.objects.create(  # noqa: E731
            emp_id=emp_id, name=name, joining_date=kw.pop("joined", date(2024, 1, 1)),
            mobile_number=kw.pop("mobile", "9000000000"), ctc_pm=Decimal("20000"),
            designation=kw.pop("designation", "Cashier"), location=loc, **kw,
        )
        mk("1", "Asha Rao", self.ho, designation="Accountant", joined=date(2020, 5, 1))
        mk("2", "Bhavin Shah", self.outlet, mobile="9876500000")
        mk("3", "Chetan Patil", self.factory, designation="Packer", employment_type="OFF_ROLL", joined=date(2026, 1, 10))
        mk("4", "Deepa Nair", self.outlet, is_active=False)
        self.admin = User.objects.create_superuser("boss", "b@x.com", "pw")
        self.client.force_login(self.admin)
        self.url = reverse("app:employee_filters")

    def names(self, **params):
        r = self.client.get(self.url, params)
        self.assertEqual(r.status_code, 200)
        return [e.name for e in r.context["employees"]]

    def test_all_and_summary(self):
        r = self.client.get(self.url)
        self.assertEqual(r.context["summary"], {"total": 4, "active": 3, "inactive": 1, "on_roll": 3, "off_roll": 1})
        self.assertEqual(r.context["chips"], [])

    def test_location_type(self):
        self.assertEqual(self.names(loc_type="OUTLET"), ["Bhavin Shah", "Deepa Nair"])
        self.assertEqual(self.names(loc_type="FACTORY"), ["Chetan Patil"])

    def test_search_by_mobile_and_combined_filters(self):
        # Mobile numbers are encrypted: the full number (any format) is searched via the blind index.
        self.assertEqual(self.names(q="+91 98765 00000"), ["Bhavin Shah"])
        self.assertEqual(self.names(q="98765"), [])
        self.assertEqual(self.names(loc_type="OUTLET", status="active"), ["Bhavin Shah"])
        self.assertEqual(self.names(roll="OFF_ROLL"), ["Chetan Patil"])
        self.assertEqual(self.names(designation="Accountant"), ["Asha Rao"])

    def test_sorting(self):
        self.assertEqual(self.names(sort="-joining_date")[0], "Chetan Patil")
        self.assertEqual(self.names(sort="joining_date")[0], "Asha Rao")
        self.assertEqual(self.names(sort="-name")[0], "Deepa Nair")
        self.assertEqual(self.names(sort="bogus")[0], "Asha Rao")  # falls back to name

    def test_chips_remove_one_filter(self):
        r = self.client.get(self.url, {"loc_type": "OUTLET", "status": "active"})
        labels = [c["label"] for c in r.context["chips"]]
        self.assertEqual(labels, ["Branches", "Active"])
        outlet_chip = r.context["chips"][0]["url"]
        self.assertNotIn("loc_type", outlet_chip)
        self.assertIn("status=active", outlet_chip)

    def test_export_matches_filters(self):
        r = self.client.get(reverse("app:employee_filters_export"), {"loc_type": "OUTLET"})
        ws = load_workbook(io.BytesIO(r.content)).active
        self.assertEqual(ws.cell(row=1, column=3).value, "Name")
        self.assertEqual([ws.cell(row=i, column=3).value for i in (2, 3)], ["Bhavin Shah", "Deepa Nair"])
        self.assertIsNone(ws.cell(row=4, column=3).value)

    def test_read_only_role_can_use_page(self):
        u = User.objects.create_user("ds", password="pw")
        u.groups.add(Group.objects.get(name=DATA_SCIENTIST))
        self.client.force_login(u)
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.client.get(reverse("app:employee_filters_export")).status_code, 200)

    def test_helpers(self):
        self.assertEqual(initials("Bablu Kumar Jha"), "BJ")
        self.assertEqual(initials("Ujala"), "U")
        self.assertEqual(tenure(date(2024, 1, 15), date(2026, 4, 20)), "2y 3m")
        self.assertEqual(tenure(date(2026, 11, 1), date(2026, 11, 20)), "New")
