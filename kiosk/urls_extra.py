# Rute tambahan modul kiosk (digabung di libsys/urls.py).
from django.urls import path

# Import view antrean booking anggota dan pembatalan oleh staf.
from .views import (
    member_waitlist_cancel,
    member_waitlist_create,
    staff_kiosk_cancel_waitlist,
)

# Daftar rute tambahan kiosk: antrean booking anggota dan pembatalan staf.
urlpatterns = [
    # Anggota masuk antrean booking untuk slot yang sudah penuh.
    path(
        "akun/booking/antrean/",
        member_waitlist_create,
        name="member_waitlist_create",
    ),
    # Anggota membatalkan entri antrean booking miliknya sendiri.
    path(
        "akun/booking/antrean/<int:pk>/batalin/",
        member_waitlist_cancel,
        name="member_waitlist_cancel",
    ),
    # Petugas membatalkan entri antrean booking mana pun.
    path(
        "staf/kiosk/booking/antrean/<int:pk>/batal/",
        staff_kiosk_cancel_waitlist,
        name="staff_kiosk_cancel_waitlist",
    ),
]
