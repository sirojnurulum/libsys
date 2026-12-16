# Registrasi model notifikasi ke panel admin Django.
from django.contrib import admin

from .models import NotificationLog, NotificationTemplate


# Admin log notifikasi: lihat riwayat pengiriman dan statusnya.
@admin.register(NotificationLog)
class NotificationLogAdmin(admin.ModelAdmin):
    list_display = ("kind", "channel", "recipient", "status", "attempts", "created_at")
    list_filter = ("kind", "channel", "status")
    search_fields = ("recipient", "subject", "dedupe_key")


# Admin template notifikasi: ubah subjek/isi email per jenis tanpa deploy ulang.
@admin.register(NotificationTemplate)
class NotificationTemplateAdmin(admin.ModelAdmin):
    list_display = ("kind", "is_active", "updated_at")
    list_filter = ("kind", "is_active")
