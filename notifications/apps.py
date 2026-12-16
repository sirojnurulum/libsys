# Import AppConfig untuk registrasi aplikasi Django.
from django.apps import AppConfig


class NotificationsConfig(AppConfig):
    # Tipe kolom primary key default untuk model aplikasi ini.
    default_auto_field = "django.db.models.BigAutoField"
    # Nama modul aplikasi yang dirujuk di INSTALLED_APPS.
    name = "notifications"
