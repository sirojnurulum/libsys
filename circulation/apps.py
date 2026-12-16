from django.apps import AppConfig


class CirculationConfig(AppConfig):
    # Konfigurasi aplikasi Django "circulation": mengatur sirkulasi pinjam/kembali,
    # reservasi (hold), denda, dan kebijakan pinjam (LoanPolicy).
    default_auto_field = "django.db.models.BigAutoField"  # tipe primary key default: BigAutoField
    name = "circulation"  # nama package/app Django
