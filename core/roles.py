from django.contrib.auth.models import Group, Permission
from django.db import models

ROLE_NAMES = ["Admin", "Pustakawan", "Petugas Sirkulasi", "Petugas Kiosk", "Anggota"]


def _permissions_for(role: str) -> list[Permission]:
    if role == "Admin":
        return list(Permission.objects.all())
    if role == "Pustakawan":
        return list(
            Permission.objects.filter(
                models.Q(content_type__app_label="catalog")
                | models.Q(content_type__app_label="digital")
                | models.Q(
                    content_type__app_label="patrons",
                    codename__in=[
                        "add_patron",
                        "change_patron",
                        "view_patron",
                        "can_export_patrons",
                    ],
                )
                | models.Q(content_type__app_label="core", codename="view_auditlog")
                | models.Q(content_type__app_label="kiosk", codename__startswith="view_")
            )
        )
    if role == "Petugas Sirkulasi":
        return list(
            Permission.objects.filter(
                models.Q(content_type__app_label="circulation")
                | models.Q(
                    content_type__app_label="patrons",
                    codename__in=["view_patron", "change_patron"],
                )
                | models.Q(
                    content_type__app_label="catalog",
                    codename__in=["view_bibliographicrecord", "view_item"],
                )
                | models.Q(content_type__app_label="core", codename="view_auditlog")
            )
        )
    if role == "Petugas Kiosk":
        return list(
            Permission.objects.filter(
                models.Q(content_type__app_label="kiosk")
                | models.Q(content_type__app_label="core", codename="view_auditlog")
            )
        )
    return []


def ensure_roles() -> dict[str, Group]:
    groups: dict[str, Group] = {}
    for name in ROLE_NAMES:
        group, _ = Group.objects.get_or_create(name=name)
        group.permissions.set(_permissions_for(name))
        groups[name] = group
    return groups
