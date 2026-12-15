"""
Pull punches from the configured vendor API and update attendance.

Schedule it (Windows Task Scheduler) every 15 minutes:
    Program : C:\\path\\to\\python.exe
    Args    : manage.py sync_biometric
    Start in: the BeeProton PeopleDesk project folder (where manage.py is)
"""

from django.core.management.base import BaseCommand, CommandError
from django.utils.dateparse import parse_date

from app.models import BiometricSettings
from app.services.biometric.providers import run_sync


class Command(BaseCommand):
    help = "Pull punches from the eSSL / vendor API and rebuild attendance."

    def add_arguments(self, parser):
        parser.add_argument("--from", dest="from_date", help="YYYY-MM-DD (default: lookback days)")
        parser.add_argument("--to", dest="to_date", help="YYYY-MM-DD (default: today)")

    def handle(self, *args, **options):
        settings = BiometricSettings.get_solo()
        if settings.provider == BiometricSettings.Provider.NONE:
            self.stdout.write("No vendor API configured - nothing to pull.")
            return

        dates = {}
        for key in ("from_date", "to_date"):
            if options[key]:
                dates[key] = parse_date(options[key])
                if dates[key] is None:
                    raise CommandError(f"Invalid date {options[key]}")

        run = run_sync(dates.get("from_date"), dates.get("to_date"), triggered_by="command")
        style = self.style.SUCCESS if run.ok else self.style.ERROR
        self.stdout.write(style(run.message))
        if not run.ok:
            raise SystemExit(1)
