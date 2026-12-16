import ipaddress

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


def validate_cidr(value: str) -> None:
    try:
        ipaddress.ip_network(value, strict=False)
    except ValueError as exc:
        raise ValidationError("Format CIDR tidak valid (contoh: 192.168.1.0/24).") from exc


class AllowedNetwork(models.Model):
    label = models.CharField(max_length=100)
    cidr = models.CharField(max_length=64, unique=True, validators=[validate_cidr])
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["cidr"]

    def __str__(self):
        return f"{self.label} ({self.cidr})"


class EbookAsset(models.Model):
    class Category(models.TextChoices):
        GENERAL = "umum", "Umum"
        REFERENCE = "referensi", "Referensi"
        JOURNAL = "jurnal_ilmiah", "Jurnal Ilmiah"
        CHILDREN = "anak", "Anak"

    class Format(models.TextChoices):
        PDF = "pdf", "PDF"
        EPUB = "epub", "EPUB"

    class AccessScope(models.TextChoices):
        IN_LIBRARY_ONLY = "in_library_only", "Hanya di dalam perpustakaan"

    title = models.CharField(max_length=255)
    author = models.CharField(max_length=255, blank=True)
    publisher = models.CharField(max_length=255, blank=True)
    publication_year = models.PositiveSmallIntegerField(null=True, blank=True)
    isbn = models.CharField(max_length=32, blank=True)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.GENERAL)
    format = models.CharField(max_length=10, choices=Format.choices)
    file = models.FileField(upload_to="ebooks/")
    access_scope = models.CharField(
        max_length=20, choices=AccessScope.choices, default=AccessScope.IN_LIBRARY_ONLY
    )
    allow_download = models.BooleanField(default=False, editable=False)
    is_published = models.BooleanField(default=False)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title", "id"]

    def __str__(self):
        return self.title
