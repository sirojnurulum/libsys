# Import datetime untuk parsing argumen --now.
from datetime import datetime

# Import BaseCommand/CommandError untuk membuat dan memvalidasi management command.
from django.core.management.base import BaseCommand, CommandError

# Import timezone untuk mengubah waktu naive menjadi aware.
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext as _lazy

# Import layanan eksekusi jadwal laporan.
from reports.services import run_scheduled_exports


# Management command untuk menjalankan ekspor laporan terjadwal yang jatuh tempo.
class Command(BaseCommand):
    # Deskripsi command (tampil di manage.py help).
    help = _lazy("Jalankan ekspor laporan terjadwal yang jatuh tempo dan kirim email.")

    # Tambahkan opsi --now untuk waktu acuan pengujian/operasional.
    def add_arguments(self, parser):
        parser.add_argument(
            "--now",
            dest="now",
            default=None,
            help=_lazy("Waktu acuan ISO-8601 (opsional, default waktu sekarang)."),
        )

    # Handler command: jalankan service lalu cetak ringkasan hitungan.
    def handle(self, *args, **options):
        # Waktu acuan default None (service memakai timezone.now).
        now = None
        raw_now = options.get("now")
        if raw_now:
            try:
                # Parse string ISO-8601 menjadi datetime.
                now = datetime.fromisoformat(raw_now)
            except ValueError as exc:
                # Format salah -> command error dengan pesan jelas.
                raise CommandError(_("Format --now tidak valid (gunakan ISO-8601).")) from exc
            # Waktu naive dianggap berada di zona waktu lokal aktif.
            if timezone.is_naive(now):
                now = timezone.make_aware(now, timezone.get_current_timezone())
        # Jalankan batch jadwal laporan.
        stats = run_scheduled_exports(now=now)
        # Cetak ringkasan jumlah dibuat/email/dilewati/gagal.
        self.stdout.write(
            _(
                "Dibuat: %(generated)s, Email: %(emailed)s, "
                "Dilewati: %(skipped)s, Gagal: %(failed)s"
            )
            % {
                "generated": stats["generated"],
                "emailed": stats["emailed"],
                "skipped": stats["skipped"],
                "failed": stats["failed"],
            }
        )
