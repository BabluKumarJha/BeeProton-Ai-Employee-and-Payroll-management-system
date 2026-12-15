from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone
from django.utils.dateparse import parse_date

from app.services.biometric.punches import build_attendance, link_unmatched_punches


class Command(BaseCommand):
    help = "Re-create daily attendance from stored biometric punches."

    def add_arguments(self, parser):
        parser.add_argument("--from", dest="from_date")
        parser.add_argument("--to", dest="to_date")

    def handle(self, *args, **options):
        today = timezone.localdate()
        date_to = parse_date(options["to_date"] or "") or today
        date_from = parse_date(options["from_date"] or "") or date_to - timedelta(days=6)
        linked = link_unmatched_punches()
        changed = build_attendance(date_from, min(date_to, today))
        self.stdout.write(self.style.SUCCESS(
            f"{changed} attendance day(s) updated; {linked} punch(es) newly linked."
        ))
