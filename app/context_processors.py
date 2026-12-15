from app.permission import (
    get_employee_login_profile,
    in_employee_portal,
    user_can_access_hr_panel,
    user_can_view_payroll,
)


def hrm_access(request):
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return {
            "is_hr_user": False,
            "can_view_payroll": False,
            "can_view_recruitment": False,
            "employee_login_profile": None,
        }

    employee_portal = in_employee_portal(request)
    hr_mode = not employee_portal and user_can_access_hr_panel(user)
    return {
        "employee_portal_mode": employee_portal,
        "is_hr_user": hr_mode,
        "is_admin_mode": hr_mode and user.is_superuser,
        "can_view_payroll": hr_mode and user_can_view_payroll(user),
        "can_view_recruitment": hr_mode and (user.is_superuser or user.has_perm("app.view_candidate")),
        "can_edit_rules": hr_mode and (user.is_superuser or user.has_perm("app.change_hrpolicy")),
        "employee_login_profile": get_employee_login_profile(user),
    }


def branding(request):
    """Product identity (BeeProton PeopleDesk) + organisation name for every page (cached, no query per page)."""
    from django.conf import settings
    from django.core.cache import cache
    from django.db import DatabaseError

    from app.models import HRPolicy

    org_name = cache.get(HRPolicy.BRANDING_CACHE_KEY)
    if org_name is None:
        try:
            org_name = HRPolicy.get_solo().display_name
        except DatabaseError:
            org_name = getattr(settings, "ORG_NAME", "")
        cache.set(HRPolicy.BRANDING_CACHE_KEY, org_name, 300)
    from app import branding as product

    return {
        "org_name": org_name,
        "app_title": getattr(settings, "APP_TITLE", product.PRODUCT_NAME),
        "org_logo": getattr(settings, "ORG_LOGO", "app/img/logo.png"),
        **product.as_context(),
    }
