# Model data ERM (Electronic Resource Management): sumber daya elektronik dan data penggunaan.
from typing import TYPE_CHECKING

from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import RelatedManager

# Lama (hari) sebelum tanggal akhir lisensi dianggap akan berakhir.
EXPIRING_WINDOW_DAYS = 30


# Sumber daya elektronik berlangganan (e-book, database, e-journal, situs web).
class ErmResource(models.Model):
    # Reverse relation dari data penggunaan (dibuat Django, diketik untuk pyright).
    usage_records: "RelatedManager[EUsageRecord]"

    # Jenis sumber daya elektronik yang dikelola.
    class ResourceType(models.TextChoices):
        E_BOOK = "e_book", "E-Book"
        DATABASE = "database", "Database"
        E_JOURNAL = "e_journal", "E-Journal"
        WEBSITE = "website", _("Situs Web")

    # Status lisensi yang tercatat pada data sumber daya.
    class LicenseStatus(models.TextChoices):
        ACTIVE = "active", _("Aktif")
        EXPIRING = "expiring", _("Akan Berakhir")
        EXPIRED = "expired", _("Kedaluwarsa")
        CANCELLED = "cancelled", _("Dibatalkan")

    # Label Bahasa Indonesia untuk status lisensi turunan (license_state).
    STATE_LABELS = {
        "active": _("Aktif"),
        "expiring": _("Akan Berakhir"),
        "expired": _("Kedaluwarsa"),
        "cancelled": _("Dibatalkan"),
    }

    # Identitas sumber daya: judul, penyedia, jenis, dan nomor identitas (ISSN/ISBN/URL).
    title = models.CharField(max_length=255)
    provider = models.CharField(max_length=255, blank=True)
    resource_type = models.CharField(max_length=20, choices=ResourceType.choices)
    identifier = models.CharField(max_length=100, blank=True)
    # URL akses sumber daya (opsional).
    access_url = models.URLField(max_length=500, blank=True)
    # Cakupan tahun koleksi (opsional); bila keduanya diisi akhir >= mulai.
    coverage_start_year = models.PositiveSmallIntegerField(null=True, blank=True)
    coverage_end_year = models.PositiveSmallIntegerField(null=True, blank=True)
    # Informasi lisensi: nama, rentang tanggal, dan status.
    license_name = models.CharField(max_length=255, blank=True)
    license_start_date = models.DateField(null=True, blank=True)
    license_end_date = models.DateField(null=True, blank=True)
    license_status = models.CharField(
        max_length=20, choices=LicenseStatus.choices, default=LicenseStatus.ACTIVE
    )
    # Biaya langganan tahunan dalam sen (tidak boleh negatif).
    annual_cost_cents = models.PositiveIntegerField(default=0)
    notes = models.TextField(blank=True)
    # Penanda sumber daya masih ditampilkan/dikelola.
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Urutkan berdasarkan judul lalu id agar daftar stabil.
        ordering = ["title", "id"]
        constraints = [
            # Tahun akhir cakupan null atau tidak mendahului tahun mulai.
            models.CheckConstraint(
                condition=(
                    Q(coverage_start_year__isnull=True)
                    | Q(coverage_end_year__isnull=True)
                    | Q(coverage_end_year__gte=F("coverage_start_year"))
                ),
                name="erm_resource_coverage_year_order",
            ),
            # Tanggal akhir lisensi null atau tidak mendahului tanggal mulai.
            models.CheckConstraint(
                condition=(
                    Q(license_start_date__isnull=True)
                    | Q(license_end_date__isnull=True)
                    | Q(license_end_date__gte=F("license_start_date"))
                ),
                name="erm_resource_license_date_order",
            ),
        ]

    def license_state(self, today=None) -> str:
        """Hitung status lisensi efektif: cancelled, expired, expiring, atau status tersimpan."""
        # Lisensi yang dibatalkan tetap dianggap cancelled.
        if self.license_status == self.LicenseStatus.CANCELLED:
            return self.LicenseStatus.CANCELLED
        if today is None:
            today = timezone.localdate()
        if self.license_end_date is not None:
            # Tanggal akhir sudah lewat -> kedaluwarsa.
            if self.license_end_date < today:
                return self.LicenseStatus.EXPIRED
            # Dalam jendela 30 hari ke depan -> akan berakhir.
            if (self.license_end_date - today).days <= EXPIRING_WINDOW_DAYS:
                return self.LicenseStatus.EXPIRING
        # Di luar kondisi di atas -> pakai status yang tersimpan.
        return self.license_status

    @property
    def license_state_display(self) -> str:
        # Label Bahasa Indonesia untuk status lisensi efektif saat ini.
        state = self.license_state()
        return str(self.STATE_LABELS.get(state, state))

    def __str__(self):
        return self.title


# Data penggunaan (eUsage) bulanan per metrik untuk satu sumber daya elektronik.
class EUsageRecord(models.Model):
    # Metrik penggunaan yang dicatat.
    class Metric(models.TextChoices):
        SEARCHES = "searches", "Pencarian"
        FULL_TEXT_DOWNLOADS = "full_text_downloads", _("Unduhan Teks Lengkap")
        RECORD_VIEWS = "record_views", _("Tampilan Rekaman")

    # Sumber daya induk; data penggunaan ikut terhapus bila resource dihapus.
    resource = models.ForeignKey(
        ErmResource, related_name="usage_records", on_delete=models.CASCADE
    )
    # Periode laporan: tahun (>= 2000) dan bulan (1..12).
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    metric = models.CharField(max_length=30, choices=Metric.choices)
    # Jumlah penggunaan pada periode tersebut (tidak boleh negatif).
    value = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Periode terbaru tampil lebih dulu.
        ordering = ["-year", "-month", "metric", "id"]
        constraints = [
            models.CheckConstraint(condition=Q(year__gte=2000), name="erm_usage_year_gte_2000"),
            models.CheckConstraint(
                condition=Q(month__gte=1) & Q(month__lte=12),
                name="erm_usage_month_1_12",
            ),
            # Satu resource hanya punya satu baris per periode & metrik.
            models.UniqueConstraint(
                fields=["resource", "year", "month", "metric"],
                name="erm_usage_unique_resource_period_metric",
            ),
        ]

    def __str__(self):
        return f"{self.resource.title} {self.year}-{self.month:02d} {self.metric}"
