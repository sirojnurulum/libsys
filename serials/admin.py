# Pendaftaran model serials ke panel admin Django.
from django.contrib import admin

from .models import SerialIssue, SerialSubscription


# Inline terbitan di halaman admin langganan terbitan.
class SerialIssueInline(admin.TabularInline):
    model = SerialIssue
    # Jangan tampilkan baris kosong tambahan selain baris yang sudah ada.
    extra = 0


@admin.register(SerialSubscription)
class SerialSubscriptionAdmin(admin.ModelAdmin):
    # Kolom ringkasan daftar langganan terbitan.
    list_display = (
        "bib",
        "vendor_name",
        "issn",
        "frequency",
        "start_date",
        "end_date",
        "is_active",
    )
    # Filter berdasarkan frekuensi dan status aktif.
    list_filter = ("frequency", "is_active")
    # Pencarian judul bibliografi, vendor, dan ISSN.
    search_fields = ("bib__title", "vendor_name", "issn")
    # Tampilkan daftar terbitan di bawah formulir langganan.
    inlines = [SerialIssueInline]


@admin.register(SerialIssue)
class SerialIssueAdmin(admin.ModelAdmin):
    # Kolom ringkasan daftar terbitan.
    list_display = (
        "subscription",
        "volume",
        "issue_number",
        "expected_date",
        "received_date",
        "status",
    )
    # Filter status dan tanggal perkiraan.
    list_filter = ("status", "expected_date")
    # Pencarian judul bibliografi, volume, dan nomor terbitan.
    search_fields = ("subscription__bib__title", "volume", "issue_number")
