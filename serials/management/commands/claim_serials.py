# Management command untuk menandai terbitan berkala yang terlambat sebagai klaim.
from django.core.management.base import BaseCommand

from serials.services import claim_overdue_issues


# Command `python manage.py claim_serials`.
class Command(BaseCommand):
    # Deskripsi command (tampil di manage.py help).
    help = "Tandai terbitan berkala yang melewati batas klaim sebagai status klaim."

    # Handler command: jalankan klaim lalu cetak jumlah terbitan yang ditandai.
    def handle(self, *args, **options):
        count = claim_overdue_issues()
        self.stdout.write(f"{count} terbitan ditandai sebagai klaim.")
