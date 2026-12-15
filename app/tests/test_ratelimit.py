"""Request rate limiting (app/ratelimit.py) and its pop-up / 429 answers."""

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from app.models import HRPolicy
from app.roles import ensure_roles


class RateLimitBase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        ensure_roles()
        HRPolicy.get_solo()
        self.user = get_user_model().objects.create_superuser("boss", "b@example.com", "pw-12345-xyz")


@override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMITS={"upload": "2/600"})
class UploadLimitTests(RateLimitBase):
    def test_third_upload_is_sent_back_with_a_popup_message(self):
        self.client.force_login(self.user)
        url = reverse("app:attendance_import")
        referer = "http://testserver" + url
        for _ in range(2):
            r = self.client.post(url, {}, HTTP_REFERER=referer)
            self.assertNotEqual(r.status_code, 429)
        r = self.client.post(url, {}, HTTP_REFERER=referer)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], referer)
        self.assertIn("Retry-After", r)
        texts = [str(m) for m in get_messages(r.wsgi_request)]
        self.assertTrue(any("Too many file uploads" in t for t in texts), texts)

    def test_without_referer_a_429_page_is_shown(self):
        self.client.force_login(self.user)
        url = reverse("app:attendance_import")
        for _ in range(2):
            self.client.post(url, {})
        r = self.client.post(url, {})
        self.assertEqual(r.status_code, 429)
        self.assertContains(r, "Too many requests", status_code=429)
        self.assertContains(r, "data-countdown", status_code=429)

    def test_reading_the_page_is_not_limited_by_the_upload_rule(self):
        self.client.force_login(self.user)
        url = reverse("app:attendance_import")
        for _ in range(5):
            self.assertEqual(self.client.get(url).status_code, 200)

    def test_limit_is_per_user(self):
        other = get_user_model().objects.create_superuser("boss2", "c@example.com", "pw-12345-xyz")
        url = reverse("app:attendance_import")
        self.client.force_login(self.user)
        for _ in range(3):
            self.client.post(url, {})
        self.client.force_login(other)
        self.assertNotEqual(self.client.post(url, {}).status_code, 429)


@override_settings(RATE_LIMIT_ENABLED=True, RATE_LIMITS={"api": "1/60", "device": "1/60", "login": "2/300"})
class MachineAndLoginLimitTests(RateLimitBase):
    def test_api_gets_json_429(self):
        url = reverse("app:api_punches")
        self.client.get(url)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r.json()["retry_after"] > 0, True)
        self.assertIn("Too many API requests", r.json()["error"])

    def test_device_gets_plain_text_429(self):
        url = reverse("app:adms_getrequest") + "?SN=TEST1"
        self.client.get(url)
        r = self.client.get(url)
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r["Content-Type"].split(";")[0], "text/plain")

    def test_login_posts_limited_per_ip(self):
        url = reverse("app:login")
        for _ in range(2):
            self.client.post(url, {"username": "x", "password": "y"})
        r = self.client.post(url, {"username": "x", "password": "y"}, HTTP_REFERER="http://testserver" + url)
        self.assertEqual(r.status_code, 302)
        r = self.client.get(url)
        self.assertContains(r, "Too many sign-in attempts")


@override_settings(RATE_LIMIT_ENABLED=False, RATE_LIMITS={"upload": "1/600"})
class SwitchedOffTests(RateLimitBase):
    def test_no_limit_when_disabled(self):
        self.client.force_login(self.user)
        url = reverse("app:attendance_import")
        for _ in range(4):
            self.assertNotEqual(self.client.post(url, {}).status_code, 429)
