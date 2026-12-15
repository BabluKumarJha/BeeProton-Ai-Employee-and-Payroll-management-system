import calendar
from datetime import date

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from app.models import Employee, HRPolicy
from app.services.payroll import save_payroll


class Command(BaseCommand):
    help = "Generate / refresh payroll for a month. PAID payrolls stay locked."

    def add_arguments(self, parser):
        parser.add_argument("year", type=int)
        parser.add_argument("month", type=int)

    def handle(self, *args, year, month, **options):
        if not 1 <= month <= 12:
            raise CommandError("Month must be 1-12.")

        month_start = date(year, month, 1)
        month_end = date(year, month, calendar.monthrange(year, month)[1])
        employees = (
            Employee.objects.filter(joining_date__lte=month_end)
            .filter(Q(exit_date__isnull=True) | Q(exit_date__gte=month_start))
            .filter(Q(is_active=True) | Q(exit_date__gte=month_start))
        )

        policy = HRPolicy.get_solo()
        counts = {"created": 0, "updated": 0, "locked": 0, "skipped": 0}
        for employee in employees:
            try:
                with transaction.atomic():
                    _, action = save_payroll(employee, year, month, policy=policy)
                counts[action] += 1
            except Exception as exc:  # noqa: BLE001
                self.stderr.write(f"{employee.emp_id}: {exc}")

        self.stdout.write(self.style.SUCCESS(
            f"{calendar.month_name[month]} {year}: " +
            ", ".join(f"{k} {v}" for k, v in counts.items())
        ))
