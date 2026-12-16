# Pendaftaran model ERM (sumber daya elektronik & data penggunaan) ke panel admin Django.
from django.contrib import admin

from .models import ErmResource, EUsageRecord


# Inline data penggunaan di halaman admin sumber daya elektronik.
class EUsageRecordInline(admin.TabularInline):
    model = EUsageRecord
    # Jangan tampilkan baris kosong tambahan selain baris yang sudah ada.
    extra = 0


@admin.register(ErmResource)
class ErmResourceAdmin(admin.ModelAdmin):
    # Kolom ringkasan daftar sumber daya elektronik.
    list_display = ("title", "provider", "resource_type", "license_status", "is_active")
    # Filter jenis, status lisensi, dan status aktif.
    list_filter = ("resource_type", "license_status", "is_active")
    # Pencarian judul, penyedia, dan identifier.
    search_fields = ("title", "provider", "identifier")
    # Tampilkan data penggunaan di bawah formulir sumber daya.
    inlines = [EUsageRecordInline]


@admin.register(EUsageRecord)
class EUsageRecordAdmin(admin.ModelAdmin):
    # Kolom ringkasan daftar data penggunaan.
    list_display = ("resource", "year", "month", "metric", "value")
    # Filter metrik dan periode.
    list_filter = ("metric", "year", "month")
    # Pencarian judul sumber daya.
    search_fields = ("resource__title",)
