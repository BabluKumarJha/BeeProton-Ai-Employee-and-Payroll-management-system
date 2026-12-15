from django.shortcuts import redirect


class EmployeePortalMiddleware:
    """
    A session that logged in through the Employee login may not open the
    Django admin either (the HR panel itself is guarded in app/permission.py).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from app.permission import in_employee_portal

        if (
            request.path.startswith(self.admin_prefix())
            and getattr(request, "user", None) is not None
            and request.user.is_authenticated
            and in_employee_portal(request)
        ):
            return redirect(self.EMPLOYEE_HOME_URL)
        return self.get_response(request)

    EMPLOYEE_HOME_URL = "/employee/dashboard/"

    @staticmethod
    def admin_prefix():
        from django.conf import settings

        return "/" + settings.ADMIN_URL
