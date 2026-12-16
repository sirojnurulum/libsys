from django.apps import AppConfig


# Konfigurasi aplikasi Django "digital" (e-book dan jaringan akses perpustakaan).
class DigitalConfig(AppConfig):
    # Tipe kolom primary key default untuk model di app ini.
    default_auto_field = "django.db.models.BigAutoField"
    # Nama app Django; harus sesuai folder package "digital".
    name = "digital"
