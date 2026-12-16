from django.apps import AppConfig


# Konfigurasi aplikasi Django "catalog" (data bibliografi, item, dan stock opname).
class CatalogConfig(AppConfig):
    # Tipe kolom primary key default untuk model di app ini.
    default_auto_field = "django.db.models.BigAutoField"
    # Nama app Django; harus sesuai folder package "catalog".
    name = "catalog"
