from django.core.management.base import BaseCommand

from core.roles import ensure_roles


class Command(BaseCommand):
    help = "Create/update staff and patron role groups."

    def handle(self, *args, **options):
        ensure_roles()
        self.stdout.write(self.style.SUCCESS("Roles ready."))
