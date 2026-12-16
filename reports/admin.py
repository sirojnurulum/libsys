# Import admin untuk mendaftarkan model jadwal laporan di panel admin Django.
from django.contrib import admin

# Import model jadwal laporan yang akan dikelola.
from .models import ReportSchedule


# Konfigurasi tampilan admin untuk jadwal laporan terjadwal.
@admin.register(ReportSchedule)
class ReportScheduleAdmin(admin.ModelAdmin):
    # Kolom yang ditampilkan di daftar jadwal.
    list_display = (
        "name",
        "report_slug",
        "export_format",
        "frequency",
        "is_active",
        "last_run_at",
    )
    # Filter samping berdasarkan frekuensi, format, dan status aktif.
    list_filter = ("frequency", "export_format", "is_active")
    # Pencarian berdasarkan nama dan slug laporan.
    search_fields = ("name", "report_slug")
