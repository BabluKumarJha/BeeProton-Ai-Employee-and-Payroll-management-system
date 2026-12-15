"""
Security hardening: headers, CSP, idle timeout, trusted IPs, uploads,
secrets kept out of the database, branding without built-in organisation data.

Run with:  python manage.py test app.tests.test_hardening
"""

import time
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from app.models import HRPolicy
from app.roles import ensure_roles
from app.security import SessionIdleTimeoutMiddleware, check_upload_content, client_ip


class HeaderTests(TestCase):
    def test_login_page_security_headers(self):
        r = self.client.get(reverse("app:login"))
        self.assertEqual(r.status_code, 200)
        csp = r.headers["Content-Security-Policy"]
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertIn("form-action 'self'", csp)
        # Everything is served from this site: no CDN, no inline code allowed.
        self.assertNotIn("unsafe-inline", csp)
        self.assertNotIn("cdn.", csp)
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("camera=()", r.headers["Permissions-Policy"])
        self.assertIn("no-store", r.headers["Cache-Control"])
        self.assertEqual(r.headers["Referrer-Policy"], "same-origin")


class BrandingTests(TestCase):
    def test_no_built_in_organisation_name(self):
        self.assertEqual(HRPolicy.get_solo().company_name, "")
        r = self.client.get(reverse("app:login"))
        self.assertNotContains(r, "bp-auth-org")

    def test_product_branding_and_credit_on_login_pages(self):
        from app import branding

        for name in ("app:login", "app:employee_login"):
            r = self.client.get(reverse(name))
            self.assertContains(r, "BeeProton PeopleDesk")
            self.assertContains(r, "People, Attendance &amp; Payroll")
            self.assertContains(r, "Designed and developed by Bablu Kumar Jha")
            self.assertContains(r, branding.DEVELOPER_GITHUB)
            self.assertContains(r, branding.DEVELOPER_WEBSITE)

    @override_settings(ORG_NAME="Acme Test Org")
    def test_env_name_then_hr_rules_name(self):
        from django.core.cache import cache

        cache.clear()
        self.assertContains(self.client.get(reverse("app:login")), "Acme Test Org")
        policy = HRPolicy.get_solo()
        policy.company_name = "Renamed Org Ltd"
        policy.save()
        self.assertContains(self.client.get(reverse("app:login")), "Renamed Org Ltd")


class IdleTimeoutTests(TestCase):
    def setUp(self):
        ensure_roles()
        self.admin = User.objects.create_superuser("boss", "b@x.com", "pw")

    @override_settings(SESSION_IDLE_TIMEOUT_MINUTES=30)
    def test_logged_out_after_idle(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("app:home")).status_code, 200)
        session = self.client.session
        session[SessionIdleTimeoutMiddleware.SESSION_KEY] = int(time.time()) - 31 * 60
        session.save()
        r = self.client.get(reverse("app:home"))
        self.assertEqual(r.status_code, 302)
        self.assertIn(reverse("app:login"), r["Location"])
        self.assertNotIn("_auth_user_id", self.client.session)


class ClientIpTests(TestCase):
    def test_forwarded_for_ignored_without_proxy(self):
        req = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="1.2.3.4", REMOTE_ADDR="10.0.0.5")
        self.assertEqual(client_ip(req), "10.0.0.5")

    @override_settings(TRUST_X_FORWARDED_FOR=True)
    def test_forwarded_for_rightmost_behind_proxy(self):
        req = RequestFactory().get("/", HTTP_X_FORWARDED_FOR="6.6.6.6, 203.0.113.9", REMOTE_ADDR="10.0.0.1")
        self.assertEqual(client_ip(req), "203.0.113.9")


class UploadCheckTests(TestCase):
    def test_fake_xlsx_rejected(self):
        self.assertTrue(check_upload_content(SimpleUploadedFile("a.xlsx", b"<html>not excel</html>")))

    def test_binary_csv_rejected(self):
        self.assertTrue(check_upload_content(SimpleUploadedFile("a.csv", b"a,b\x00\x01")))

    @override_settings(MAX_UPLOAD_MB=1)
    def test_size_limit(self):
        self.assertIn("1 MB", check_upload_content(SimpleUploadedFile("a.csv", b"a" * (1024 * 1024 + 1))))

    def test_good_files_pass(self):
        self.assertEqual(check_upload_content(SimpleUploadedFile("a.csv", b"emp_id,name\n1,A\n")), "")
        self.assertEqual(check_upload_content(SimpleUploadedFile("a.xlsx", b"PK\x03\x04rest")), "")


class SecretsNotInDatabaseTests(TestCase):
    def test_policy_has_no_password_columns(self):
        names = {f.name for f in HRPolicy._meta.get_fields()}
        self.assertFalse({"onroll_email_password", "offroll_email_password"} & names)

    @override_settings(ONROLL_EMAIL_PASSWORD="from-env")
    def test_mail_account_reads_password_from_settings(self):
        from app.services.salary_mail import _account

        policy = HRPolicy.get_solo()
        policy.onroll_email_user = "hr@org.example"
        self.assertEqual(_account(policy, off_roll=False)["password"], "from-env")


class AdminUrlTests(TestCase):
    def test_employee_portal_cannot_open_admin(self):
        from app.middleware import EmployeePortalMiddleware
        from django.conf import settings

        self.assertEqual(EmployeePortalMiddleware.admin_prefix(), "/" + settings.ADMIN_URL)


class BrandingOnEveryPageTests(TestCase):
    def setUp(self):
        ensure_roles()
        self.admin = User.objects.create_superuser("boss", "b@x.com", "pw")
        self.client.force_login(self.admin)

    def test_footer_credit_on_app_and_admin_pages(self):
        from app import branding

        for url in (reverse("app:home"), reverse("app:employee_list"), reverse("admin:index")):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 200, url)
            self.assertContains(r, branding.PRODUCT_FULL_NAME.replace("&", "&amp;"))
            self.assertContains(r, branding.CREDIT_LINE)
            self.assertContains(r, branding.DEVELOPER_GITHUB)
            self.assertContains(r, branding.DEVELOPER_WEBSITE)

    def test_salary_slip_pdf_carries_product_credit(self):
        from app import branding
        from app.models import Employee
        from app.salary_slip_pdf import render_salary_slip_pdf
        from app.services.payroll import calculate_payroll

        emp = Employee.objects.create(
            emp_id="S1", name="Slip Person", joining_date=date(2024, 1, 1), mobile_number="9000000001",
            ctc_pm=Decimal("20000"), designation="Clerk",
        )
        pdf = render_salary_slip_pdf(emp, calculate_payroll(emp, 2026, 8)).getvalue()
        self.assertIn(branding.PRODUCT_NAME.encode(), pdf)


class TemplateStructureTests(TestCase):
    """HTML, CSS and JS stay in separate files: no inline code in templates."""

    def test_templates_have_no_inline_css_or_js(self):
        import re
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent / "templates"
        problems = []
        for path in root.rglob("*.html"):
            text = path.read_text(encoding="utf-8")
            if re.search(r"<style\b", text):
                problems.append(f"{path.name}: <style>")
            if re.search(r"\sstyle=\"", text):
                problems.append(f"{path.name}: style=")
            if re.search(r"\son(click|submit|change|input|load|key\w+|focus|blur)=", text):
                problems.append(f"{path.name}: inline event handler")
            for m in re.finditer(r"<script\b([^>]*)>", text):
                if "src=" not in m.group(1) and "application/json" not in m.group(1):
                    problems.append(f"{path.name}: inline <script>")
        self.assertEqual(problems, [])
