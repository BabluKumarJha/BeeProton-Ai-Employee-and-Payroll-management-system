"""
Email payslips for a month.

    python manage.py email_salary_slips 2026 11            # all generated / paid payroll
    python manage.py email_salary_slips 2026 11 --unsent   # only those not emailed yet
    python manage.py email_salary_slips 2026 11 --emp 100  # one employee

Payroll staff: from the organisation email (slip with organisation details).
Contract staff: from the second email (plain slip, no organisation details).
SMTP passwords come from .env (ONROLL_EMAIL_PASSWORD / OFFROLL_EMAIL_PASSWORD).
Set both email accounts on the Policy Settings page.
"""

from django.core.management.base import BaseCommand, CommandError

from app.models import Payroll
from app.services.salary_mail import send_salary_slips


class Command(BaseCommand):
    help = "Email payslips for a month (payroll staff / contract staff accounts from Policy Settings)."

    def add_arguments(self, parser):
        parser.add_argument("year", type=int)
        parser.add_argument("month", type=int)
        parser.add_argument("--unsent", action="store_true", help="Skip slips already emailed.")
        parser.add_argument("--emp", help="Only this employee ID.")

    def handle(self, *args, **opts):
        if not 1 <= opts["month"] <= 12:
            raise CommandError("Month must be 1-12.")
        records = Payroll.objects.select_related("employee").filter(
            year=opts["year"], month=opts["month"],
            status__in=[Payroll.Status.GENERATED, Payroll.Status.PAID],
        )
        if opts.get("emp"):
            records = records.filter(employee__emp_id=opts["emp"])
        if not records.exists():
            raise CommandError("No generated payroll for that month - run Generate Payroll first.")

        report = send_salary_slips(records, only_unsent=opts["unsent"])
        self.stdout.write(self.style.SUCCESS(f"Sent: {report['sent']}  Skipped (already sent): {report['skipped']}"))
        if report["no_email"]:
            self.stdout.write(self.style.WARNING("No email address: " + ", ".join(report["no_email"])))
        if report["not_configured"]:
            self.stdout.write(self.style.WARNING(
                "Email account not set in Policy Settings for: " + ", ".join(report["not_configured"])))
        for line in report["failed"]:
            self.stdout.write(self.style.ERROR("Failed: " + line))
