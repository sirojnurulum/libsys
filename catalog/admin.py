from django.contrib import admin

from .models import Authority, BibliographicRecord, Item


# Inline item di halaman admin bibliografi: tiap judul menampilkan daftar item.
class ItemInline(admin.TabularInline):
    model = Item
    # Jangan tampilkan baris kosong tambahan selain item yang sudah ada.
    extra = 0


# Daftarkan model BibliographicRecord ke halaman admin Django.
@admin.register(BibliographicRecord)
class BibliographicRecordAdmin(admin.ModelAdmin):
    # Kolom yang ditampilkan pada daftar catatan bibliografi.
    list_display = ("title", "author", "publication_year", "language", "isbn")
    # Kolom yang dapat dicari di admin.
    search_fields = ("title", "author", "isbn")
    # Sertakan daftar Item di bawah formulir bibliografi.
    inlines = [ItemInline]


# Daftarkan model Item (eksemplar fisik) ke halaman admin Django.
@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    # Kolom ringkasan pada daftar item.
    list_display = ("barcode", "bib", "item_type", "location_code", "status")
    # Filter samping berdasarkan jenis, status, dan kondisi item.
    list_filter = ("item_type", "status", "condition")
    # Pencarian berdasarkan barcode atau judul bibliografi terkait.
    search_fields = ("barcode", "bib__title")


# Daftarkan model Authority (kendali istilah) ke halaman admin Django.
@admin.register(Authority)
class AuthorityAdmin(admin.ModelAdmin):
    # Kolom ringkasan pada daftar authority.
    list_display = ("heading", "heading_type", "source", "see_also")
    # Filter samping berdasarkan jenis heading.
    list_filter = ("heading_type",)
    # Pencarian berdasarkan heading dan sumber.
    search_fields = ("heading", "source")
