import secrets
import string

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import transaction

from app.models import Employee, EmployeeLogin


User = get_user_model()


def generate_password(length=10):
    characters = (
        string.ascii_letters
        + string.digits
        + "!@#$%&*"
    )

    return "".join(
        secrets.choice(characters)
        for _ in range(length)
    )


def make_username(employee):
    base_username = (
        str(employee.emp_id).strip().lower()
        if employee.emp_id
        else f"employee{employee.pk}"
    )

    username = base_username
    counter = 1

    while User.objects.filter(
        username=username,
    ).exists():
        username = f"{base_username}{counter}"
        counter += 1

    return username


@transaction.atomic
def create_employee_login(
    employee,
    password=None,
):
    existing_login = (
        EmployeeLogin.objects
        .filter(employee=employee)
        .select_related("user")
        .first()
    )

    if existing_login:
        return {
            "employee_id": employee.emp_id,
            "employee_name": employee.name,
            "designation": employee.designation,
            "username": existing_login.username,
            "password": "",
            "created": False,
            "message": "Login already exists.",
        }

    username = make_username(employee)
    raw_password = password or generate_password()

    user = User.objects.create_user(
        username=username,
        password=raw_password,
        first_name=employee.name[:150],
        is_active=employee.is_active,
        is_staff=False,
        is_superuser=False,
    )

    employee_group, _ = Group.objects.get_or_create(
        name="Employee",
    )

    user.groups.add(employee_group)

    employee_login = EmployeeLogin.objects.create(
        employee=employee,
        user=user,
        username=username,
        is_enabled=employee.is_active,
    )

    return {
        "employee_id": employee.emp_id,
        "employee_name": employee.name,
        "designation": employee.designation,
        "username": employee_login.username,
        "password": raw_password,
        "created": True,
        "message": "Login created.",
    }


@transaction.atomic
def generate_all_employee_accounts():
    credentials = []

    employees = Employee.objects.all().order_by("name")

    for employee in employees:
        result = create_employee_login(
            employee=employee,
        )

        credentials.append(result)

    return credentials