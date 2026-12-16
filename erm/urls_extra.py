# Rute tambahan app ERM: sumber daya elektronik staf, data penggunaan, dan daftar publik.
from django.urls import path

from .views import (
    public_erm_resources,
    staff_erm_create,
    staff_erm_delete,
    staff_erm_detail,
    staff_erm_edit,
    staff_erm_list,
    staff_erm_usage_add,
)

urlpatterns = [
    # Halaman publik daftar sumber daya elektronik aktif.
    path("erm/", public_erm_resources, name="public_erm_resources"),
    # Daftar dan kelola sumber daya ERM (staf).
    path("staf/erm/", staff_erm_list, name="staff_erm_list"),
    path("staf/erm/tambah/", staff_erm_create, name="staff_erm_create"),
    path("staf/erm/<int:pk>/", staff_erm_detail, name="staff_erm_detail"),
    path("staf/erm/<int:pk>/ubah/", staff_erm_edit, name="staff_erm_edit"),
    path("staf/erm/<int:pk>/hapus/", staff_erm_delete, name="staff_erm_delete"),
    # Tambah data penggunaan bulanan pada sumber daya.
    path(
        "staf/erm/<int:pk>/penggunaan/tambah/",
        staff_erm_usage_add,
        name="staff_erm_usage_add",
    ),
]
