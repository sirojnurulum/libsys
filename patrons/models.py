from typing import TYPE_CHECKING

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import RelatedManager


class Patron(models.Model):
    # Reverse relation dari restriksi anggota (dibuat Django, diketik untuk pyright).
    restrictions: "RelatedManager[PatronRestriction]"

    # Data anggota perpustakaan. Terhubung 1-1 dengan akun User Django untuk login anggota.
    class Category(models.TextChoices):
        GENERAL = "general", _("Umum")  # anggota umum
        STUDENT = "student", _("Pelajar/Mahasiswa")  # anggota pelajar/mahasiswa
        TEACHER = "teacher", _("Guru/Dosen")  # anggota guru/dosen

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="patron"
    )  # akun login anggota; user tidak bisa dihapus selama masih punya Patron
    member_no = models.CharField(max_length=32, unique=True)  # nomor anggota (unik), juga dipakai sebagai username
    full_name = models.CharField(max_length=255)  # nama lengkap anggota
    email = models.EmailField()  # email anggota
    phone = models.CharField(max_length=32, blank=True)  # telepon anggota (boleh kosong)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.GENERAL)  # kategori anggota
    is_active = models.BooleanField(default=True)  # status aktif akun anggota
    membership_expires_at = models.DateField()  # tanggal berakhir masa berlaku keanggotaan
    history_retention_opt_in = models.BooleanField(default=False)  # true = anggota setuju riwayat pinjam pribadinya disimpan (jika false, pinjaman dianonimkan saat kembali)
    created_at = models.DateTimeField(auto_now_add=True)  # waktu data dibuat
    updated_at = models.DateTimeField(auto_now=True)  # waktu terakhir diubah

    class Meta:
        permissions = [
            # Permission khusus untuk ekspor data anggota (Excel)
            ("can_export_patrons", "Can export patron data"),
        ]

    if TYPE_CHECKING:
        def get_category_display(self) -> str: ...

    def __str__(self):
        return f"{self.member_no} — {self.full_name}"

    def has_active_restriction(self, on) -> bool:
        # Cek apakah anggota punya restriksi aktif pada tanggal 'on':
        # belum dicabut (revoked_at NULL) DAN (tanpa tanggal kedaluwarsa ATAU expires_at >= on)
        return self.restrictions.filter(revoked_at__isnull=True).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gte=on)
        ).exists()


class PatronRestriction(models.Model):
    # Riwayat restriksi (blokir sementara) pada anggota; bisa dicabut atau kedaluwarsa.
    patron = models.ForeignKey(Patron, related_name="restrictions", on_delete=models.CASCADE)  # anggota yang direstriksi; ikut terhapus bila Patron dihapus
    reason = models.TextField()  # alasan restriksi
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="created_restrictions",
    )  # petugas yang membuat restriksi; NULL bila user dihapus
    created_at = models.DateTimeField(auto_now_add=True)  # waktu restriksi dibuat
    expires_at = models.DateField(null=True, blank=True)  # tanggal berakhir restriksi; NULL = berlaku selamanya sampai dicabut
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="revoked_restrictions",
    )  # petugas yang mencabut restriksi
    revoked_at = models.DateTimeField(null=True, blank=True)  # waktu pencabutan; NULL = belum dicabut

    def __str__(self):
        return f"Restriction {self.pk} for {self.patron.member_no}"
