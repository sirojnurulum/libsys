# Route tambahan modul course reserve: halaman staf & halaman publik.
from django.urls import path

from .views import (
    public_course_reserves,
    staff_course_create,
    staff_course_detail,
    staff_course_edit,
    staff_course_list,
    staff_course_reserve_add,
    staff_course_reserve_remove,
)

urlpatterns = [
    # Halaman publik daftar course reserve aktif.
    path("reserve/", public_course_reserves, name="public_course_reserves"),
    # Daftar mata kuliah staf.
    path("staf/reserve/", staff_course_list, name="staff_course_list"),
    # Form tambah mata kuliah baru.
    path("staf/reserve/baru/", staff_course_create, name="staff_course_create"),
    # Detail mata kuliah beserta eksemplar cadangannya.
    path("staf/reserve/<int:pk>/", staff_course_detail, name="staff_course_detail"),
    # Form ubah mata kuliah.
    path("staf/reserve/<int:pk>/ubah/", staff_course_edit, name="staff_course_edit"),
    # Aksi tambah eksemplar ke daftar cadangan mata kuliah.
    path(
        "staf/reserve/<int:course_pk>/tambah/",
        staff_course_reserve_add,
        name="staff_course_reserve_add",
    ),
    # Aksi hapus eksemplar dari daftar cadangan mata kuliah.
    path(
        "staf/reserve/eksemplar/<int:pk>/hapus/",
        staff_course_reserve_remove,
        name="staff_course_reserve_remove",
    ),
]
