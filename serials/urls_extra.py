# Rute tambahan app serials: langganan terbitan, terbitan, dan aksi klaim.
from django.urls import path

from .views import (
    staff_serial_claim_all,
    staff_serial_create,
    staff_serial_detail,
    staff_serial_edit,
    staff_serial_issue_add,
    staff_serial_issue_receive,
    staff_serial_issue_skip,
    staff_serial_list,
)

urlpatterns = [
    # Daftar dan kelola langganan terbitan berkala.
    path("staf/serials/", staff_serial_list, name="staff_serial_list"),
    path("staf/serials/tambah/", staff_serial_create, name="staff_serial_create"),
    path("staf/serials/klaim/", staff_serial_claim_all, name="staff_serial_claim_all"),
    path("staf/serials/<int:pk>/", staff_serial_detail, name="staff_serial_detail"),
    path("staf/serials/<int:pk>/ubah/", staff_serial_edit, name="staff_serial_edit"),
    # Terbitan pada sebuah langganan dan aksi siklus hidupnya.
    path(
        "staf/serials/<int:pk>/terbitan/tambah/",
        staff_serial_issue_add,
        name="staff_serial_issue_add",
    ),
    path(
        "staf/serials/terbitan/<int:issue_pk>/terima/",
        staff_serial_issue_receive,
        name="staff_serial_issue_receive",
    ),
    path(
        "staf/serials/terbitan/<int:issue_pk>/lewati/",
        staff_serial_issue_skip,
        name="staff_serial_issue_skip",
    ),
]
