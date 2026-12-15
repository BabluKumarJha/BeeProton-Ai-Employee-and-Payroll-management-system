"""
Extra security middleware (no extra package needed).

* SecurityHeadersMiddleware   - Permissions-Policy, no caching of private
                                pages, Cross-Origin-Resource-Policy.
* SessionIdleTimeoutMiddleware - logs a user out after
                                SESSION_IDLE_TIMEOUT_MINUTES without a click.
"""

import logging
import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect

security_log = logging.getLogger("hrm.security")


def client_ip(request):
    """
    The visitor's IP address. X-Forwarded-For is trusted only when the app
    runs behind a reverse proxy (DJANGO_BEHIND_PROXY=1) - otherwise anyone
    could fake it to dodge the login lockout or hide in the audit log.
    The right-most entry is the address the proxy itself saw.
    """
    if request is None:
        return ""
    if getattr(settings, "TRUST_X_FORWARDED_FOR", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        hops = [h.strip() for h in forwarded.split(",") if h.strip()]
        if hops:
            return hops[-1][:45]
    return (request.META.get("REMOTE_ADDR", "") or "")[:45]

PERMISSIONS_POLICY = (
    "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), "
    "microphone=(), payment=(), usb=()"
)


class SecurityHeadersMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response
        self.static_prefix = "/" + settings.STATIC_URL.lstrip("/")

    def __call__(self, request):
        response = self.get_response(request)
        response.headers.setdefault("Permissions-Policy", PERMISSIONS_POLICY)
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        # Pages with salary / personal data must not stay in the browser cache
        # or in a shared proxy.
        if not request.path.startswith(self.static_prefix) and "Cache-Control" not in response.headers:
            response.headers["Cache-Control"] = "no-store, max-age=0"
            response.headers["Pragma"] = "no-cache"
        return response


class SessionIdleTimeoutMiddleware:
    SESSION_KEY = "_hrm_last_seen"

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        timeout = int(getattr(settings, "SESSION_IDLE_TIMEOUT_MINUTES", 0) or 0) * 60
        user = getattr(request, "user", None)
        if timeout and user is not None and user.is_authenticated:
            now = int(time.time())
            last_seen = request.session.get(self.SESSION_KEY)
            if last_seen and now - int(last_seen) > timeout:
                from app.permission import in_employee_portal

                employee_portal = in_employee_portal(request)
                logout(request)
                messages.info(request, "You were signed out after a period of inactivity.")
                return redirect("app:employee_login" if employee_portal else "app:login")
            # Write at most once a minute to keep session writes low.
            if not last_seen or now - int(last_seen) >= 60:
                request.session[self.SESSION_KEY] = now
        return self.get_response(request)


# ---------------------------------------------------------------------
# Upload checks
# ---------------------------------------------------------------------

def check_upload_content(uploaded_file):
    """
    Light content check that the file really is what its extension says,
    plus the MAX_UPLOAD_MB size limit. Returns an error message or "".
    (.xls exports from biometric software are often HTML/text, so .xls
    only gets the size check.)
    """
    max_mb = int(getattr(settings, "MAX_UPLOAD_MB", 10) or 10)
    if uploaded_file.size > max_mb * 1024 * 1024:
        return f"The file must be smaller than {max_mb} MB."
    name = (uploaded_file.name or "").lower()
    pos = uploaded_file.tell() if hasattr(uploaded_file, "tell") else 0
    try:
        uploaded_file.seek(0)
        head = uploaded_file.read(4096)
    finally:
        uploaded_file.seek(pos)
    if isinstance(head, str):
        head = head.encode("utf-8", "ignore")
    if name.endswith(".xlsx") and not head.startswith(b"PK\x03\x04"):
        return "This is not a valid .xlsx file."
    if name.endswith(".csv") and b"\x00" in head:
        return "This is not a valid .csv text file."
    if name.endswith((".dat", ".txt")) and b"\x00" in head and not head.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "This is not a text attendance log (ATTLOG) file."
    return ""
