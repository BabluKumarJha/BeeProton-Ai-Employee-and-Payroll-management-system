"""
Request rate limiting (no extra package - uses Django's cache).

RateLimitMiddleware checks every request against the rules below with a
fixed-window counter per user (signed in) or per IP address (not signed
in, devices, API clients). When a limit is reached:

  * browser form posts / downloads -> redirected back to the page they
    came from with a pop-up message saying how long to wait
  * anything else in a browser   -> a "Too many requests" page (HTTP 429)
  * API clients and AJAX         -> JSON {"error", "retry_after"} (HTTP 429)
  * biometric devices (ADMS)     -> plain text (HTTP 429)
All 429 answers carry a Retry-After header, and every block is written
to the security log.

Limits can be changed in .env, e.g.  RATE_LIMIT_UPLOAD=20/600
(= 20 requests per 600 seconds). RATE_LIMIT_ENABLED=0 switches it off.
With several server processes, set CACHE_URL (Redis or database cache)
so all processes share the counters.
"""

import logging
import time
from dataclasses import dataclass

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.utils.http import url_has_allowed_host_and_scheme

from app.security import client_ip

security_log = logging.getLogger("hrm.security")


@dataclass(frozen=True)
class Rule:
    name: str
    label: str            # shown to the user: "Too many {label}"
    limit: int
    window: int           # seconds
    methods: tuple        # () = any method
    prefixes: tuple = ()  # path starts with one of these ...
    contains: tuple = ()  # ... or contains one of these
    per: str = "user"     # "user" (falls back to IP) or "ip"

    def matches(self, request):
        if self.methods and request.method not in self.methods:
            return False
        path = request.path
        if not self.prefixes and not self.contains:
            return True
        return path.startswith(self.prefixes) or any(part in path for part in self.contains)


def _limit(name, default):
    """'20/600' from settings.RATE_LIMITS (filled from .env) -> (20, 600)."""
    raw = (getattr(settings, "RATE_LIMITS", {}) or {}).get(name) or default
    try:
        count, seconds = str(raw).split("/", 1)
        return max(1, int(count)), max(1, int(seconds))
    except ValueError:
        count, seconds = default.split("/", 1)
        return int(count), int(seconds)


def rules():
    admin = "/" + getattr(settings, "ADMIN_URL", "admin/").strip("/") + "/"
    spec = [
        # name, label, default, methods, prefixes, contains, per
        ("login", "sign-in attempts", "20/300", ("POST",),
         ("/login/", "/employee/login/", admin + "login/"), (), "ip"),
        ("upload", "file uploads", "12/600", ("POST",),
         ("/attendance/import/", "/employees/import/", "/holidays/import/"), (), "user"),
        ("heavy", "payroll / processing runs", "10/300", ("POST",),
         ("/payroll/generate/", "/payroll/email-slips/", "/payroll/mark-paid/", "/hr-rules/apply/", "/hr-rules/reset/",
          "/biometric/sync/", "/biometric/rebuild/", "/biometric/test/"), ("/databackup/",), "user"),
        ("export", "downloads", "40/300", ("GET",),
         (), ("/export", "/salary-slip/", "/holidays/template/"), "user"),
        ("portal", "remote-work punches", "30/60", ("POST",), ("/employee/wfh/",), (), "user"),
        ("device", "device requests", "1200/60", (), ("/iclock/",), (), "ip"),
        ("api", "API requests", "120/60", (), ("/api/",), (), "ip"),
        ("global", "requests", "600/60", (), (), (), "user"),
    ]
    out = []
    for name, label, default, methods, prefixes, contains, per in spec:
        limit, window = _limit(name, default)
        out.append(Rule(name, label, limit, window, methods, tuple(prefixes), tuple(contains), per))
    return out


def _identity(request, per):
    user = getattr(request, "user", None)
    if per == "user" and user is not None and user.is_authenticated:
        return f"u{user.pk}"
    return "ip" + (client_ip(request) or "unknown")


def hit(rule, ident, now=None):
    """Count one request. Returns seconds to wait (0 = allowed)."""
    now = now or time.time()
    window_no = int(now // rule.window)
    key = f"rl:{rule.name}:{ident}:{window_no}"
    cache.add(key, 0, timeout=rule.window + 5)
    try:
        count = cache.incr(key)
    except ValueError:  # key expired between add and incr
        cache.set(key, 1, timeout=rule.window + 5)
        count = 1
    if count > rule.limit:
        return max(1, int(rule.window - (now % rule.window)) + 1)
    return 0


def _wants_json(request):
    accept = request.headers.get("Accept", "")
    return (
        request.path.startswith("/api/")
        or request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or ("application/json" in accept and "text/html" not in accept)
    )


def _wait_text(seconds):
    if seconds < 90:
        return f"{seconds} second{'s' if seconds != 1 else ''}"
    minutes = (seconds + 59) // 60
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


def limited_response(request, rule, retry_after):
    message = f"Too many {rule.label}. Please wait {_wait_text(retry_after)} and try again."

    if request.path.startswith("/iclock/"):
        response = HttpResponse("ERROR: too many requests", status=429, content_type="text/plain")
    elif _wants_json(request):
        response = JsonResponse({"error": message, "retry_after": retry_after}, status=429)
    else:
        referer = request.headers.get("Referer", "")
        back_ok = (
            referer
            and rule.name != "global"
            and url_has_allowed_host_and_scheme(referer, allowed_hosts={request.get_host()},
                                                require_https=request.is_secure())
        )
        if back_ok and hasattr(request, "_messages"):
            messages.warning(request, message)
            response = HttpResponseRedirect(referer)
        else:
            response = render(request, "app/rate_limited.html", {
                "message": message, "retry_after": retry_after, "back_url": referer if back_ok else "",
            }, status=429)
    response["Retry-After"] = str(retry_after)
    return response


class RateLimitMiddleware:
    """Must come after AuthenticationMiddleware and MessageMiddleware."""

    SKIP_PREFIXES = ("/static/", "/favicon")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if getattr(settings, "RATE_LIMIT_ENABLED", True) and not request.path.startswith(self.SKIP_PREFIXES):
            machine = request.path.startswith(("/iclock/", "/api/"))
            for rule in rules():
                if not rule.matches(request) or (machine and rule.name == "global"):
                    continue
                ident = _identity(request, rule.per)
                wait = hit(rule, ident)
                if wait:
                    security_log.warning(
                        "Rate limit '%s' reached by %s on %s %s (retry in %ss)",
                        rule.name, ident, request.method, request.path, wait,
                    )
                    return limited_response(request, rule, wait)
        return self.get_response(request)
