"""
Tests for the security fixes of 2026-11-23:
login lockout, biometric device spoofing, XML DOCTYPE refusal,
credentials file location, escaped employee search and settings.
"""

import tempfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse

from app.models import BiometricDevice, BiometricSettings
from app.roles import HR_MANAGER


class LoginLockoutTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("hrlock", password="Right@12345")
        group, _ = Group.objects.get_or_create(name=HR_MANAGER)
        self.user.groups.add(group)

    def tearDown(self):
        cache.clear()

    def _try(self, password):
        return self.client.post(reverse("app:login"), {"username": "hrlock", "password": password})

    def test_locks_after_five_wrong_passwords(self):
        for _ in range(settings.LOGIN_FAILURE_LIMIT):
            self._try("wrong")
        # Even the right password is refused while locked.
        r = self._try("Right@12345")
        self.assertContains(r, "Too many wrong passwords")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_lockout_also_covers_django_admin(self):
        for _ in range(settings.LOGIN_FAILURE_LIMIT):
            self._try("wrong")
        self.user.is_staff = True
        self.user.save()
        self.client.post("/admin/login/", {"username": "hrlock", "password": "Right@12345"})
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_success_resets_counter(self):
        for _ in range(settings.LOGIN_FAILURE_LIMIT - 1):
            self._try("wrong")
        r = self._try("Right@12345")
        self.assertEqual(r.status_code, 302)
        self.client.logout()
        for _ in range(settings.LOGIN_FAILURE_LIMIT - 1):
            self._try("wrong")
        r = self._try("Right@12345")
        self.assertEqual(r.status_code, 302)

    def test_lock_expires(self):
        for _ in range(settings.LOGIN_FAILURE_LIMIT):
            self._try("wrong")
        import time as real_time

        later = real_time.time() + settings.LOGIN_LOCKOUT_SECONDS + 5
        with mock.patch("app.login_guard.time.time", return_value=later):
            r = self._try("Right@12345")
        self.assertEqual(r.status_code, 302)


class AdmsSpoofTests(TestCase):
    def setUp(self):
        s = BiometricSettings.get_solo()
        s.adms_enabled = True
        s.save()

    def test_approved_device_locked_to_first_ip(self):
        BiometricDevice.objects.create(serial_number="REAL1", is_approved=True, ip_address="10.0.0.5")

        r = self.client.post(
            "/iclock/cdata?SN=REAL1&table=ATTLOG", data="100\t2026-11-20 10:00:00\t0\n",
            content_type="text/plain", REMOTE_ADDR="10.0.0.99",
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(BiometricDevice.objects.get(serial_number="REAL1").ip_address, "10.0.0.5")

        r = self.client.post(
            "/iclock/cdata?SN=REAL1&table=ATTLOG", data="",
            content_type="text/plain", REMOTE_ADDR="10.0.0.5",
        )
        self.assertEqual(r.status_code, 200)

    def test_approved_device_without_ip_learns_it(self):
        BiometricDevice.objects.create(serial_number="REAL2", is_approved=True)
        self.client.get("/iclock/cdata?SN=REAL2&options=all", REMOTE_ADDR="10.0.0.7")
        self.assertEqual(BiometricDevice.objects.get(serial_number="REAL2").ip_address, "10.0.0.7")
        r = self.client.get("/iclock/cdata?SN=REAL2&options=all", REMOTE_ADDR="10.0.0.8")
        self.assertEqual(r.status_code, 403)

    def test_approving_clears_ip(self):
        admin = User.objects.create_superuser("bioadmin", password="x")
        dev = BiometricDevice.objects.create(serial_number="REAL3", is_approved=False, ip_address="10.0.0.9")
        self.client.force_login(admin)
        self.client.post(reverse("app:biometric_device_toggle", args=[dev.pk]))
        dev.refresh_from_db()
        self.assertTrue(dev.is_approved)
        self.assertIsNone(dev.ip_address)


class XmlDoctypeTests(TestCase):
    def test_doctype_refused(self):
        from app.services.biometric import providers

        source = Path(providers.__file__).read_text(encoding="utf-8")
        self.assertIn('b"<!doctype" in head', source)


class CredentialsCommandTests(TestCase):
    def test_refuses_output_inside_project(self):
        with self.assertRaises(CommandError):
            call_command("generate_employee_accounts", output=str(Path(settings.BASE_DIR) / "creds.csv"))

    def test_output_outside_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "creds.csv"
            call_command("generate_employee_accounts", output=str(out))
            self.assertTrue(out.exists())


class TemplateEscapingTests(TestCase):
    def test_search_dropdowns_escape_names(self):
        # The page scripts live in static/app/js/pages/ (no inline JS in templates).
        base = Path(settings.BASE_DIR) / "static" / "app" / "js" / "pages"
        for name, needle in [
            ("employee_list.js", "esc(r.name)"),
            ("employee_profile.js", "esc(emp.name)"),
            ("attendance_import.js", "esc(file.name)"),
        ]:
            text = (base / name).read_text(encoding="utf-8")
            self.assertIn("function esc(v)", text, name)
            self.assertIn(needle, text, name)


class SettingsTests(TestCase):
    def test_secure_defaults(self):
        self.assertNotIn("django-insecure", settings.SECRET_KEY)
        self.assertGreaterEqual(len(settings.SECRET_KEY), 50)
        self.assertEqual(Path(settings.MEDIA_ROOT).name, "private_uploads")

    @override_settings(DEBUG=False)
    def test_media_folder_not_served(self):
        r = self.client.get("/media/attendance_imports/")
        self.assertEqual(r.status_code, 404)
        r = self.client.get("/static/../db.sqlite3")
        self.assertNotEqual(r.status_code, 200)

    def test_static_css_served_without_debug(self):
        r = self.client.get("/static/app/css/base.css")
        self.assertEqual(r.status_code, 200)
