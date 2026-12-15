"""
Make a database backup into the "backups" folder (for Windows Task Scheduler).

    python manage.py backup_database             # one backup
    python manage.py backup_database --keep 30   # and keep only the newest 30 automatic backups
"""

from django.core.management.base import BaseCommand, CommandError

from app.audit import audit_log
from app.services.backup import create_backup, prune_backups


class Command(BaseCommand):
    help = "Back up the BeeProton PeopleDesk database into the backups folder."

    def add_arguments(self, parser):
        parser.add_argument("--keep", type=int, default=0, help="Keep only this many automatic backups (0 = keep all).")
        parser.add_argument("--note", default="", help="Optional note.")

    def handle(self, *args, **opts):
        try:
            record = create_backup(username="system (scheduled)", kind="AUTO", note=opts["note"])
        except Exception as exc:  # noqa: BLE001
            raise CommandError(f"Backup failed: {exc}") from exc
        audit_log("BACKUP", record, note=f"Scheduled backup created ({record.size_display})")
        self.stdout.write(self.style.SUCCESS(f"Backup created: {record.file_name} ({record.size_display})"))
        if opts["keep"]:
            removed = prune_backups(opts["keep"])
            if removed:
                self.stdout.write(f"Removed {removed} old automatic backup(s).")
