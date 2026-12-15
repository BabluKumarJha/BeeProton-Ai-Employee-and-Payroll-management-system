"""
Brute-force protection for every login (HR login, employee login and
Django admin) - no extra package needed.

After LOGIN_FAILURE_LIMIT wrong passwords for the same username (or
LOGIN_IP_FAILURE_LIMIT from the same IP address) logins are refused for
LOGIN_LOCKOUT_SECONDS. A successful login clears the username counter.

Counters live in Django's cache. The default cache is in memory, which is
fine for `runserver` / a single server process. With several worker
processes, switch CACHES to the database cache:

    CACHES = {"default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "hrm_cache",
    }}

and run `python manage.py createcachetable` once.
"""

import time

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.core.cache import cache
from django.core.exceptions import PermissionDenied


def _limit():
    return int(getattr(settings, "LOGIN_FAILURE_LIMIT", 5))


def _ip_limit():
    return int(getattr(settings, "LOGIN_IP_FAILURE_LIMIT", 30))


def _lock_seconds():
    return int(getattr(settings, "LOGIN_LOCKOUT_SECONDS", 15 * 60))


def _ip(request):
    from app.security import client_ip

    return client_ip(request)


def _keys(request, username):
    user_key = f"hrm_login:user:{(username or '').strip().lower()}"
    ip_key = f"hrm_login:ip:{_ip(request)}"
    return user_key, ip_key


def _locked_for(key):
    data = cache.get(key) or {}
    until = data.get("locked_until", 0)
    remaining = int(until - time.time())
    return remaining if remaining > 0 else 0


def seconds_locked(request, username):
    """How many seconds this username / IP is still locked out (0 = not locked)."""
    user_key, ip_key = _keys(request, username)
    return max(_locked_for(user_key), _locked_for(ip_key) if _ip(request) else 0)


def _register_failure(key, limit):
    data = cache.get(key) or {"count": 0, "locked_until": 0}
    if data.get("locked_until", 0) > time.time():
        return
    data["count"] = data.get("count", 0) + 1
    if data["count"] >= limit:
        data = {"count": 0, "locked_until": time.time() + _lock_seconds()}
    cache.set(key, data, _lock_seconds())


def clear_lockout(username):
    """Unlock a username straight away (used when HR resets the password)."""
    cache.delete(f"hrm_login:user:{(username or '').strip().lower()}")


def lockout_message(seconds):
    minutes = max(1, (seconds + 59) // 60)
    return (
        "Too many wrong passwords. For safety this login is locked - "
        f"please try again in {minutes} minute{'s' if minutes != 1 else ''}, "
        "or ask HR/admin to reset your password."
    )


class LockoutModelBackend(ModelBackend):
    """ModelBackend that refuses to check passwords while locked out."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get(get_user_model().USERNAME_FIELD)
        if seconds_locked(request, username):
            # Stops Django trying any other backend; fires user_login_failed.
            raise PermissionDenied("Login temporarily locked.")
        return super().authenticate(request, username=username, password=password, **kwargs)


def _on_login_failed(sender, credentials, request=None, **kwargs):
    username = credentials.get("username") or credentials.get(get_user_model().USERNAME_FIELD) or ""
    user_key, ip_key = _keys(request, username)
    _register_failure(user_key, _limit())
    if _ip(request):
        _register_failure(ip_key, _ip_limit())


def _on_logged_in(sender, request, user, **kwargs):
    user_key, _ = _keys(request, user.get_username())
    cache.delete(user_key)


def connect():
    user_login_failed.connect(_on_login_failed, dispatch_uid="hrm_login_guard_failed")
    user_logged_in.connect(_on_logged_in, dispatch_uid="hrm_login_guard_ok")
