# Import BaseCommand untuk membuat Django management command.
from django.core.management.base import BaseCommand
from django.utils.translation import gettext as _
from django.utils.translation import gettext as _lazy

# Import fungsi layanan pengiriman notifikasi WhatsApp dan cek konfigurasi.
from notifications.services import send_whatsapp_notifications
from notifications.whatsapp import is_whatsapp_configured


# Management command untuk mengirim notifikasi WhatsApp (opsional, hanya bila gateway aktif).
class Command(BaseCommand):
    # Deskripsi command (tampil di manage.py help).
    help = _lazy(
        "Kirim notifikasi WhatsApp (pengingat H-1, keterlambatan, reservasi siap) "
        "bila gateway dikonfigurasi."
    )

    # Handler command: cek konfigurasi lalu jalankan pengiriman dan cetak ringkasan.
    def handle(self, *args, **options):
        # Bila gateway belum dikonfigurasi, lewati tanpa membuat log.
        if not is_whatsapp_configured():
            self.stdout.write(
                _("WhatsApp belum dikonfigurasi (WHATSAPP_API_URL kosong), notifikasi dilewati.")
            )
            return
        # Jalankan service dan dapatkan statistik sent/skipped/failed.
        stats = send_whatsapp_notifications()
        # Tulis ringkasan ke stdout.
        self.stdout.write(
            _("Terkirim: %(sent)s, Dilewati: %(skipped)s, Gagal: %(failed)s")
            % {"sent": stats.sent, "skipped": stats.skipped, "failed": stats.failed}
        )
