# Konfigurasi aplikasi Django untuk app "core".
from django.apps import AppConfig


class CoreConfig(AppConfig):
    # Tipe primary key default untuk model di app ini.
    default_auto_field = "django.db.models.BigAutoField"
    # Nama package aplikasi yang didaftarkan di INSTALLED_APPS.
    name = "core"
