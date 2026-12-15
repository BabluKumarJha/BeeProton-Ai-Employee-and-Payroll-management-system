from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.dateparse import parse_date

from app.models import Attendance
from app.services.hr_rules import recalculate_attendance


class Command(BaseCommand):
    help = (
        "Re-apply current HR rules (HR Policy + shift rules + approved "
        "leaves + holidays) to already-imported attendance. Records HR "
        "corrected by hand are never touched."
    )

    def add_arguments(self, parser):
        parser.add_argument("--from", dest="from_date", help="YYYY-MM-DD")
        parser.add_argument("--to", dest="to_date", help="YYYY-MM-DD")
        parser.add_argument("--employee", help="Employee ID (emp_id)")

    def handle(self, *args, **options):
        records = Attendance.objects.all()

        for key, lookup in (("from_date", "attendance_date__gte"), ("to_date", "attendance_date__lte")):
            if options[key]:
                value = parse_date(options[key])
                if value is None:
                    raise CommandError(f"Invalid date: {options[key]}")
                records = records.filter(**{lookup: value})

        if options["employee"]:
            records = records.filter(employee__emp_id=options["employee"])

        with transaction.atomic():
            checked, changed = recalculate_attendance(records)

        self.stdout.write(self.style.SUCCESS(
            f"Checked {checked} records, updated {changed}."
        ))
