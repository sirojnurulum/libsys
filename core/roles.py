# Definisi peran (Group) dan permission-nya untuk staf/anggota.
from django.contrib.auth.models import Group, Permission
from django.db import models

# Nama-nama grup peran yang dikelola sistem.
ROLE_NAMES = ["Admin", "Pustakawan", "Petugas Sirkulasi", "Petugas Kiosk", "Anggota"]


def _permissions_for(role: str) -> list[Permission]:
    """Kembalikan daftar Permission yang menjadi hak sebuah peran."""
    # Admin mendapat seluruh permission yang ada di sistem.
    if role == "Admin":
        return list(Permission.objects.all())
    # Pustakawan: akses penuh catalog & digital, sebagian patrons, view auditlog, view kiosk.
    if role == "Pustakawan":
        return list(
            Permission.objects.filter(
                # Semua permission di app catalog.
                models.Q(content_type__app_label="catalog")
                # Semua permission di app digital.
                | models.Q(content_type__app_label="digital")
                # Sebagian permission patrons: tambah/ubah/lihat patron dan ekspor anggota.
                | models.Q(
                    content_type__app_label="patrons",
                    codename__in=[
                        "add_patron",
                        "change_patron",
                        "view_patron",
                        "can_export_patrons",
                    ],
                )
                # Boleh melihat audit log.
                | models.Q(content_type__app_label="core", codename="view_auditlog")
                # Semua permission kiosk yang berawalan "view_" (hanya baca).
                | models.Q(content_type__app_label="kiosk", codename__startswith="view_")
                # Semua permission di app acquisitions (vendor & pesanan pembelian).
                | models.Q(content_type__app_label__in=["acquisitions", "serials", "reserves", "ill"])
            )
        )
    # Petugas Sirkulasi: akses penuh circulation, sebagian patrons & catalog, view auditlog.
    if role == "Petugas Sirkulasi":
        return list(
            Permission.objects.filter(
                # Semua permission di app circulation.
                models.Q(content_type__app_label="circulation")
                # Patrons: hanya lihat dan ubah data patron.
                | models.Q(
                    content_type__app_label="patrons",
                    codename__in=["view_patron", "change_patron"],
                )
                # Catalog: lihat bibliografi, lihat item, dan izin stocktake.
                | models.Q(
                    content_type__app_label="catalog",
                    codename__in=["view_bibliographicrecord", "view_item", "can_stocktake"],
                )
                # Boleh melihat audit log.
                | models.Q(content_type__app_label="core", codename="view_auditlog")
            )
        )
    # Petugas Kiosk: akses penuh app kiosk dan view auditlog.
    if role == "Petugas Kiosk":
        return list(
            Permission.objects.filter(
                # Semua permission di app kiosk.
                models.Q(content_type__app_label="kiosk")
                # Boleh melihat audit log.
                | models.Q(content_type__app_label="core", codename="view_auditlog")
            )
        )
    # Peran lain (termasuk Anggota): tanpa permission Django khusus.
    return []


def ensure_roles() -> dict[str, Group]:
    """Buat (jika belum ada) dan sinkronkan permission tiap grup peran."""
    groups: dict[str, Group] = {}
    # Loop tiap nama peran untuk dipastikan grupnya ada.
    for name in ROLE_NAMES:
        # Ambil atau buat grup berdasarkan nama.
        group, _ = Group.objects.get_or_create(name=name)
        # Set permission grup persis sesuai daftar peran (menimpa yang lama).
        group.permissions.set(_permissions_for(name))
        # Simpan grup ke hasil map nama -> objek Group.
        groups[name] = group
    # Kembalikan map semua grup peran yang sudah siap.
    return groups
