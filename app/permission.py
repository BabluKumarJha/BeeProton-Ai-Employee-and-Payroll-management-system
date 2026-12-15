"""
Access control for BeeProton PeopleDesk.

Who can do what
---------------
* Superuser ............. everything.
* HR Manager group ...... HR panel + payroll + HR rules.
* HR Executive group .... HR panel, imports, leave approval (no payroll money).
* HR Analyst group ...... HR panel read-only + imports.
* Employee (EmployeeLogin linked user) .. only the employee portal.

Groups/permissions are defined in app/roles.py.
"""

from functools import wraps
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from django.urls import reverse

from app.models import EmployeeLogin
from app.roles import HR_PANEL_GROUPS

# Backwards-compatible name.
HR_GROUPS = HR_PANEL_GROUPS

# Which login page the current session came through.
#   "employee" -> Employee login link: ONLY the person's own portal, even if
#                 the same account is an HR user or superuser.
#   "hr"       -> HR login: HR panel as per the user's role.
PORTAL_SESSION_KEY = "login_portal"
PORTAL_EMPLOYEE = "employee"
PORTAL_HR = "hr"


def set_login_portal(request, portal):
    request.session[PORTAL_SESSION_KEY] = portal


def in_employee_portal(request):
    session = getattr(request, "session", None)
    return bool(session) and session.get(PORTAL_SESSION_KEY) == PORTAL_EMPLOYEE


def get_employee_login_profile(user):
    if not user.is_authenticated:
        return None

    return (
        EmployeeLogin.objects
        .select_related("employee")
        .filter(user=user)
        .first()
    )


def user_can_access_hr_panel(user):
    if not user.is_authenticated or not user.is_active:
        return False

    if user.is_superuser:
        return True

    return user.groups.filter(name__in=HR_PANEL_GROUPS).exists()


def user_can_view_payroll(user):
    return user.is_authenticated and (
        user.is_superuser or user.has_perm("app.view_payroll")
    )


def _login_redirect(request, url_name):
    query = urlencode({"next": request.get_full_path()})
    return redirect(f"{reverse(url_name)}?{query}")


def admin_hr_required(view_func):
    """HR panel pages. Employees are sent to their own portal."""

    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        user = request.user

        if not user.is_authenticated:
            return _login_redirect(request, "app:login")

        if in_employee_portal(request):
            # Logged in through the Employee login: no HR pages, whatever the role.
            if get_employee_login_profile(user) is not None:
                from django.contrib import messages

                messages.warning(
                    request,
                    "You are signed in through the Employee portal, so you can see only "
                    "your own details. Use the HR login for HR access.",
                )
                return redirect("app:employee_self_dashboard")
            raise PermissionDenied("HR pages are not available in the employee portal.")

        if user_can_access_hr_panel(user):
            return view_func(request, *args, **kwargs)

        if get_employee_login_profile(user) is not None:
            return redirect("app:employee_self_dashboard")

        raise PermissionDenied("Admin or HR access required.")

    return wrapped


def permission_required(permission_name):
    """
    HR panel page that also needs a specific Django permission,
    e.g. @permission_required("app.import_attendance").
    """

    def decorator(view_func):
        @wraps(view_func)
        @admin_hr_required
        def wrapper(request, *args, **kwargs):
            if request.user.is_superuser or request.user.has_perm(permission_name):
                return view_func(request, *args, **kwargs)

            raise PermissionDenied(
                "You do not have permission to perform this action."
            )

        return wrapper

    return decorator


def employee_required(view_func):
    """Employee portal pages. Passes employee_login=<EmployeeLogin>."""

    @login_required(login_url="app:employee_login")
    @wraps(view_func)
    def wrapped(request, *args, **kwargs):
        user = request.user
        employee_profile = get_employee_login_profile(user)

        if employee_profile is None:
            if user_can_access_hr_panel(user):
                return redirect("app:home")

            raise PermissionDenied(
                "No employee profile is linked to this account."
            )

        if not employee_profile.is_enabled:
            raise PermissionDenied("Employee account is disabled.")

        if not employee_profile.employee.is_active:
            raise PermissionDenied("Employee profile is inactive.")

        return view_func(
            request,
            *args,
            employee_login=employee_profile,
            **kwargs,
        )

    return wrapped
