# Import BaseCommand untuk membuat Django management command.
from django.core.management.base import BaseCommand

# Import fungsi layanan pengiriman notifikasi.
from notifications.services import send_notifications


# Management command untuk mengirim semua notifikasi email yang relevan.
class Command(BaseCommand):
    # Deskripsi command (tampil di manage.py help).
    help = "Kirim notifikasi email (pengingat H-1, keterlambatan, reservasi siap)."

    # Handler command: jalankan pengiriman lalu cetak ringkasan statistik.
    def handle(self, *args, **options):
        # Jalankan service dan dapatkan statistik sent/skipped/failed.
        stats = send_notifications()
        # Tulis ringkasan ke stdout.
        self.stdout.write(
            f"Terkirim: {stats.sent}, Dilewati: {stats.skipped}, Gagal: {stats.failed}"
        )
