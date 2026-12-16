from django.urls import path

from .views import (
    staff_add_manual_fine,
    staff_holiday_delete,
    staff_holiday_list,
)

# Route tambahan modul sirkulasi: denda manual anggota dan kalender hari libur.
urlpatterns = [
    path(
        "staf/anggota/<str:member_no>/denda/tambah/",
        staff_add_manual_fine,
        name="staff_add_manual_fine",
    ),
    path("staf/hari-libur/", staff_holiday_list, name="staff_holiday_list"),
    path("staf/hari-libur/<int:pk>/hapus/", staff_holiday_delete, name="staff_holiday_delete"),
]
