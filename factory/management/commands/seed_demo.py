from django.core.management.base import BaseCommand

from factory.seed import load_master_data, PASSWORD, USERS


class Command(BaseCommand):
    help = "Load the section 5 master data (items, BOM, customers, opening stock) and demo logins"

    def handle(self, *args, **opts):
        load_master_data()
        self.stdout.write(self.style.SUCCESS("Master data loaded. Logins (password for all: %s):" % PASSWORD))
        for username, role, _ in USERS:
            self.stdout.write(f"  {username:12s} role={role}")
