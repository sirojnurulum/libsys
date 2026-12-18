# Model data modul serials: langganan terbitan berkala dan daftar terbitannya.
from datetime import timedelta
from typing import TYPE_CHECKING

from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import RelatedManager


# Langganan satu judul terbitan berkala (jurnal, majalah, surat kabar) dari vendor.
class SerialSubscription(models.Model):
    # Kolom FK dan reverse relation yang dibuat Django (diketik untuk pyright).
    bib_id: int
    issues: "RelatedManager[SerialIssue]"

    # Pilihan frekuensi terbit langganan.
    class Frequency(models.TextChoices):
        MONTHLY = "monthly", _("Bulanan")
        QUARTERLY = "quarterly", _("Triwulanan")
        WEEKLY = "weekly", _("Mingguan")
        IRREGULAR = "irregular", _("Tidak teratur")

    # Bibliografi katalog yang dilanggan; dilindungi agar tidak terhapus selama ada langganan.
    bib = models.ForeignKey(
        "catalog.BibliographicRecord",
        related_name="serial_subscriptions",
        on_delete=models.PROTECT,
    )
    # Nama vendor/agen penyedia terbitan (boleh kosong).
    vendor_name = models.CharField(max_length=200, blank=True)
    # ISSN terbitan (boleh kosong, diisi manual sesuai data vendor).
    issn = models.CharField(max_length=32, blank=True)
    # Frekuensi terbit yang menentukan ritme penagihan terbitan.
    frequency = models.CharField(
        max_length=20, choices=Frequency.choices, default=Frequency.MONTHLY
    )
    # Tanggal mulai berlangganan.
    start_date = models.DateField()
    # Tanggal akhir langganan; null berarti berjalan tanpa batas akhir.
    end_date = models.DateField(null=True, blank=True)
    # Jumlah hari setelah tanggal perkiraan sebelum terbitan dianggap terlambat (klaim).
    claim_after_days = models.PositiveSmallIntegerField(default=7)
    # Penanda langganan masih aktif.
    is_active = models.BooleanField(default=True)
    # Catatan tambahan langganan.
    notes = models.TextField(blank=True)
    # Timestamp dibuat/diubah otomatis.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Langganan terbaru tampil lebih dulu.
        ordering = ["-created_at", "-id"]
        # Batasan database: tanggal akhir boleh kosong, tetapi bila diisi tidak boleh
        # mendahului tanggal mulai.
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__isnull=True) | Q(end_date__gte=F("start_date")),
                name="serial_subscription_end_gte_start",
            )
        ]

    def __str__(self):
        return f"{self.bib.title} ({self.start_date})"


# Satu terbitan (issue) dari sebuah langganan terbitan berkala.
class SerialIssue(models.Model):
    # Kolom FK yang dibuat Django untuk relasi subscription.
    subscription_id: int

    # Pilihan status siklus hidup terbitan.
    class Status(models.TextChoices):
        EXPECTED = "expected", "Diharapkan"
        CLAIMED = "claimed", "Diklaim"
        RECEIVED = "received", _("Diterima")
        SKIPPED = "skipped", "Dilewati"

    # Langganan induk; terbitan ikut terhapus bila langganan dihapus.
    subscription = models.ForeignKey(
        SerialSubscription, related_name="issues", on_delete=models.CASCADE
    )
    # Volume dan nomor terbitan (boleh kosong, mis. terbitan tanpa volume).
    volume = models.CharField(max_length=50, blank=True)
    issue_number = models.CharField(max_length=50, blank=True)
    # Tanggal perkiraan terbit.
    expected_date = models.DateField()
    # Tanggal terbitan benar-benar diterima (null selama belum diterima).
    received_date = models.DateField(null=True, blank=True)
    # Waktu terbitan diterima (timestamp lengkap untuk audit/riwayat).
    received_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.EXPECTED)
    # Waktu klaim terakhir dikirim/dicatat (null bila belum pernah diklaim).
    claimed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    # Timestamp dibuat/diubah otomatis.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Urutkan terbitan berdasarkan tanggal perkiraan lalu id.
        ordering = ["expected_date", "id"]
        # Satu volume + nomor terbitan hanya boleh tercatat sekali per langganan.
        constraints = [
            models.UniqueConstraint(
                fields=["subscription", "volume", "issue_number"],
                name="serial_issue_unique_volume_number",
            )
        ]

    def __str__(self):
        return f"{self.subscription.bib.title} {self.volume}/{self.issue_number}".strip()

    def is_overdue(self, today=None) -> bool:
        # Terbitan dianggap terlambat bila masih expected dan melewati batas klaim.
        today = today or timezone.localdate()
        deadline = self.expected_date + timedelta(days=self.subscription.claim_after_days)
        return self.status == self.Status.EXPECTED and deadline < today
