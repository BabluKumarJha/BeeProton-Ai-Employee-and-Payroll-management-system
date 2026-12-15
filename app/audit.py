"""
Change history (audit log).

Every create / change / delete of the important BeeProton PeopleDesk records is written to
AuditLog with WHO did it, WHEN, from WHICH page / IP, and the old -> new value
of every changed field. Logins (and failed logins) are recorded too.

* Works for the HR panel, Django admin and management commands
  (commands are recorded as "system").
* Passwords / API keys are never stored - only "(changed)".
* Encrypted personal data (mobile, email, address ...) shows as "(hidden)".
* Bulk jobs (attendance import, recalculation, payroll generation) are
  recorded as one summary line instead of thousands of rows.
* Only superusers can see the log (Django admin -> Change history).
"""

import json
import threading
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.db.models.signals import m2m_changed, post_delete, post_save, pre_save

_local = threading.local()

SECRET_FIELDS = {
    "password",
    "onroll_email_password",
    "offroll_email_password",
    "api_password",
    "inbound_api_key",
}
SKIP_FIELDS = {
    "created_at", "updated_at", "last_login", "generated_on",
    "mobile_hash", "emergency_hash",
}

# model label -> options
#   fields      : only these fields are compared (None = all)
#   skip_create : creates are not logged (bulk generated rows)
#   only_if     : callable(instance) -> log only when True
TRACKED = {
    "app.employee": {},
    "app.location": {},
    "app.shiftrule": {},
    "app.hrpolicy": {},
    "app.holiday": {},
    "app.leaverequest": {},
    "app.workfromhome": {},
    "app.wfhdaylog": {"fields": ["login_time", "logout_time", "edited_by"], "skip_create": True},
    "app.employeeweeklyoff": {},
    "app.salaryrevision": {},
    "app.shiftassignment": {},
    "app.employeeadvance": {},
    "app.employeelogin": {},
    "app.candidate": {},
    "app.recruitmentagency": {},
    "app.jobopening": {},
    "app.biometricsettings": {"fields": None},
    "app.biometricdevice": {"fields": ["name", "serial_number", "location", "is_approved", "pull_via_api"]},
    "app.attendance": {"only_if": lambda obj: obj.manual_override},
    "app.payroll": {"fields": ["status", "paid_on", "notes"], "skip_create": True},
    "auth.user": {"fields": ["username", "first_name", "last_name", "email", "is_active", "is_staff", "is_superuser", "password"]},
    "auth.group": {},
}


# ---------------------------------------------------------------------
# Current request (who / where)
# ---------------------------------------------------------------------

class AuditMiddleware:
    """Remembers the current request so model signals know who changed what."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        _local.request = request
        try:
            return self.get_response(request)
        finally:
            _local.request = None


def _request():
    return getattr(_local, "request", None)


def _who(request=None):
    request = request or _request()
    user = getattr(request, "user", None) if request is not None else None
    if user is not None and getattr(user, "is_authenticated", False):
        return user, user.get_username()
    if request is None:
        return None, "system"
    return None, "anonymous"


def _ip(request):
    from app.security import client_ip

    return client_ip(request) or None


# ---------------------------------------------------------------------
# Writing log rows
# ---------------------------------------------------------------------

def _to_text(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (datetime, date, time)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, timedelta):
        minutes = int(value.total_seconds() // 60)
        return f"{minutes // 60}:{minutes % 60:02d}"
    if isinstance(value, Decimal):
        return format(value.normalize(), "f") if value == value.to_integral() else str(value)
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)[:500]
    return str(value)[:500]


def audit_log(action, obj=None, *, changes=None, note="", model_label="", object_repr="", request=None, user=None):
    """Write one AuditLog row. Never raises (logging must not break HR work)."""
    from app.models import AuditLog

    try:
        request = request or _request()
        log_user, username = (user, user.get_username()) if user is not None else _who(request)
        if obj is not None:
            model_label = model_label or obj._meta.label_lower
            object_repr = object_repr or str(obj)
        AuditLog.objects.create(
            user=log_user,
            username=username[:150],
            action=action,
            model_label=model_label[:100],
            model_name=(_cap(obj._meta.verbose_name) if obj is not None else model_label)[:100],
            object_id=str(obj.pk)[:64] if obj is not None and obj.pk is not None else "",
            object_repr=object_repr[:250],
            changes=changes or {},
            note=note[:500],
            ip_address=_ip(request),
            path=(request.path[:250] if request is not None else ""),
        )
    except Exception:  # noqa: BLE001
        pass


def _fields(model, opts):
    names = opts.get("fields")
    for field in model._meta.concrete_fields:
        if field.primary_key or field.name in SKIP_FIELDS:
            continue
        if names is not None and field.name not in names:
            continue
        yield field


def _display(field, raw):
    if field.name in SECRET_FIELDS:
        return "(set)" if raw else ""
    if getattr(field, "encrypted", False):
        # Personal data is encrypted at rest - never copy it into the log.
        return "(hidden)" if raw not in (None, "") else ""
    if raw is None or raw == "":
        return ""
    if field.is_relation:
        try:
            return str(field.related_model._default_manager.get(pk=raw))[:200]
        except Exception:  # noqa: BLE001
            return f"#{raw}"
    if field.choices:
        return str(dict(field.flatchoices).get(raw, raw))
    return _to_text(raw)


def _snapshot(instance, opts):
    return {f.name: f.value_from_object(instance) for f in _fields(type(instance), opts)}


def _cap(text):
    text = str(text)
    return text[:1].upper() + text[1:]


def _label(model, name):
    try:
        return _cap(model._meta.get_field(name).verbose_name)
    except Exception:  # noqa: BLE001
        return name


def _opts(sender):
    return TRACKED.get(sender._meta.label_lower)


def _on_pre_save(sender, instance, raw=False, **kwargs):
    opts = _opts(sender)
    if opts is None or raw or instance.pk is None:
        return
    only_if = opts.get("only_if")
    if only_if and not only_if(instance):
        return
    old = sender._default_manager.filter(pk=instance.pk).first()
    instance._audit_old = _snapshot(old, opts) if old is not None else None


def _on_post_save(sender, instance, created, raw=False, **kwargs):
    opts = _opts(sender)
    if opts is None or raw:
        return
    only_if = opts.get("only_if")
    if only_if and not only_if(instance):
        return
    model = type(instance)
    new = _snapshot(instance, opts)

    if created or getattr(instance, "_audit_old", None) is None:
        if opts.get("skip_create"):
            return
        changes = {}
        for f in _fields(model, opts):
            shown = _display(f, new.get(f.name))
            if shown not in ("", "No"):
                changes[_label(model, f.name)] = ["", shown]
        audit_log("CREATE", instance, changes=changes)
        return

    old = instance._audit_old
    changes = {}
    for f in _fields(model, opts):
        if old.get(f.name) != new.get(f.name):
            if f.name in SECRET_FIELDS:
                changes[_label(model, f.name)] = ["", "(changed)"]
            else:
                changes[_label(model, f.name)] = [_display(f, old.get(f.name)), _display(f, new.get(f.name))]
    instance._audit_old = new
    if changes:
        audit_log("UPDATE", instance, changes=changes)


def _on_post_delete(sender, instance, **kwargs):
    opts = _opts(sender)
    if opts is None:
        return
    model = type(instance)
    changes = {}
    for f in _fields(model, opts):
        shown = _display(f, f.value_from_object(instance))
        if shown not in ("", "No"):
            changes[_label(model, f.name)] = [shown, ""]
    audit_log("DELETE", instance, changes=changes)


def _on_m2m(sender, instance, action, model, pk_set, **kwargs):
    if action not in {"post_add", "post_remove", "post_clear"}:
        return
    if instance._meta.label_lower not in {"auth.user", "auth.group", "app.shiftrule", "app.location"}:
        return
    names = ", ".join(sorted(str(o) for o in model._default_manager.filter(pk__in=pk_set or []))) or "all"
    field = _cap(model._meta.verbose_name_plural)
    if action == "post_add":
        changes = {field: ["", f"added: {names}"]}
    elif action == "post_remove":
        changes = {field: [f"removed: {names}", ""]}
    else:
        changes = {field: ["all removed", ""]}
    audit_log("UPDATE", instance, changes=changes)


def _on_login(sender, request, user, **kwargs):
    audit_log("LOGIN", user, request=request, user=user, note=request.path if request else "")


def _on_logout(sender, request, user, **kwargs):
    if user is not None:
        audit_log("LOGOUT", user, request=request, user=user)


def _on_login_failed(sender, credentials, request=None, **kwargs):
    username = str((credentials or {}).get("username", ""))[:150]
    audit_log(
        "LOGIN_FAILED", None, request=request, model_label="auth.user",
        object_repr=username, note=f"Failed login for '{username}'",
    )


def connect():
    pre_save.connect(_on_pre_save, dispatch_uid="hrm_audit_pre_save")
    post_save.connect(_on_post_save, dispatch_uid="hrm_audit_post_save")
    post_delete.connect(_on_post_delete, dispatch_uid="hrm_audit_post_delete")
    m2m_changed.connect(_on_m2m, dispatch_uid="hrm_audit_m2m")
    user_logged_in.connect(_on_login, dispatch_uid="hrm_audit_login")
    user_logged_out.connect(_on_logout, dispatch_uid="hrm_audit_logout")
    user_login_failed.connect(_on_login_failed, dispatch_uid="hrm_audit_login_failed")
