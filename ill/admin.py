# Pendaftaran model ILL ke panel admin Django.
from django.contrib import admin

from .models import IllRequest


@admin.register(IllRequest)
class IllRequestAdmin(admin.ModelAdmin):
    # Kolom ringkasan daftar permintaan ILL.
    list_display = ("id", "title", "patron", "status", "requested_at", "due_date")
    # Filter status permintaan dan tanggal jatuh tempo.
    list_filter = ("status", "requested_at", "due_date")
    # Pencarian judul, penulis, ISBN, lender, dan identitas anggota.
    search_fields = (
        "title",
        "author",
        "isbn",
        "lender_name",
        "patron__member_no",
        "patron__full_name",
    )
