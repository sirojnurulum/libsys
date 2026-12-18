import ipaddress
from typing import TYPE_CHECKING

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import RelatedManager


# Validator untuk format CIDR jaringan (mis. 192.168.1.0/24).
def validate_cidr(value: str) -> None:
    try:
        # strict=False mengizinkan host bit terisi pada network address.
        ipaddress.ip_network(value, strict=False)
    except ValueError as exc:
        # Ubah ValueError menjadi ValidationError agar tampil di form/model.
        raise ValidationError(_("Format CIDR tidak valid (contoh: 192.168.1.0/24).")) from exc


# Daftar jaringan IP yang diizinkan mengakses e-book (akses dalam perpustakaan).
class AllowedNetwork(models.Model):
    label = models.CharField(max_length=100)
    # CIDR unik dan divalidasi formatnya.
    cidr = models.CharField(max_length=64, unique=True, validators=[validate_cidr])
    # Hanya jaringan aktif yang dipakai pengecekan akses.
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["cidr"]

    def __str__(self):
        return f"{self.label} ({self.cidr})"


# Aset e-book digital (PDF/EPUB) yang diunggah staf.
class EbookAsset(models.Model):
    # Reverse relation dari peminjaman e-book (dibuat Django, diketik untuk pyright).
    loans: "RelatedManager[EbookLoan]"

    # Kategori koleksi e-book.
    class Category(models.TextChoices):
        GENERAL = "umum", _("Umum")
        REFERENCE = "referensi", _("Referensi")
        JOURNAL = "jurnal_ilmiah", _("Jurnal Ilmiah")
        CHILDREN = "anak", _("Anak")

    # Format berkas yang didukung.
    class Format(models.TextChoices):
        PDF = "pdf", _("PDF")
        EPUB = "epub", "EPUB"

    # Cakupan akses: saat ini hanya boleh dibaca di dalam perpustakaan.
    class AccessScope(models.TextChoices):
        IN_LIBRARY_ONLY = "in_library_only", _("Hanya di dalam perpustakaan")

    # Metadata bibliografi e-book.
    title = models.CharField(max_length=255)
    author = models.CharField(max_length=255, blank=True)
    publisher = models.CharField(max_length=255, blank=True)
    publication_year = models.PositiveSmallIntegerField(null=True, blank=True)
    isbn = models.CharField(max_length=32, blank=True)
    description = models.TextField(blank=True)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.GENERAL)
    format = models.CharField(max_length=10, choices=Format.choices)
    # Lokasi penyimpanan file di storage; file diunggah ke folder "ebooks/".
    file = models.FileField(upload_to="ebooks/")
    # Cakupan akses (default hanya di dalam perpustakaan).
    access_scope = models.CharField(
        max_length=20, choices=AccessScope.choices, default=AccessScope.IN_LIBRARY_ONLY
    )
    # Flag unduh selalu dipaksa False oleh view (tidak bisa diedit lewat form).
    allow_download = models.BooleanField(default=False, editable=False)
    # E-book hanya tampil di katalog publik bila sudah dipublikasikan.
    is_published = models.BooleanField(default=False)
    # Staf pengunggah; diset null jika user dihapus.
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Urutkan berdasarkan judul lalu id.
        ordering = ["title", "id"]

    def __str__(self):
        return self.title


# Lisensi e-book: mengatur kuota salinan paralel dan lama pinjam (fase 2).
class EbookLicense(models.Model):
    # Relasi satu-ke-satu dengan aset e-book; lisensi terhapus bila e-book dihapus.
    ebook = models.OneToOneField(
        EbookAsset, related_name="license", on_delete=models.CASCADE
    )
    # Jumlah salinan paralel yang boleh dipinjam bersamaan (minimal 1).
    concurrent_loans = models.PositiveSmallIntegerField(
        default=1, validators=[MinValueValidator(1)]
    )
    # Lama pinjam dalam hari (minimal 1).
    loan_days = models.PositiveSmallIntegerField(
        default=7, validators=[MinValueValidator(1)]
    )
    # Lisensi bisa dinonaktifkan tanpa menghapus data.
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            # Kuota salinan paralel dan lama pinjam minimal 1.
            models.CheckConstraint(
                condition=models.Q(concurrent_loans__gte=1),
                name="ebook_license_concurrent_loans_gte_1",
            ),
            models.CheckConstraint(
                condition=models.Q(loan_days__gte=1),
                name="ebook_license_loan_days_gte_1",
            ),
        ]

    def __str__(self):
        return f"Lisensi {self.ebook.title}"


# Peminjaman e-book oleh anggota; terbuka bila returned_at masih NULL.
class EbookLoan(models.Model):
    # Kolom FK yang dibuat Django untuk relasi ebook dan patron.
    ebook_id: int
    patron_id: int | None

    # E-book yang dipinjam; protected agar riwayat pinjam tidak hilang.
    ebook = models.ForeignKey(
        EbookAsset, related_name="loans", on_delete=models.PROTECT
    )
    # Anggota peminjam; protected agar riwayat tetap utuh.
    patron = models.ForeignKey(
        "patrons.Patron",
        null=True,
        blank=True,
        related_name="ebook_loans",
        on_delete=models.SET_NULL,
    )
    # Waktu pinjam dan jatuh tempo (UTC di database).
    borrowed_at = models.DateTimeField()
    due_at = models.DateTimeField()
    # NULL berarti pinjaman masih terbuka.
    returned_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-borrowed_at", "-id"]
        constraints = [
            # Satu anggota hanya boleh punya satu pinjaman terbuka per e-book.
            models.UniqueConstraint(
                fields=["ebook", "patron"],
                condition=models.Q(returned_at__isnull=True),
                name="one_open_ebook_loan_per_patron_and_ebook",
            )
        ]

    def __str__(self):
        # Pinjaman anonim (patron NULL) tetap punya label yang aman.
        member = self.patron.member_no if self.patron_id is not None else "Anonim"
        return f"{self.ebook.title} — {member}"
