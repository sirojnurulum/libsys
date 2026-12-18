# Management command: `python manage.py seed_demo [--force]`.
# Mengisi data demo idempotent: admin, peran, kebijakan pinjam, anggota, dan katalog.
import os
import secrets
from datetime import date

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.translation import gettext as _
from django.utils.translation import gettext as _lazy

from catalog.models import BibliographicRecord, Item
from circulation.models import LoanPolicy
from core.roles import ensure_roles
from patrons.models import Patron
from patrons.services import register_patron


class Command(BaseCommand):
    # Deskripsi command untuk `manage.py help`.
    help = _lazy("Isi data demo idempotent (admin, role, kebijakan, anggota, katalog).")

    def add_arguments(self, parser):
        # Tambahkan opsi --force untuk mengizinkan seed saat DEBUG=False.
        parser.add_argument(
            "--force",
            action="store_true",
            help=_lazy("Izinkan seed data demo saat DEBUG=False."),
        )

    # Bungkus seluruh seed dalam satu transaksi agar atomik (semua sukses atau rollback).
    @transaction.atomic
    def handle(self, *args, **options):
        # Guard: di luar mode DEBUG, seed ditolak kecuali user memakai --force.
        if not settings.DEBUG and not options["force"]:
            raise CommandError(
                _("seed_demo hanya untuk lingkungan development; jalankan dengan --force untuk memaksa.")
            )
        # Pastikan semua grup peran dan permission-nya sudah ada.
        ensure_roles()
        # Ambil atau buat user admin default; field defaults hanya dipakai saat user dibuat baru.
        admin, created = User.objects.get_or_create(
            username="admin",
            defaults={"email": "admin@libsys.local", "is_staff": True, "is_superuser": True},
        )
        # Set password admin hanya saat akun baru dibuat (agar idempotent).
        if created:
            # Password dari env LIBSYS_SEED_ADMIN_PASSWORD, atau acak 18 byte bila tidak di-set.
            admin.set_password(
                os.environ.get("LIBSYS_SEED_ADMIN_PASSWORD") or secrets.token_urlsafe(18)
            )
            # Simpan hanya field password.
            admin.save(update_fields=["password"])

        # Buat kebijakan pinjam default (kategori general, tipe item book) bila belum ada.
        LoanPolicy.objects.get_or_create(
            patron_category="general",
            item_type="book",
            defaults={
                "loan_days": 7,  # Lama pinjam 7 hari.
                "renewal_days": 7,  # Tambahan hari saat perpanjangan.
                "max_items": 3,  # Maksimal item dipinjam sekaligus.
                "max_renewals": 1,  # Maksimal perpanjangan.
                "fine_per_day_cents": 100000,  # Denda per hari (dalam sen, Rp1.000).
                "fine_multiplier": 1,  # Pengali denda.
                "fine_grace_days": 1,  # Masa tenggang 1 hari.
                "fine_cap_cents": 5000000,  # Batas maksimal denda (Rp50.000).
                "block_fine_threshold_cents": 2500000,  # Ambang blokir karena denda (Rp25.000).
                "block_overdue_count": 1,  # Blokir bila ada 1 keterlambatan.
                "replacement_price_cents": 10000000,  # Harga pengganti item (Rp100.000).
                "block_renew_on_hold": True,  # Larang perpanjangan bila item di-hold.
            },
        )

        # Password awal untuk semua anggota demo: dari env atau acak.
        patron_password = os.environ.get("LIBSYS_SEED_PATRON_PASSWORD") or secrets.token_urlsafe(18)
        # Daftar anggota demo: (nomor anggota, nama lengkap, kategori).
        for member_no, full_name, category in [
            ("DEMO-001", "Siti Rahma", "general"),
            ("DEMO-002", "Budi Santoso", "student"),
        ]:
            # Hanya daftarkan bila nomor anggota belum ada (idempotent).
            if not Patron.objects.filter(member_no=member_no).exists():
                # Daftarkan anggota memakai service register_patron (termasuk pembuatan user login).
                register_patron(
                    member_no=member_no,
                    full_name=full_name,
                    email=f"{member_no.lower()}@libsys.local",  # Email dummy dari nomor anggota.
                    phone="0800000000",
                    category=category,
                    membership_expires_at=date(2030, 12, 31),  # Masa berlaku sampai 2030.
                    actor=admin,  # Pelaku pencatatan audit adalah admin.
                    initial_password=patron_password,
                    history_retention_opt_in=False,
                )

        # Data katalog demo: (judul, penulis, ISBN, barcode item, kode lokasi rak).
        samples = [
            (
                "Panduan Sistem Perpustakaan",
                "Tim LibSys",
                "978-000-000-001-1",
                "DEMO-001",
                "RAK-A1",
            ),
            (
                "Pemrograman Python untuk Pemula",
                "Budi Santoso",
                "978-000-000-002-2",
                "DEMO-002",
                "RAK-B1",
            ),
            (
                "Sejarah Perpustakaan Nasional",
                "Siti Rahma",
                "978-000-000-003-3",
                "DEMO-003",
                "RAK-C1",
            ),
        ]
        # Loop tiap sampel untuk membuat record bibliografi dan satu item eksemplar.
        for title, author, isbn, barcode, location in samples:
            # Ambil atau buat bibliografi berdasarkan judul; field lain hanya diisi saat dibuat baru.
            bib, _created = BibliographicRecord.objects.get_or_create(
                title=title,
                defaults={
                    "author": author,
                    "publisher": "Pustaka LibSys",
                    "publication_year": 2026,
                    "language": "Indonesia",
                    "isbn": isbn,
                },
            )
            # Ambil atau buat eksemplar berdasarkan barcode, terhubung ke bibliografi di atas.
            Item.objects.get_or_create(
                barcode=barcode,
                defaults={
                    "bib": bib,
                    "item_type": "book",
                    "location_code": location,
                    "status": "available",  # Eksemplar siap dipinjam.
                },
            )
        # Tulis pesan sukses setelah semua data demo siap.
        self.stdout.write(self.style.SUCCESS(_("Selesai: data demo siap.")))
