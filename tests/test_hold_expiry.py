from datetime import date, datetime, timedelta
from io import StringIO

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.hold_jobs import cancel_hold, expire_ready_holds
from circulation.models import Hold, LoanPolicy
from circulation.services import CirculationError, checkout_item, place_hold
from core.models import AuditLog
from patrons.models import Patron


def make_env():
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    patrons = []
    for i in (1, 2, 3):
        u = User.objects.create_user(f"M{i}", email=f"m{i}@example.id", password="x")
        p = Patron.objects.create(
            user=u,
            member_no=f"M{i}",
            full_name=f"Anggota {i}",
            email=f"m{i}@example.id",
            category="general",
            membership_expires_at=date(2027, 12, 31),
        )
        patrons.append(p)
    bib = BibliographicRecord.objects.create(title="Buku Uji")
    item = Item.objects.create(bib=bib, barcode="BC-001", status="on_hold_shelf")
    policy = LoanPolicy.objects.create(
        patron_category="general",
        item_type="book",
        loan_days=7,
        renewal_days=3,
        max_items=3,
        max_renewals=1,
        block_renew_on_hold=True,
    )
    return staff, patrons, bib, item, policy


def make_now():
    return timezone.make_aware(datetime(2026, 12, 20, 9, 0))


@pytest.mark.django_db
def test_expire_ready_holds_assigns_next_pending_hold():
    staff, patrons, bib, item, policy = make_env()
    now = make_now()
    today = timezone.localdate(now)
    expired = Hold.objects.create(
        bib=bib,
        patron=patrons[0],
        status="ready",
        position=1,
        pickup_item=item,
        expires_at=today - timedelta(days=1),
    )
    nxt = Hold.objects.create(bib=bib, patron=patrons[1], status="pending", position=2)
    third = Hold.objects.create(bib=bib, patron=patrons[2], status="pending", position=3)

    with override_settings(HOLD_SHELF_DAYS=3):
        count = expire_ready_holds(now=now)

    assert count == 1
    expired.refresh_from_db()
    assert expired.status == "expired"
    assert expired.pickup_item is None
    nxt.refresh_from_db()
    assert nxt.status == "ready"
    assert nxt.pickup_item_id == item.id
    assert nxt.expires_at == today + timedelta(days=3)
    third.refresh_from_db()
    assert third.status == "pending"
    item.refresh_from_db()
    assert item.status == "on_hold_shelf"

    audit = AuditLog.objects.get(action="hold.expire")
    assert audit.actor is None
    assert audit.entity_id == str(expired.pk)
    assert audit.metadata["hold_id"] == expired.pk
    assert audit.metadata["bib_id"] == bib.id
    assert audit.metadata["member_no"] == "M1"
    ready_audit = AuditLog.objects.get(action="hold.ready")
    assert ready_audit.actor is None
    assert ready_audit.metadata["hold_id"] == nxt.pk
    assert ready_audit.metadata["member_no"] == "M2"


@pytest.mark.django_db
def test_expire_ready_holds_releases_item_when_no_pending():
    staff, patrons, bib, item, policy = make_env()
    now = make_now()
    today = timezone.localdate(now)
    expired = Hold.objects.create(
        bib=bib,
        patron=patrons[0],
        status="ready",
        position=1,
        pickup_item=item,
        expires_at=today - timedelta(days=2),
    )
    count = expire_ready_holds(now=now)
    assert count == 1
    expired.refresh_from_db()
    assert expired.status == "expired"
    item.refresh_from_db()
    assert item.status == "available"
    assert not AuditLog.objects.filter(action="hold.ready").exists()
    assert AuditLog.objects.filter(action="hold.expire").exists()


@pytest.mark.django_db
def test_expire_ready_holds_leaves_not_yet_expired_and_non_ready():
    staff, patrons, bib, item, policy = make_env()
    now = make_now()
    today = timezone.localdate(now)
    # expires_at hari ini (belum < hari ini) -> belum kedaluwarsa
    Hold.objects.create(
        bib=bib,
        patron=patrons[0],
        status="ready",
        position=1,
        pickup_item=item,
        expires_at=today,
    )
    item2 = Item.objects.create(bib=bib, barcode="BC-002", status="on_hold_shelf")
    # READY tanpa expires_at -> tidak disentuh
    Hold.objects.create(bib=bib, patron=patrons[1], status="ready", position=2, pickup_item=item2)
    # PENDING dengan expires_at lampau -> bukan READY, tidak disentuh
    Hold.objects.create(
        bib=bib, patron=patrons[2], status="pending", position=3, expires_at=today - timedelta(days=5)
    )
    count = expire_ready_holds(now=now)
    assert count == 0
    assert Hold.objects.filter(status="expired").count() == 0
    item.refresh_from_db()
    assert item.status == "on_hold_shelf"


@pytest.mark.django_db
def test_expire_holds_command_prints_count():
    staff, patrons, bib, item, policy = make_env()
    today = timezone.localdate()
    Hold.objects.create(
        bib=bib,
        patron=patrons[0],
        status="ready",
        position=1,
        pickup_item=item,
        expires_at=today - timedelta(days=1),
    )
    out = StringIO()
    call_command("expire_holds", stdout=out)
    assert "1" in out.getvalue()
    assert Hold.objects.get(patron=patrons[0]).status == "expired"


@pytest.mark.django_db
def test_cancel_hold_pending_and_audit():
    staff, patrons, bib, item, policy = make_env()
    now = make_now()
    hold = place_hold(bib_id=bib.id, patron=patrons[0], now=now)
    cancelled = cancel_hold(hold_id=hold.pk, patron=patrons[0], actor=staff, now=now)
    assert cancelled.status == "cancelled"
    assert cancelled.pickup_item is None
    audit = AuditLog.objects.get(action="hold.cancel")
    assert audit.actor == staff
    assert audit.metadata["hold_id"] == hold.pk
    assert audit.metadata["bib_id"] == bib.id
    assert audit.metadata["member_no"] == "M1"


@pytest.mark.django_db
def test_cancel_ready_hold_releases_item_and_assigns_next():
    staff, patrons, bib, item, policy = make_env()
    now = make_now()
    today = timezone.localdate(now)
    ready = Hold.objects.create(
        bib=bib,
        patron=patrons[0],
        status="ready",
        position=1,
        pickup_item=item,
        expires_at=today + timedelta(days=2),
    )
    nxt = Hold.objects.create(bib=bib, patron=patrons[1], status="pending", position=2)

    with override_settings(HOLD_SHELF_DAYS=4):
        cancelled = cancel_hold(hold_id=ready.pk, patron=patrons[0], actor=staff, now=now)

    assert cancelled.status == "cancelled"
    assert cancelled.pickup_item is None
    nxt.refresh_from_db()
    assert nxt.status == "ready"
    assert nxt.pickup_item_id == item.id
    assert nxt.expires_at == today + timedelta(days=4)
    item.refresh_from_db()
    assert item.status == "on_hold_shelf"
    ready_audit = AuditLog.objects.get(action="hold.ready")
    assert ready_audit.actor == staff
    assert ready_audit.metadata["hold_id"] == nxt.pk

    # Ready hold tanpa antrean berikutnya -> item kembali tersedia
    item2 = Item.objects.create(bib=bib, barcode="BC-002", status="on_hold_shelf")
    ready2 = Hold.objects.create(
        bib=bib,
        patron=patrons[2],
        status="ready",
        position=3,
        pickup_item=item2,
        expires_at=today + timedelta(days=1),
    )
    cancel_hold(hold_id=ready2.pk, patron=patrons[2], actor=staff, now=now)
    item2.refresh_from_db()
    assert item2.status == "available"


@pytest.mark.django_db
def test_cancel_hold_errors():
    staff, patrons, bib, item, policy = make_env()
    now = make_now()
    hold = place_hold(bib_id=bib.id, patron=patrons[0], now=now)
    with pytest.raises(CirculationError) as exc:
        cancel_hold(hold_id=hold.pk, patron=patrons[1], actor=staff, now=now)
    assert exc.value.code == "hold_not_found"
    with pytest.raises(CirculationError) as exc:
        cancel_hold(hold_id=99999, patron=patrons[0], actor=staff, now=now)
    assert exc.value.code == "hold_not_found"

    cancel_hold(hold_id=hold.pk, patron=patrons[0], actor=staff, now=now)
    with pytest.raises(CirculationError) as exc:
        cancel_hold(hold_id=hold.pk, patron=patrons[0], actor=staff, now=now)
    assert exc.value.code == "hold_not_cancellable"

    expired = Hold.objects.create(bib=bib, patron=patrons[1], status="expired", position=1)
    with pytest.raises(CirculationError) as exc:
        cancel_hold(hold_id=expired.pk, patron=patrons[1], actor=staff, now=now)
    assert exc.value.code == "hold_not_cancellable"


@pytest.mark.django_db
def test_member_cancel_hold_view_ownership_messages_and_account_page(client):
    staff, patrons, bib, item, policy = make_env()
    hold = Hold.objects.create(bib=bib, patron=patrons[0], status="pending", position=1)

    # Halaman akun menampilkan tombol batal untuk hold aktif
    client.force_login(patrons[0].user)
    page = client.get("/akun/")
    assert page.status_code == 200
    assert b'data-testid="hold-cancel-button"' in page.content

    # Patron lain -> 404
    client.force_login(patrons[1].user)
    assert client.post(f"/akun/reservasi/{hold.pk}/batalin/").status_code == 404
    hold.refresh_from_db()
    assert hold.status == "pending"

    # GET tidak diizinkan
    client.force_login(patrons[0].user)
    assert client.get(f"/akun/reservasi/{hold.pk}/batalin/").status_code == 405

    response = client.post(f"/akun/reservasi/{hold.pk}/batalin/", follow=True)
    assert response.status_code == 200
    assert "Reservasi berhasil dibatalkan." in response.content.decode()
    hold.refresh_from_db()
    assert hold.status == "cancelled"
    audit = AuditLog.objects.get(action="hold.cancel")
    assert audit.actor == patrons[0].user

    # Sudah dibatalkan -> pesan error Indonesia
    twice = client.post(f"/akun/reservasi/{hold.pk}/batalin/", follow=True)
    assert "tidak dapat dibatalkan" in twice.content.decode().lower()
    assert "hold_not_cancellable" not in twice.content.decode()

    # Anonim -> redirect login
    client.logout()
    anon = client.post(f"/akun/reservasi/{hold.pk}/batalin/")
    assert anon.status_code == 302
    assert "/masuk/" in anon.url


@pytest.mark.django_db
def test_hold_lifecycle_audits_for_place_checkin_and_checkout():
    staff, patrons, bib, item, policy = make_env()
    now = make_now()
    item.status = "available"
    item.save()

    placed = place_hold(bib_id=bib.id, patron=patrons[0], actor=staff, now=now)
    place_audit = AuditLog.objects.get(action="hold.place")
    assert place_audit.actor == staff
    assert place_audit.metadata["hold_id"] == placed.pk
    assert place_audit.metadata["bib_id"] == bib.id
    assert place_audit.metadata["member_no"] == "M1"

    # Siapkan item di rak hold untuk hold READY milik patron pertama
    placed.status = "ready"
    placed.pickup_item = item
    placed.expires_at = timezone.localdate(now) + timedelta(days=3)
    placed.save()
    item.status = "on_hold_shelf"
    item.save()
    loan = checkout_item(
        item_id=item.id, member_no="M1", actor=staff, idempotency_key="k-hold", now=now
    )
    placed.refresh_from_db()
    assert placed.status == "fulfilled"
    assert placed.fulfilled_loan_id == loan.pk
    fulfill_audit = AuditLog.objects.get(action="hold.fulfill")
    assert fulfill_audit.actor == staff
    assert fulfill_audit.metadata["hold_id"] == placed.pk
    assert fulfill_audit.metadata["bib_id"] == bib.id
    assert fulfill_audit.metadata["member_no"] == "M1"

    # Checkin item yang dipinjam -> antrean PENDING berikutnya jadi READY dan teraudit
    other_item = Item.objects.create(bib=bib, barcode="BC-003", status="available")
    LoanPolicy.objects.filter(pk=policy.pk).update(max_items=5)
    loan2 = checkout_item(
        item_id=other_item.id, member_no="M2", actor=staff, idempotency_key="k-2", now=now
    )
    assert loan2.pk
    next_hold = Hold.objects.create(bib=bib, patron=patrons[2], status="pending", position=1)
    from circulation.services import checkin_item

    checkin_item(item_id=other_item.id, actor=staff, idempotency_key="r-2", now=now)
    next_hold.refresh_from_db()
    assert next_hold.status == "ready"
    ready_audit = AuditLog.objects.get(action="hold.ready")
    assert ready_audit.actor == staff
    assert ready_audit.metadata["hold_id"] == next_hold.pk
    assert ready_audit.metadata["member_no"] == "M3"
