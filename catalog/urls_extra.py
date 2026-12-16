# Route tambahan modul katalog: CRUD katalog staf & sampul publik OPAC.
from django.urls import path

from .views import (
    opac_cover,
    staff_authority_create,
    staff_authority_delete,
    staff_authority_edit,
    staff_authority_list,
    staff_bib_create,
    staff_bib_delete,
    staff_bib_edit,
    staff_isbn_import,
    staff_item_create,
    staff_item_delete,
    staff_item_edit,
    staff_marc_export,
    staff_marc_import,
)

urlpatterns = [
    # Sampul bibliografi publik di halaman OPAC.
    path("katalog/<int:pk>/cover/", opac_cover, name="opac_cover"),
    # Impor katalog otomatis dari ISBN (Open Library / Google Books).
    path("staf/katalog/impor-isbn/", staff_isbn_import, name="staff_isbn_import"),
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
    # Impor & ekspor katalog format MARC21.
    path("staf/katalog/marc/impor/", staff_marc_import, name="staff_marc_import"),
    path("staf/katalog/marc/ekspor/", staff_marc_export, name="staff_marc_export"),
    # CRUD kendali authority (heading nama/subjek).
    path("staf/katalog/authority/", staff_authority_list, name="staff_authority_list"),
    path(
        "staf/katalog/authority/baru/",
        staff_authority_create,
        name="staff_authority_create",
    ),
    path(
        "staf/katalog/authority/<int:pk>/ubah/",
        staff_authority_edit,
        name="staff_authority_edit",
    ),
    path(
        "staf/katalog/authority/<int:pk>/hapus/",
        staff_authority_delete,
        name="staff_authority_delete",
    ),
]
