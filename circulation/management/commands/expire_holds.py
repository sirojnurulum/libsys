# Import BaseCommand untuk membuat Django management command.
from django.core.management.base import BaseCommand
from django.utils.translation import gettext as _
from django.utils.translation import gettext as _lazy

# Import layanan kedaluwarsa reservasi.
from circulation.hold_jobs import expire_ready_holds


# Management command untuk menandai reservasi READY yang sudah kedaluwarsa.
class Command(BaseCommand):
    # Deskripsi command (tampil di manage.py help).
    help = _lazy("Tandai reservasi READY yang sudah kedaluwarsa dan lepaskan eksemplar titipan.")

    # Handler command: jalankan job lalu cetak jumlah hold yang kedaluwarsa.
    def handle(self, *args, **options):
        count = expire_ready_holds()
        self.stdout.write(_("Kedaluwarsa: %(count)s") % {"count": count})
