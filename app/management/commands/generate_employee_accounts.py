import csv
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from app.services.employee_accounts import (
    generate_all_employee_accounts,
)

FIELDNAMES = [
    "employee_id",
    "employee_name",
    "designation",
    "username",
    "password",
    "created",
    "message",
]


class Command(BaseCommand):
    help = (
        "Generate login credentials for all existing employees. "
        "New passwords are printed on screen only; use --output to save them "
        "to a CSV OUTSIDE the project folder (e.g. a USB drive), and delete it "
        "after handing them out."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--output",
            help="Optional CSV path for the new credentials. Must be outside the project folder.",
        )

    def handle(self, *args, **options):
        output = options.get("output")
        if output:
            out_path = Path(output).expanduser().resolve()
            project = Path(settings.BASE_DIR).resolve()
            if out_path == project or project in out_path.parents:
                raise CommandError(
                    "For safety the credentials file can't be saved inside the "
                    f"project folder ({project}). Choose a path outside it."
                )

        credentials = generate_all_employee_accounts()
        new_accounts = [item for item in credentials if item["created"]]

        if output:
            with open(out_path, "w", newline="", encoding="utf-8") as csv_file:
                writer = csv.DictWriter(csv_file, fieldnames=FIELDNAMES)
                writer.writeheader()
                writer.writerows(new_accounts)
        else:
            for item in new_accounts:
                self.stdout.write(
                    f"{item['employee_id']}\t{item['employee_name']}\t"
                    f"username: {item['username']}\tpassword: {item['password']}"
                )

        self.stdout.write(self.style.SUCCESS(f"Processed {len(credentials)} employees."))
        self.stdout.write(f"New accounts created: {len(new_accounts)}")
        self.stdout.write(f"Existing accounts skipped: {len(credentials) - len(new_accounts)}")

        if output:
            self.stdout.write(
                self.style.WARNING(
                    f"New credentials saved to {out_path}. "
                    "Hand them out securely and delete the file afterward."
                )
            )
        elif new_accounts:
            self.stdout.write(
                self.style.WARNING(
                    "Passwords above are shown only once - they are not saved anywhere."
                )
            )
