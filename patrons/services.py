from datetime import date

from django.contrib.auth.models import User
from django.db import transaction

from core.audit import log_action

from .models import Patron


class PatronError(Exception):
    # Error domain pendaftaran anggota; membawa kode yang dipetakan ke pesan di form/view
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@transaction.atomic
def register_patron(
    *,
    member_no: str,
    full_name: str,
    email: str,
    phone: str,
    category: str,
    membership_expires_at: date,
    actor,
    initial_password: str,
    history_retention_opt_in: bool = False,
) -> Patron:
    # Alur DAFTAR ANGGOTA BARU: cek duplikasi, buat User login, buat Patron, lalu catat audit log.
    # Semuanya atomik: jika salah satu gagal, tidak ada data setengah jadi.
    # Cek duplikasi nomor anggota (case-insensitive) di tabel Patron maupun username User
    if Patron.objects.filter(member_no__iexact=member_no).exists() or User.objects.filter(
        username__iexact=member_no
    ).exists():
        raise PatronError("duplicate_member_no")
    # Cek duplikasi email (case-insensitive) di tabel Patron maupun email User
    if Patron.objects.filter(email__iexact=email).exists() or User.objects.filter(
        email__iexact=email
    ).exists():
        raise PatronError("duplicate_email")
    # Buat akun User: username = nomor anggota, bukan staff, aktif
    user = User(username=member_no, email=email, is_staff=False, is_active=True)
    user.set_password(initial_password)  # hash password awal sebelum disimpan
    user.save()
    # Buat profil Patron yang tertaut ke akun User di atas
    patron = Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=full_name,
        email=email,
        phone=phone,
        category=category,
        membership_expires_at=membership_expires_at,
        history_retention_opt_in=history_retention_opt_in,
    )
    # Audit log pendaftaran anggota
    log_action(actor=actor, action="patron.register", entity=patron)
    return patron
