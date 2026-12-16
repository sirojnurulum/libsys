# Rute tambahan app acquisitions: vendor, pesanan pembelian, baris, dan aksi status.
from django.urls import path

from .views import (
    staff_po_cancel,
    staff_po_create,
    staff_po_detail,
    staff_po_edit,
    staff_po_line_add,
    staff_po_line_remove,
    staff_po_list,
    staff_po_order,
    staff_po_receive,
    staff_vendor_create,
    staff_vendor_edit,
    staff_vendor_list,
)

urlpatterns = [
    # Kelola vendor pengadaan.
    path("staf/akuisisi/vendor/", staff_vendor_list, name="staff_vendor_list"),
    path("staf/akuisisi/vendor/tambah/", staff_vendor_create, name="staff_vendor_create"),
    path("staf/akuisisi/vendor/<int:pk>/ubah/", staff_vendor_edit, name="staff_vendor_edit"),
    # Pesanan pembelian dan barisnya.
    path("staf/akuisisi/pesanan/", staff_po_list, name="staff_po_list"),
    path("staf/akuisisi/pesanan/tambah/", staff_po_create, name="staff_po_create"),
    path("staf/akuisisi/pesanan/<int:pk>/", staff_po_detail, name="staff_po_detail"),
    path("staf/akuisisi/pesanan/<int:pk>/ubah/", staff_po_edit, name="staff_po_edit"),
    path(
        "staf/akuisisi/pesanan/<int:pk>/baris/tambah/",
        staff_po_line_add,
        name="staff_po_line_add",
    ),
    path(
        "staf/akuisisi/pesanan/baris/<int:line_pk>/hapus/",
        staff_po_line_remove,
        name="staff_po_line_remove",
    ),
    # Aksi transisi status pesanan.
    path("staf/akuisisi/pesanan/<int:pk>/pesan/", staff_po_order, name="staff_po_order"),
    path("staf/akuisisi/pesanan/<int:pk>/terima/", staff_po_receive, name="staff_po_receive"),
    path("staf/akuisisi/pesanan/<int:pk>/batal/", staff_po_cancel, name="staff_po_cancel"),
]
