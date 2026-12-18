# Model data modul course reserve: mata kuliah dan eksemplar yang dicadangkan.
from typing import TYPE_CHECKING

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import RelatedManager


# Mata kuliah yang memiliki daftar cadangan eksemplar (course reserve).
class Course(models.Model):
    # Reverse relation dari entri cadangan (dibuat Django, diketik untuk pyright).
    reserves: "RelatedManager[CourseReserve]"

    # Kode mata kuliah unik untuk identifikasi (mis. "IF101").
    code = models.CharField(
        max_length=32,
        unique=True,
        # Pesan validasi unik dalam Bahasa Indonesia untuk form staf.
        error_messages={"unique": _("Kode mata kuliah sudah dipakai.")},
    )
    # Nama lengkap mata kuliah.
    name = models.CharField(max_length=150)
    # Nama dosen pengampu (opsional).
    instructor = models.CharField(max_length=150, blank=True)
    # Program studi/jurusan pemilik mata kuliah (opsional).
    department = models.CharField(max_length=150, blank=True)
    # Semester berjalan (opsional, mis. "Ganjil 2026").
    semester = models.CharField(max_length=50, blank=True)
    # Penanda mata kuliah masih aktif memakai layanan cadangan.
    is_active = models.BooleanField(default=True)
    # Timestamp dibuat/diubah otomatis.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Urutkan berdasarkan nama lalu id agar tampilan daftar stabil.
        ordering = ["name", "id"]

    def __str__(self):
        return f"{self.code} — {self.name}"


# Satu eksemplar fisik yang ditempatkan pada cadangan untuk sebuah mata kuliah.
class CourseReserve(models.Model):
    # Kolom FK yang dibuat Django untuk relasi course dan item.
    course_id: int
    item_id: int

    # Mata kuliah pemilik entri cadangan; ikut terhapus bila mata kuliah dihapus.
    course = models.ForeignKey(Course, related_name="reserves", on_delete=models.CASCADE)
    # Eksemplar katalog yang dicadangkan; dilindungi agar tidak terhapus selama tercadang.
    item = models.ForeignKey(
        "catalog.Item", related_name="course_reserves", on_delete=models.PROTECT
    )
    # Lama pinjam khusus cadangan (hari); minimal 1.
    loan_days = models.PositiveSmallIntegerField(
        default=2, validators=[MinValueValidator(1)]
    )
    # Catatan tambahan petugas (opsional).
    notes = models.TextField(blank=True)
    # Penanda entri cadangan masih berlaku.
    is_active = models.BooleanField(default=True)
    # Petugas yang menambahkan entri; null bila user dihapus.
    added_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="added_course_reserves",
    )
    # Timestamp dibuat/diubah otomatis.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Urutkan berdasarkan urutan input agar tampilan stabil.
        ordering = ["id"]
        # Batasan database: satu eksemplar hanya sekali per mata kuliah; loan_days >= 1.
        constraints = [
            models.UniqueConstraint(
                fields=["course", "item"], name="unique_course_reserve_item"
            ),
            models.CheckConstraint(
                condition=models.Q(loan_days__gte=1),
                name="course_reserve_loan_days_gte_1",
            ),
        ]

    def __str__(self):
        return f"{self.course.code}: {self.item.barcode}"
