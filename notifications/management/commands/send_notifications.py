from django.core.management.base import BaseCommand

from notifications.services import send_notifications


class Command(BaseCommand):
    help = "Kirim notifikasi email (pengingat H-1, keterlambatan, reservasi siap)."

    def handle(self, *args, **options):
        stats = send_notifications()
        self.stdout.write(
            f"Terkirim: {stats.sent}, Dilewati: {stats.skipped}, Gagal: {stats.failed}"
        )
