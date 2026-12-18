# Model data inti modul akuisisi: vendor, pesanan pembelian, dan baris pesanan.
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import RelatedManager


# Vendor mitra pengadaan koleksi (toko buku, distributor, dsb).
class Vendor(models.Model):
    # Identitas utama vendor.
    name = models.CharField(max_length=150)
    # Narahubung (person in charge) dari pihak vendor.
    contact_person = models.CharField(max_length=150, blank=True)
    # Kontak email dan telepon vendor (boleh kosong).
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=50, blank=True)
    # Alamat lengkap vendor.
    address = models.TextField(blank=True)
    # Penanda vendor masih aktif bekerja sama.
    is_active = models.BooleanField(default=True)
    # Timestamp dibuat/diubah otomatis.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Urutkan berdasarkan nama lalu id agar tampilan daftar stabil.
        ordering = ["name", "id"]

    def __str__(self):
        return self.name


# Pesanan pembelian (purchase order) koleksi kepada satu vendor.
class PurchaseOrder(models.Model):
    # Reverse relation dari baris pesanan (dibuat Django, diketik untuk pyright).
    lines: "RelatedManager[PurchaseOrderLine]"

    # Pilihan status siklus hidup pesanan pembelian.
    class Status(models.TextChoices):
        DRAFT = "draft", _("Draf")
        ORDERED = "ordered", _("Dipesan")
        RECEIVED = "received", _("Diterima")
        CANCELLED = "cancelled", _("Dibatalkan")

    # Vendor tujuan pesanan; dilindungi agar vendor yang punya pesanan tidak terhapus.
    vendor = models.ForeignKey(Vendor, related_name="purchase_orders", on_delete=models.PROTECT)
    # Nomor pesanan unik untuk identifikasi dokumen pengadaan.
    number = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    # Tanggal pesanan dibuat; default tanggal lokal hari ini.
    order_date = models.DateField(default=timezone.localdate)
    # Perkiraan tanggal barang tiba (opsional).
    expected_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True)
    # Petugas yang membuat, memesan, dan menerima pesanan; null bila user dihapus.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_purchase_orders",
    )
    ordered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="ordered_purchase_orders",
    )
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="received_purchase_orders",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Pesanan terbaru tampil lebih dulu.
        ordering = ["-created_at", "-id"]

    @property
    def total_cents(self) -> int:
        # Total nilai pesanan dalam sen = jumlah total seluruh baris.
        return sum(line.line_total_cents for line in self.lines.all())

    def __str__(self):
        return self.number


# Satu baris judul dalam pesanan pembelian (jumlah, harga satuan, dan jumlah diterima).
class PurchaseOrderLine(models.Model):
    # Kolom FK yang dibuat Django untuk relasi order dan bibliografi.
    order_id: int
    bib_id: int | None

    # Pesanan induk; baris ikut terhapus bila pesanan dihapus.
    order = models.ForeignKey(PurchaseOrder, related_name="lines", on_delete=models.CASCADE)
    # Bibliografi katalog terkait (opsional); diset null bila bibliografi dihapus.
    bib = models.ForeignKey(
        "catalog.BibliographicRecord",
        null=True,
        blank=True,
        related_name="purchase_order_lines",
        on_delete=models.SET_NULL,
    )
    # Judul dan ISBN diisi manual saat memesan (sebelum bibliografi pasti ada).
    title = models.CharField(max_length=255)
    isbn = models.CharField(max_length=32, blank=True)
    # Jumlah eksemplar yang dipesan minimal 1.
    quantity = models.PositiveIntegerField(default=1)
    # Harga satuan dalam sen (0 berarti gratis; tidak boleh negatif).
    unit_price_cents = models.PositiveIntegerField(default=0)
    # Jumlah eksemplar yang sudah diterima; dibatasi 0..quantity.
    received_quantity = models.PositiveIntegerField(default=0)

    class Meta:
        # Urutkan baris sesuai urutan input.
        ordering = ["id"]
        # Batasan database untuk keamanan data jumlah, harga, dan penerimaan.
        constraints = [
            models.CheckConstraint(
                condition=Q(quantity__gte=1), name="po_line_quantity_gte_1"
            ),
            models.CheckConstraint(
                condition=Q(unit_price_cents__gte=0), name="po_line_unit_price_gte_0"
            ),
            models.CheckConstraint(
                condition=Q(received_quantity__gte=0), name="po_line_received_gte_0"
            ),
            models.CheckConstraint(
                condition=Q(received_quantity__lte=F("quantity")),
                name="po_line_received_lte_quantity",
            ),
        ]

    @property
    def line_total_cents(self) -> int:
        # Subtotal baris = jumlah dikali harga satuan (satuan sen).
        return self.quantity * self.unit_price_cents

    def __str__(self):
        return f"{self.order.number}: {self.title}"
