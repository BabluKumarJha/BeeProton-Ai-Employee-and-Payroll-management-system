"""
Kept for backwards compatibility - all access rules now live in
app/permission.py. Import from there in new code.
"""

from functools import wraps

from django.core.exceptions import PermissionDenied

from app.permission import (  # noqa: F401
    admin_hr_required,
    employee_required,
    permission_required,
    user_can_access_hr_panel,
)

# Old name used by earlier views.
custom_panel_required = admin_hr_required


def superuser_required(view_func):
    @wraps(view_func)
    @admin_hr_required
    def wrapper(request, *args, **kwargs):
        if not request.user.is_superuser:
            raise PermissionDenied(
                "Only the system administrator can access this page."
            )
        return view_func(request, *args, **kwargs)

    return wrapper
