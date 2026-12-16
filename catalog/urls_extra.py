# Route tambahan modul katalog: CRUD katalog staf & sampul publik OPAC.
from django.urls import path

from .views import (
    opac_cover,
    staff_bib_create,
    staff_bib_delete,
    staff_bib_edit,
    staff_item_create,
    staff_item_delete,
    staff_item_edit,
)

urlpatterns = [
    # Sampul bibliografi publik di halaman OPAC.
    path("katalog/<int:pk>/cover/", opac_cover, name="opac_cover"),
    # CRUD catatan bibliografi oleh staf.
    path("staf/katalog/baru/", staff_bib_create, name="staff_bib_create"),
    path("staf/katalog/<int:pk>/ubah/", staff_bib_edit, name="staff_bib_edit"),
    path("staf/katalog/<int:pk>/hapus/", staff_bib_delete, name="staff_bib_delete"),
    # CRUD eksemplar fisik (Item) oleh staf.
    path(
        "staf/katalog/<int:pk>/eksemplar/baru/",
        staff_item_create,
        name="staff_item_create",
    ),
    path(
        "staf/katalog/eksemplar/<int:pk>/ubah/",
        staff_item_edit,
        name="staff_item_edit",
    ),
    path(
        "staf/katalog/eksemplar/<int:pk>/hapus/",
        staff_item_delete,
        name="staff_item_delete",
    ),
]
