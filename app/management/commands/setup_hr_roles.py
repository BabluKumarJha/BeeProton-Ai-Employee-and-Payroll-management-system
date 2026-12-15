from django.core.management.base import BaseCommand

from app.models import HRPolicy
from app.roles import ROLE_PERMISSIONS, ensure_roles


class Command(BaseCommand):
    help = "Create / refresh HR role groups and their permissions."

    def handle(self, *args, **options):
        ensure_roles()
        HRPolicy.get_solo()
        for name, perms in ROLE_PERMISSIONS.items():
            self.stdout.write(f"  {name}: {len(perms)} permissions")
        self.stdout.write(self.style.SUCCESS("HR roles are up to date."))
