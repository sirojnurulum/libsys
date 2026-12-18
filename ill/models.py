# Model data modul Interlibrary Loan (ILL): permintaan pinjam koleksi antar perpustakaan.
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _


# Permintaan ILL untuk satu judul koleksi eksternal (bukan koleksi lokal).
class IllRequest(models.Model):
    # Pilihan status siklus hidup permintaan ILL.
    class Status(models.TextChoices):
        REQUESTED = "requested", _("Diminta")
        SHIPPED = "shipped", _("Dikirim")
        RECEIVED = "received", _("Diterima")
        RETURNED = "returned", _("Dikembalikan")
        CANCELLED = "cancelled", _("Dibatalkan")

    # Anggota yang mengajukan permintaan; dilindungi agar anggota tidak terhapus.
    patron = models.ForeignKey(
        "patrons.Patron", related_name="ill_requests", on_delete=models.PROTECT
    )
    # Judul, penulis, dan ISBN koleksi yang dipinjam dari perpustakaan lain.
    title = models.CharField(max_length=255)
    author = models.CharField(max_length=255, blank=True)
    isbn = models.CharField(max_length=32, blank=True)
    # Nama perpustakaan penyedia (lender) bila sudah diketahui.
    lender_name = models.CharField(max_length=150, blank=True)
    # Status permintaan; default diminta (requested).
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.REQUESTED
    )
    # Waktu permintaan dibuat; bisa diisi eksplisit oleh service untuk pengujian.
    requested_at = models.DateTimeField(default=timezone.now)
    # Waktu pengiriman oleh lender; null bila belum dikirim.
    shipped_at = models.DateTimeField(null=True, blank=True)
    # Waktu koleksi diterima perpustakaan; null bila belum diterima.
    received_at = models.DateTimeField(null=True, blank=True)
    # Tanggal jatuh tempo pengembalian ke lender; null bila belum diterima.
    due_date = models.DateField(null=True, blank=True)
    # Waktu koleksi dikembalikan ke lender; null bila belum dikembalikan.
    returned_at = models.DateTimeField(null=True, blank=True)
    # Catatan tambahan petugas.
    notes = models.TextField(blank=True)
    # Petugas yang membuat permintaan; null bila user dihapus.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_ill_requests",
    )
    # Timestamp dibuat/diubah otomatis.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Permintaan terbaru tampil lebih dulu.
        ordering = ["-created_at", "-id"]
        # due_date hanya boleh terisi bila koleksi sudah diterima (received_at terisi).
        constraints = [
            models.CheckConstraint(
                condition=Q(due_date__isnull=True) | Q(received_at__isnull=False),
                name="ill_due_date_requires_received",
            ),
        ]

    if TYPE_CHECKING:
        def get_status_display(self) -> str: ...

    def __str__(self):
        return f"ILL #{self.pk}: {self.title} ({self.get_status_display()})"
