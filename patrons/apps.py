from django.apps import AppConfig


class PatronsConfig(AppConfig):
    # Konfigurasi aplikasi Django "patrons": data anggota perpustakaan, restriksi, dan login anggota.
    default_auto_field = "django.db.models.BigAutoField"  # tipe primary key default: BigAutoField
    name = "patrons"  # nama package/app Django
