# Pendaftaran model akuisisi ke panel admin Django.
from django.contrib import admin

from .models import PurchaseOrder, PurchaseOrderLine, Vendor


# Inline baris pesanan di halaman admin pesanan pembelian.
class PurchaseOrderLineInline(admin.TabularInline):
    model = PurchaseOrderLine
    # Jangan tampilkan baris kosong tambahan selain baris yang sudah ada.
    extra = 0


@admin.register(Vendor)
class VendorAdmin(admin.ModelAdmin):
    # Kolom ringkasan daftar vendor.
    list_display = ("name", "contact_person", "email", "phone", "is_active")
    # Filter berdasarkan status aktif.
    list_filter = ("is_active",)
    # Pencarian nama, narahubung, dan email.
    search_fields = ("name", "contact_person", "email")


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(admin.ModelAdmin):
    # Kolom ringkasan daftar pesanan pembelian.
    list_display = ("number", "vendor", "status", "order_date", "expected_date")
    # Filter status dan tanggal pesan.
    list_filter = ("status", "order_date")
    # Pencarian nomor pesanan dan nama vendor.
    search_fields = ("number", "vendor__name")
    # Tampilkan baris pesanan di bawah formulir pesanan.
    inlines = [PurchaseOrderLineInline]
