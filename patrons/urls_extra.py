# Route tambahan app patrons: pembatalan reservasi (hold) oleh anggota.
from django.urls import path

from .views import member_cancel_hold

urlpatterns = [
    # Aksi POST anggota membatalkan reservasi miliknya sendiri.
    path("akun/reservasi/<int:pk>/batalin/", member_cancel_hold, name="member_cancel_hold"),
]
