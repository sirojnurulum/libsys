from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from django.contrib.auth.models import Group, User
from django.core import signing
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone

from core.models import AuditLog
from core.roles import ensure_roles
from digital.lending import (
    LendingError,
    borrow_ebook,
    has_active_loan,
    return_ebook,
)
from digital.models import AllowedNetwork, EbookAsset, EbookLicense, EbookLoan
from patrons.models import Patron, PatronRestriction


@pytest.fixture
def media_root(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    return tmp_path


def make_patron(member_no="M001", full_name=None):
    user = User.objects.create_user(
        member_no, email=f"{member_no.lower()}@example.id", password="rahasia123"
    )
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=full_name or f"Anggota {member_no}",
        email=f"{member_no.lower()}@example.id",
        category="general",
        membership_expires_at=date(2030, 12, 31),
    )


def make_staff(username="staf"):
    return User.objects.create_user(username, password="x", is_staff=True)


def make_ebook(*, published=True, fmt="pdf", title="E-book Pinjam"):
    content = b"%PDF-1.4\n%%EOF\n" if fmt == "pdf" else b"PK\x05\x06" + b"\x00" * 18
    ebook = EbookAsset(
        title=title,
        author="Penulis",
        format=fmt,
        is_published=published,
        category="umum",
    )
    ebook.file.save(f"buku.{fmt}", ContentFile(content), save=False)
    ebook.save()
    return ebook


def give_license(ebook, *, copies=1, days=7, active=True):
    return EbookLicense.objects.create(
        ebook=ebook, concurrent_loans=copies, loan_days=days, is_active=active
    )


@pytest.mark.django_db
def test_borrow_return_quota_duplicate_and_audit():
    ebook = make_ebook()
    give_license(ebook, copies=1, days=3)
    p1 = make_patron("M001")
    p2 = make_patron("M002")
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))

    loan = borrow_ebook(ebook_id=ebook.pk, patron=p1, actor=p1.user, now=now)
    assert loan.returned_at is None
    assert loan.borrowed_at == now
    assert loan.due_at == now + timedelta(days=3)
    assert AuditLog.objects.filter(action="ebook.borrow", entity_id=str(loan.pk)).exists()
    assert has_active_loan(ebook, p1, now=now) is True

    with pytest.raises(LendingError) as exc:
        borrow_ebook(ebook_id=ebook.pk, patron=p1, actor=p1.user, now=now)
    assert exc.value.code == "already_borrowed"

    with pytest.raises(LendingError) as exc:
        borrow_ebook(ebook_id=ebook.pk, patron=p2, actor=p2.user, now=now)
    assert exc.value.code == "no_copies_available"

    with pytest.raises(LendingError) as exc:
        return_ebook(loan_id=loan.pk, patron=p2, now=now)
    assert exc.value.code == "loan_not_found"

    returned = return_ebook(loan_id=loan.pk, patron=p1, now=now + timedelta(hours=1))
    assert returned.returned_at == now + timedelta(hours=1)
    assert AuditLog.objects.filter(action="ebook.return").exists()
    assert has_active_loan(ebook, p1, now=now + timedelta(hours=1)) is False

    p2_loan = borrow_ebook(
        ebook_id=ebook.pk, patron=p2, actor=p2.user, now=now + timedelta(hours=2)
    )
    assert p2_loan.patron == p2


@pytest.mark.django_db
def test_borrow_validates_patron_license_and_expires_stale_loans():
    ebook = make_ebook()
    license_obj = give_license(ebook, copies=1, days=2)
    p1 = make_patron("M003")
    p2 = make_patron("M004")
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))

    p1.is_active = False
    p1.save()
    with pytest.raises(LendingError) as exc:
        borrow_ebook(ebook_id=ebook.pk, patron=p1, actor=p1.user, now=now)
    assert exc.value.code == "patron_inactive"
    p1.is_active = True
    p1.membership_expires_at = date(2020, 1, 1)
    p1.save()
    with pytest.raises(LendingError) as exc:
        borrow_ebook(ebook_id=ebook.pk, patron=p1, actor=p1.user, now=now)
    assert exc.value.code == "patron_expired"
    p1.membership_expires_at = date(2030, 12, 31)
    p1.save()
    restriction = PatronRestriction.objects.create(patron=p1, reason="uji")
    with pytest.raises(LendingError) as exc:
        borrow_ebook(ebook_id=ebook.pk, patron=p1, actor=p1.user, now=now)
    assert exc.value.code == "patron_restricted"
    restriction.revoked_at = now
    restriction.save()

    license_obj.is_active = False
    license_obj.save()
    with pytest.raises(LendingError) as exc:
        borrow_ebook(ebook_id=ebook.pk, patron=p1, actor=p1.user, now=now)
    assert exc.value.code == "license_unavailable"
    license_obj.is_active = True
    license_obj.save()

    stale = borrow_ebook(ebook_id=ebook.pk, patron=p1, actor=p1.user, now=now)
    later = now + timedelta(days=3)
    assert has_active_loan(ebook, p1, now=later) is False
    fresh = borrow_ebook(ebook_id=ebook.pk, patron=p2, actor=p2.user, now=later)
    stale.refresh_from_db()
    assert stale.returned_at is not None
    assert fresh.patron == p2

    unpublished = make_ebook(published=False, title="Draf")
    give_license(unpublished)
    with pytest.raises(LendingError) as exc:
        borrow_ebook(ebook_id=unpublished.pk, patron=p2, actor=p2.user, now=now)
    assert exc.value.code == "ebook_not_found"


@pytest.mark.django_db
def test_reader_and_stream_require_active_loan_for_licensed_ebook(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    ebook = make_ebook()
    give_license(ebook, copies=1, days=2)
    patron = make_patron("M005")
    client.force_login(patron.user)
    now = timezone.now()
    stream_url = reverse("ebook_stream", args=[ebook.pk])
    token = signing.dumps({"ebook_id": ebook.pk, "user_id": patron.user.pk}, salt="ebook-stream")

    blocked = client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3")
    assert blocked.status_code == 403
    assert b'data-testid="ebook-error"' in blocked.content
    assert b"Pinjam" in blocked.content
    assert client.get(stream_url, {"token": token}, REMOTE_ADDR="10.1.2.3").status_code == 403

    loan = borrow_ebook(ebook_id=ebook.pk, patron=patron, actor=patron.user, now=now)
    allowed = client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3")
    assert allowed.status_code == 200
    assert b'data-testid="ebook-viewer"' in allowed.content
    assert client.get(stream_url, {"token": token}, REMOTE_ADDR="10.1.2.3").status_code == 200

    return_ebook(loan_id=loan.pk, patron=patron, now=now + timedelta(hours=1))
    assert client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3").status_code == 403
    assert client.get(stream_url, {"token": token}, REMOTE_ADDR="10.1.2.3").status_code == 403


@pytest.mark.django_db
def test_inactive_license_blocks_access_and_borrow(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    ebook = make_ebook()
    give_license(ebook, active=False)
    patron = make_patron("M006")
    client.force_login(patron.user)
    response = client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3")
    assert response.status_code == 403
    assert b'data-testid="ebook-error"' in response.content
    with pytest.raises(LendingError) as exc:
        borrow_ebook(ebook_id=ebook.pk, patron=patron, actor=patron.user)
    assert exc.value.code == "license_unavailable"


@pytest.mark.django_db
def test_ebook_without_license_row_remains_open_access(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    ebook = make_ebook()
    patron = make_patron("M006B")
    client.force_login(patron.user)
    response = client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3")
    assert response.status_code == 200
    assert b'data-testid="ebook-viewer"' in response.content


@pytest.mark.django_db
def test_borrow_return_views_detail_account_and_idor(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    ebook = make_ebook(title="Buku Pinjam UI")
    give_license(ebook, copies=2, days=5)
    patron = make_patron("M007", "Siti")
    other = make_patron("M008", "Budi")
    client.force_login(patron.user)

    detail = client.get(f"/ebook/{ebook.pk}/")
    assert detail.status_code == 200
    assert b'data-testid="ebook-license-info"' in detail.content
    assert b'data-testid="ebook-borrow-button"' in detail.content

    borrowed = client.post(f"/ebook/{ebook.pk}/pinjam/", follow=True)
    assert borrowed.status_code == 200
    loan = EbookLoan.objects.get(ebook=ebook, patron=patron)
    assert b'data-testid="ebook-return-button"' in borrowed.content
    assert b'data-testid="ebook-read-button"' in borrowed.content

    account = client.get("/akun/")
    assert account.status_code == 200
    assert b"Buku Pinjam UI" in account.content
    assert b'data-testid="ebook-return-button"' in account.content

    client.force_login(other.user)
    assert client.post(f"/akun/ebook/{loan.pk}/kembali/").status_code == 404

    client.force_login(patron.user)
    returned = client.post(f"/akun/ebook/{loan.pk}/kembali/", follow=True)
    assert returned.status_code == 200
    loan.refresh_from_db()
    assert loan.returned_at is not None

    client.logout()
    anon = client.post(f"/ebook/{ebook.pk}/pinjam/")
    assert anon.status_code == 302
    assert "/masuk/" in anon.url


@pytest.mark.django_db
def test_staff_license_form_permissions_validation_and_audit(client, media_root):
    ebook = make_ebook()
    ensure_roles()
    staff = User.objects.create_user("pustakawan", password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name="Pustakawan"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)

    page = client.get(f"/staf/ebook/{ebook.pk}/lisensi/")
    assert page.status_code == 200
    assert b'data-testid="ebook-license-copies-input"' in page.content
    saved = client.post(
        f"/staf/ebook/{ebook.pk}/lisensi/",
        {"concurrent_loans": 3, "loan_days": 5, "is_active": "on"},
    )
    assert saved.status_code == 302
    license_obj = EbookLicense.objects.get(ebook=ebook)
    assert license_obj.concurrent_loans == 3
    assert license_obj.loan_days == 5
    assert license_obj.is_active is True
    assert AuditLog.objects.filter(action="ebook.license_update", entity_id=str(ebook.pk)).exists()

    invalid = client.post(
        f"/staf/ebook/{ebook.pk}/lisensi/",
        {"concurrent_loans": 0, "loan_days": 0},
    )
    assert invalid.status_code == 200
    license_obj.refresh_from_db()
    assert license_obj.concurrent_loans == 3
    assert license_obj.loan_days == 5

    listing = client.get("/staf/ebook/")
    assert f'data-testid="ebook-license-link-{ebook.pk}"'.encode() in listing.content

    no_perm = make_staff("stafbiasa")
    client.force_login(no_perm)
    assert client.get(f"/staf/ebook/{ebook.pk}/lisensi/").status_code == 403
    assert client.post(f"/staf/ebook/{ebook.pk}/lisensi/", {"concurrent_loans": 1}).status_code == 403


@pytest.mark.django_db(transaction=True)
def test_concurrent_borrow_respects_parallel_copy_quota():
    from concurrent.futures import ThreadPoolExecutor

    from django.db import close_old_connections

    ebook = make_ebook()
    give_license(ebook, copies=1, days=7)
    p1 = make_patron("M010")
    p2 = make_patron("M011")
    now = timezone.now()

    def attempt(patron):
        close_old_connections()
        try:
            return borrow_ebook(ebook_id=ebook.pk, patron=patron, actor=patron.user, now=now).pk
        except LendingError as exc:
            return exc.code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, [p1, p2]))
    assert sum(isinstance(item, int) for item in results) == 1
    assert results.count("no_copies_available") == 1
    assert EbookLoan.objects.filter(ebook=ebook, returned_at__isnull=True).count() == 1


@pytest.mark.django_db
def test_deactivating_license_after_borrow_blocks_access(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    ebook = make_ebook()
    license_obj = give_license(ebook, copies=1, days=3, active=True)
    patron = make_patron("M020")
    client.force_login(patron.user)
    now = timezone.now()
    borrow_ebook(ebook_id=ebook.pk, patron=patron, actor=patron.user, now=now)
    token = signing.dumps({"ebook_id": ebook.pk, "user_id": patron.user.pk}, salt="ebook-stream")
    assert client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3").status_code == 200
    license_obj.is_active = False
    license_obj.save()
    blocked = client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3")
    assert blocked.status_code == 403
    stream = client.get(
        reverse("ebook_stream", args=[ebook.pk]),
        {"token": token},
        REMOTE_ADDR="10.1.2.3",
    )
    assert stream.status_code == 403


@pytest.mark.django_db
def test_deleting_ebook_with_loans_is_rejected_and_keeps_file(client, media_root):
    ensure_roles()
    ebook = make_ebook(title="E-book Dilindungi")
    give_license(ebook, copies=1, days=3)
    patron = make_patron("M021")
    loan = borrow_ebook(ebook_id=ebook.pk, patron=patron, actor=patron.user)
    return_ebook(loan_id=loan.pk, patron=patron)
    staff = User.objects.create_user("pustakawan-del", password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name="Pustakawan"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    path = Path(ebook.file.path)
    assert path.exists()
    response = client.post(f"/staf/ebook/{ebook.pk}/hapus/", follow=True)
    assert response.status_code == 200
    assert EbookAsset.objects.filter(pk=ebook.pk).exists()
    assert path.exists()
    assert "tidak dapat dihapus" in response.content.decode().lower()
    assert not AuditLog.objects.filter(action="ebook.delete", entity_id=str(ebook.pk)).exists()


@pytest.mark.django_db
def test_license_form_get_and_invalid_post_do_not_create_license(client, media_root):
    ensure_roles()
    ebook = make_ebook(title="E-book Lisensi Baru")
    staff = User.objects.create_user("pustakawan-lic", password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name="Pustakawan"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    page = client.get(f"/staf/ebook/{ebook.pk}/lisensi/")
    assert page.status_code == 200
    assert EbookLicense.objects.filter(ebook=ebook).count() == 0

    invalid = client.post(
        f"/staf/ebook/{ebook.pk}/lisensi/",
        {"concurrent_loans": 0, "loan_days": 0},
    )
    assert invalid.status_code == 200
    assert EbookLicense.objects.filter(ebook=ebook).count() == 0

    created = client.post(
        f"/staf/ebook/{ebook.pk}/lisensi/",
        {"concurrent_loans": 2, "loan_days": 4, "is_active": "on"},
    )
    assert created.status_code == 302
    license_obj = EbookLicense.objects.get(ebook=ebook)
    assert license_obj.concurrent_loans == 2 and license_obj.loan_days == 4
    audit = AuditLog.objects.get(action="ebook.license_update", entity_id=str(ebook.pk))
    assert audit.metadata["created"] is True


@pytest.mark.django_db
def test_return_anonymizes_non_opt_in_patron_and_keeps_opt_in_history():
    ebook = make_ebook()
    give_license(ebook, copies=2, days=3)
    p1 = make_patron("M022")
    p2 = make_patron("M023")
    p2.history_retention_opt_in = True
    p2.save()
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    loan1 = borrow_ebook(ebook_id=ebook.pk, patron=p1, actor=p1.user, now=now)
    loan2 = borrow_ebook(ebook_id=ebook.pk, patron=p2, actor=p2.user, now=now)
    return_ebook(loan_id=loan1.pk, patron=p1, now=now + timedelta(hours=1))
    return_ebook(loan_id=loan2.pk, patron=p2, now=now + timedelta(hours=1))
    loan1.refresh_from_db()
    loan2.refresh_from_db()
    assert loan1.patron is None
    assert loan2.patron == p2


@pytest.mark.django_db
def test_double_return_is_idempotent_and_other_patron_loan_still_404(client, media_root):
    ebook = make_ebook()
    give_license(ebook, copies=2, days=5)
    patron = make_patron("M030")
    other = make_patron("M031")
    loan = borrow_ebook(ebook_id=ebook.pk, patron=patron, actor=patron.user)
    other_loan = borrow_ebook(ebook_id=ebook.pk, patron=other, actor=other.user)
    client.force_login(patron.user)

    assert client.post(f"/akun/ebook/{other_loan.pk}/kembali/").status_code == 404
    first = client.post(f"/akun/ebook/{loan.pk}/kembali/", follow=True)
    assert first.status_code == 200
    assert "E-book berhasil dikembalikan." in first.content.decode()
    loan.refresh_from_db()
    assert loan.returned_at is not None
    assert loan.patron is None
    returned_at = loan.returned_at

    second = client.post(f"/akun/ebook/{loan.pk}/kembali/", follow=True)
    assert second.status_code == 200
    assert "E-book sudah dikembalikan." in second.content.decode()
    loan.refresh_from_db()
    assert loan.returned_at == returned_at
    other_loan.refresh_from_db()
    assert other_loan.returned_at is None


@pytest.mark.django_db
def test_ebook_due_at_displayed_in_wib_on_detail_and_account(client, media_root):
    ebook = make_ebook(title="Buku WIB")
    give_license(ebook, copies=1, days=5)
    patron = make_patron("M032")
    due_at = datetime(2030, 1, 15, 1, 0, tzinfo=UTC)
    EbookLoan.objects.create(
        ebook=ebook,
        patron=patron,
        borrowed_at=timezone.now(),
        due_at=due_at,
    )
    client.force_login(patron.user)

    detail = client.get(f"/ebook/{ebook.pk}/")
    assert detail.status_code == 200
    assert "2030-01-15 08:00 WIB" in detail.content.decode()
    assert "2030-01-15 01:00" not in detail.content.decode()

    account = client.get("/akun/")
    assert account.status_code == 200
    assert "2030-01-15 08:00 WIB" in account.content.decode()
    assert "2030-01-15 01:00" not in account.content.decode()


@pytest.mark.django_db
def test_license_check_constraints_reject_non_positive_values():
    ebook = make_ebook()
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            EbookLicense.objects.create(ebook=ebook, concurrent_loans=0, loan_days=7)
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            EbookLicense.objects.create(ebook=ebook, concurrent_loans=1, loan_days=0)
