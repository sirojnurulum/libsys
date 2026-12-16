# Rute tambahan app ill: daftar, pengajuan, detail, dan aksi transisi status ILL.
from django.urls import path

from .views import (
    staff_ill_cancel,
    staff_ill_create,
    staff_ill_detail,
    staff_ill_list,
    staff_ill_receive,
    staff_ill_return,
    staff_ill_ship,
)

urlpatterns = [
    # Daftar & filter permintaan ILL.
    path("staf/ill/", staff_ill_list, name="staff_ill_list"),
    path("staf/ill/baru/", staff_ill_create, name="staff_ill_create"),
    path("staf/ill/<int:pk>/", staff_ill_detail, name="staff_ill_detail"),
    # Aksi transisi status permintaan ILL (POST saja).
    path("staf/ill/<int:pk>/kirim/", staff_ill_ship, name="staff_ill_ship"),
    path("staf/ill/<int:pk>/terima/", staff_ill_receive, name="staff_ill_receive"),
    path("staf/ill/<int:pk>/kembalikan/", staff_ill_return, name="staff_ill_return"),
    path("staf/ill/<int:pk>/batal/", staff_ill_cancel, name="staff_ill_cancel"),
]
