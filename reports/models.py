# Import validasi email untuk memeriksa daftar penerima laporan terjadwal.
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

# Import modul models Django untuk mendefinisikan tabel jadwal laporan.
from django.db import models
from django.utils.translation import gettext_lazy as _

# Pilihan slug laporan yang boleh dijadwalkan (harus selaras dengan REPORT_TITLES di services).
REPORT_SLUG_CHOICES = [
    ("koleksi", _("Laporan Koleksi")),
    ("koleksi_lokasi", _("Ringkasan Koleksi per Lokasi")),
    ("sirkulasi", _("Laporan Sirkulasi")),
    ("sirkulasi_bulanan", _("Rekap Sirkulasi Bulanan")),
    ("keterlambatan", _("Laporan Keterlambatan")),
    ("denda", _("Laporan Denda")),
    ("anggota", _("Laporan Anggota")),
    ("anggota_aktif", _("Anggota Aktif")),
    ("populer", _("Buku Populer")),
]


# Jadwal ekspor laporan otomatis: laporan apa, formatnya, penerima email, dan frekuensinya.
class ReportSchedule(models.Model):
    # Format file hasil ekspor yang didukung.
    class ExportFormat(models.TextChoices):
        XLSX = "xlsx", _("Excel (XLSX)")
        PDF = "pdf", _("PDF")

    # Frekuensi eksekusi jadwal: harian, mingguan (>= 7 hari), atau bulanan (ganti bulan).
    class Frequency(models.TextChoices):
        DAILY = "daily", _("Harian")
        WEEKLY = "weekly", _("Mingguan")
        MONTHLY = "monthly", _("Bulanan")

    # Nama jadwal (unik) untuk identifikasi di admin/dasbor.
    name = models.CharField(max_length=150, unique=True)
    # Slug laporan yang akan diekspor (lihat REPORT_SLUG_CHOICES).
    report_slug = models.CharField(max_length=64, choices=REPORT_SLUG_CHOICES)
    # Format file ekspor (xlsx default, atau pdf).
    export_format = models.CharField(
        max_length=8, choices=ExportFormat.choices, default=ExportFormat.XLSX
    )
    # Daftar email penerima, dipisah koma; boleh kosong bila hanya ingin simpan file.
    recipients = models.TextField(
        blank=True, help_text=_("Alamat email penerima, pisahkan dengan koma.")
    )
    # Frekuensi eksekusi jadwal.
    frequency = models.CharField(
        max_length=10, choices=Frequency.choices, default=Frequency.DAILY
    )
    # Status aktif; jadwal nonaktif tidak diproses command.
    is_active = models.BooleanField(default=True)
    # Waktu eksekusi terakhir yang berhasil; null berarti belum pernah jalan.
    last_run_at = models.DateTimeField(null=True, blank=True)
    # Timestamp pembuatan dan perubahan terakhir.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Urutkan jadwal berdasarkan nama untuk tampilan yang konsisten.
        ordering = ["name", "id"]
        # Label Indonesia untuk admin.
        verbose_name = _("Jadwal Laporan")
        verbose_name_plural = _("Jadwal Laporan")

    if TYPE_CHECKING:
        def get_frequency_display(self) -> str: ...

    def __str__(self):
        return f"{self.name} ({self.report_slug}, {self.frequency})"

    # Properti daftar email penerima yang sudah dirapikan (trim, buang kosong).
    @property
    def email_list(self) -> list[str]:
        # Pecah berdasarkan koma dan buang spasi/kosong.
        return [email.strip() for email in (self.recipients or "").split(",") if email.strip()]

    # Validasi tambahan: slug laporan harus dikenal dan semua email harus valid.
    def clean(self):
        # Jalankan validasi bawaan Django dulu.
        super().clean()
        # Impor lazy untuk menghindari circular import saat app loading.
        from .services import REPORT_TITLES

        # Tolak slug yang tidak terdaftar di layanan laporan.
        if self.report_slug and self.report_slug not in REPORT_TITLES:
            raise ValidationError({"report_slug": _("Slug laporan tidak dikenal.")})
        # Kumpulkan email yang formatnya tidak valid.
        invalid = []
        for email in self.email_list:
            try:
                # Validasi format email satu per satu.
                validate_email(email)
            except ValidationError:
                invalid.append(email)
        # Bila ada email salah, laporkan semuanya dalam satu error.
        if invalid:
            raise ValidationError(
                {"recipients": _("Email tidak valid: %(emails)s") % {"emails": ", ".join(invalid)}}
            )
