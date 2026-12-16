# Management command: `python manage.py setup_roles`.
from django.core.management.base import BaseCommand

from core.roles import ensure_roles


class Command(BaseCommand):
    # Deskripsi command yang tampil di `manage.py help`.
    help = "Create/update staff and patron role groups."

    def handle(self, *args, **options):
        # Buat/sinkronkan semua grup peran beserta permission-nya.
        ensure_roles()
        # Tulis pesan sukses ke stdout.
        self.stdout.write(self.style.SUCCESS("Roles ready."))
