from django.contrib import admin

from .models import BibliographicRecord, Item


class ItemInline(admin.TabularInline):
    model = Item
    extra = 0


@admin.register(BibliographicRecord)
class BibliographicRecordAdmin(admin.ModelAdmin):
    list_display = ("title", "author", "publication_year", "language", "isbn")
    search_fields = ("title", "author", "isbn")
    inlines = [ItemInline]


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = ("barcode", "bib", "item_type", "location_code", "status")
    list_filter = ("item_type", "status", "condition")
    search_fields = ("barcode", "bib__title")
