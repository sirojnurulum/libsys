import os
import secrets
from datetime import date

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from catalog.models import BibliographicRecord, Item
from circulation.models import LoanPolicy
from core.roles import ensure_roles
from patrons.models import Patron
from patrons.services import register_patron


class Command(BaseCommand):
    help = "Isi data demo idempotent (admin, role, kebijakan, anggota, katalog)."

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Izinkan seed data demo saat DEBUG=False.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if not settings.DEBUG and not options["force"]:
            raise CommandError(
                "seed_demo hanya untuk lingkungan development; jalankan dengan --force untuk memaksa."
            )
        ensure_roles()
        admin, created = User.objects.get_or_create(
            username="admin",
            defaults={"email": "admin@libsys.local", "is_staff": True, "is_superuser": True},
        )
        if created:
            admin.set_password(
                os.environ.get("LIBSYS_SEED_ADMIN_PASSWORD") or secrets.token_urlsafe(18)
            )
            admin.save(update_fields=["password"])

        LoanPolicy.objects.get_or_create(
            patron_category="general",
            item_type="book",
            defaults={
                "loan_days": 7,
                "renewal_days": 7,
                "max_items": 3,
                "max_renewals": 1,
                "fine_per_day_cents": 100000,
                "fine_multiplier": 1,
                "fine_grace_days": 1,
                "fine_cap_cents": 5000000,
                "block_fine_threshold_cents": 2500000,
                "block_overdue_count": 1,
                "replacement_price_cents": 10000000,
                "block_renew_on_hold": True,
            },
        )

        patron_password = os.environ.get("LIBSYS_SEED_PATRON_PASSWORD") or secrets.token_urlsafe(18)
        for member_no, full_name, category in [
            ("DEMO-001", "Siti Rahma", "general"),
            ("DEMO-002", "Budi Santoso", "student"),
        ]:
            if not Patron.objects.filter(member_no=member_no).exists():
                register_patron(
                    member_no=member_no,
                    full_name=full_name,
                    email=f"{member_no.lower()}@libsys.local",
                    phone="0800000000",
                    category=category,
                    membership_expires_at=date(2030, 12, 31),
                    actor=admin,
                    initial_password=patron_password,
                    history_retention_opt_in=False,
                )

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
        for title, author, isbn, barcode, location in samples:
            bib, _ = BibliographicRecord.objects.get_or_create(
                title=title,
                defaults={
                    "author": author,
                    "publisher": "Pustaka LibSys",
                    "publication_year": 2026,
                    "language": "Indonesia",
                    "isbn": isbn,
                },
            )
            Item.objects.get_or_create(
                barcode=barcode,
                defaults={
                    "bib": bib,
                    "item_type": "book",
                    "location_code": location,
                    "status": "available",
                },
            )
        self.stdout.write(self.style.SUCCESS("Selesai: data demo siap."))
