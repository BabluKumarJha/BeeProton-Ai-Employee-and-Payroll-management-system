"""
Role (group) definitions for BeeProton PeopleDesk.

Groups are created/updated automatically after every `migrate`
(see apps.py) and can also be refreshed with:

    python manage.py setup_hr_roles

Assign people to a group in Django admin -> Users -> Groups.
Superusers always have full access.
"""

from django.contrib.auth.models import Group, Permission


HR_MANAGER = "HR Manager"
HR_EXECUTIVE = "HR Executive"
DATA_SCIENTIST = "HR Analyst"  # read-only analytics role
EMPLOYEE = "Employee"

# Groups allowed into the HR panel.
HR_PANEL_GROUPS = (HR_MANAGER, HR_EXECUTIVE, DATA_SCIENTIST)

_ALL_MODELS = [
    "employee", "location", "shiftrule", "employeeweeklyoff", "leaverequest",
    "payroll", "attendance", "attendanceimport", "employeeimport",
    "employeelogin", "holiday", "hrpolicy",
    "biometricsettings", "biometricdevice", "punchlog", "punchsyncrun",
    "employeestatuslog",
    "salaryrevision", "shiftassignment", "employeeadvance", "advancerecovery",
    "candidate", "recruitmentagency", "jobopening",
    "workfromhome", "wfhdaylog",
]


def _model_perms(actions, models):
    return [f"{a}_{m}" for m in models for a in actions]


ROLE_PERMISSIONS = {
    # Full control of HR data, payroll and rules.
    HR_MANAGER: (
        _model_perms(["view", "add", "change", "delete"], [
            m for m in _ALL_MODELS if m != "hrpolicy"
        ])
        + ["view_hrpolicy", "change_hrpolicy"]
        + [
            "import_attendance", "import_employees", "approve_leave",
            "approve_wfh",
            "generate_payroll", "mark_payroll_paid", "manage_biometric",
        ]
    ),
    # Day-to-day HR operations, no payroll money actions / rule changes.
    HR_EXECUTIVE: (
        _model_perms(["view"], _ALL_MODELS)
        + _model_perms(["add", "change"], [
            "employee", "attendance", "leaverequest", "employeeweeklyoff",
            "holiday", "shiftassignment",
            "candidate", "recruitmentagency", "jobopening",
            "workfromhome", "wfhdaylog",
        ])
        + ["add_employeestatuslog"]
        + ["import_attendance", "import_employees", "approve_leave", "approve_wfh"]
    ),
    # Read-only analytics + data imports.
    DATA_SCIENTIST: (
        _model_perms(["view"], _ALL_MODELS)
        + ["import_attendance", "import_employees"]
    ),
    EMPLOYEE: [],
}


def ensure_roles(**kwargs):
    # Make sure this app's (custom) permissions exist before assigning them;
    # post_migrate handlers run in registration order.
    from django.apps import apps as global_apps
    from django.contrib.auth.management import create_permissions

    create_permissions(global_apps.get_app_config("app"), verbosity=0)

    for group_name, codenames in ROLE_PERMISSIONS.items():
        group, _ = Group.objects.get_or_create(name=group_name)
        perms = Permission.objects.filter(
            content_type__app_label="app",
            codename__in=codenames,
        )
        group.permissions.set(perms)
