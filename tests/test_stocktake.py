from datetime import datetime

import pytest
from django.contrib.auth.models import Group, User
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from catalog.stocktake import (
    StocktakeError,
    complete_stocktake,
    create_stocktake_session,
    scan_item,
    stocktake_summary,
)
from core.models import AuditLog
from core.roles import ensure_roles


def make_items():
    bib = BibliographicRecord.objects.create(title="Buku Opname")
    a = Item.objects.create(bib=bib, barcode="BC-A", location_code="RAK-A")
    b = Item.objects.create(bib=bib, barcode="BC-B", location_code="RAK-B")
    return bib, a, b


def make_staff(username="staf", role=None):
    staff = User.objects.create_user(username, password="x", is_staff=True)
    if role:
        ensure_roles()
        staff.groups.add(Group.objects.get(name=role))
        staff = User.objects.get(pk=staff.pk)
    return staff


@pytest.mark.django_db
def test_create_session_snapshots_expected_items_and_location_filter():
    bib, a, b = make_items()
    staff = make_staff()
    session = create_stocktake_session(name="Opname Rak A", location_code="RAK-A", actor=staff)
    assert session.status == "open"
    assert list(session.entries.values_list("item_id", "barcode", "is_expected")) == [
        (a.pk, "BC-A", True)
    ]
    all_session = create_stocktake_session(name="Opname Semua", actor=staff)
    assert all_session.entries.count() == 2
    assert set(all_session.entries.values_list("item_id", flat=True)) == {a.pk, b.pk}
    assert AuditLog.objects.filter(action="stocktake.create").count() == 2

    with pytest.raises(StocktakeError) as exc:
        create_stocktake_session(name="  ", actor=staff)
    assert exc.value.code == "invalid_name"


@pytest.mark.django_db
def test_scan_expected_duplicate_and_unexpected_barcodes():
    bib, a, b = make_items()
    staff = make_staff()
    session = create_stocktake_session(name="Opname", location_code="RAK-A", actor=staff)
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    entry = scan_item(session_id=session.pk, barcode="BC-A", actor=staff, now=now)
    assert entry.scanned_at == now
    assert entry.scanned_by == staff
    assert entry.is_expected is True
    assert AuditLog.objects.filter(action="stocktake.scan", entity_id=str(entry.pk)).exists()
    scan_audit = AuditLog.objects.get(action="stocktake.scan", entity_id=str(entry.pk))
    assert scan_audit.metadata["is_expected"] is True
    assert scan_audit.metadata["item_id"] == a.pk

    with pytest.raises(StocktakeError) as exc:
        scan_item(session_id=session.pk, barcode="BC-A", actor=staff, now=now)
    assert exc.value.code == "already_scanned"

    outside = scan_item(session_id=session.pk, barcode="BC-B", actor=staff, now=now)
    assert outside.is_expected is False
    assert outside.item_id == b.pk
    outside_audit = AuditLog.objects.get(action="stocktake.scan", entity_id=str(outside.pk))
    assert outside_audit.metadata["is_expected"] is False
    assert outside_audit.metadata["item_id"] == b.pk
    unknown = scan_item(session_id=session.pk, barcode="UNKNOWN-1", actor=staff, now=now)
    assert unknown.is_expected is False
    assert unknown.item_id is None
    assert unknown.barcode == "UNKNOWN-1"
    unknown_audit = AuditLog.objects.get(action="stocktake.scan", entity_id=str(unknown.pk))
    assert unknown_audit.metadata["is_expected"] is False
    assert unknown_audit.metadata["item_id"] is None

    with pytest.raises(StocktakeError) as exc:
        scan_item(session_id=session.pk, barcode="", actor=staff, now=now)
    assert exc.value.code == "barcode_required"


@pytest.mark.django_db
def test_complete_session_summary_and_closed_rejects_scan():
    bib, a, b = make_items()
    staff = make_staff()
    session = create_stocktake_session(name="Opname", actor=staff)
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    scan_item(session_id=session.pk, barcode="BC-A", actor=staff, now=now)
    scan_item(session_id=session.pk, barcode="EXTRA-1", actor=staff, now=now)
    summary = stocktake_summary(session)
    assert summary == {
        "expected": 2,
        "scanned_expected": 1,
        "missing": 1,
        "unexpected": 1,
        "scanned_total": 2,
    }
    completed = complete_stocktake(session_id=session.pk, actor=staff, now=now)
    assert completed.status == "completed"
    assert completed.completed_by == staff
    assert completed.completed_at == now
    audit = AuditLog.objects.get(action="stocktake.complete")
    assert audit.metadata["missing"] == 1
    assert audit.metadata["unexpected"] == 1
    assert audit.metadata["expected"] == 2
    assert audit.metadata["scanned_total"] == 2
    assert audit.metadata["location_code"] == ""
    with pytest.raises(StocktakeError) as exc:
        scan_item(session_id=session.pk, barcode="BC-B", actor=staff, now=now)
    assert exc.value.code == "session_closed"
    with pytest.raises(StocktakeError) as exc:
        complete_stocktake(session_id=session.pk, actor=staff, now=now)
    assert exc.value.code == "session_closed"
    with pytest.raises(StocktakeError) as exc:
        scan_item(session_id=99999, barcode="BC-A", actor=staff, now=now)
    assert exc.value.code == "session_not_found"


@pytest.mark.django_db
def test_stocktake_views_permissions_and_flow(client):
    bib, a, b = make_items()
    no_perm = make_staff("staf")
    client.force_login(no_perm)
    assert client.get("/staf/stock-opname/").status_code == 403
    assert client.get("/staf/stock-opname/baru/").status_code == 403
    assert client.post("/staf/stock-opname/baru/", {"name": "X"}).status_code == 403

    petugas = make_staff("sirkulasi", role="Petugas Sirkulasi")
    client.force_login(petugas)
    listing = client.get("/staf/stock-opname/")
    assert listing.status_code == 200
    assert b'data-testid="stocktake-create-link"' in listing.content
    assert b'data-testid="staff-nav-stocktake"' in listing.content

    form = client.get("/staf/stock-opname/baru/")
    assert form.status_code == 200
    assert b'data-testid="stocktake-name-input"' in form.content
    created = client.post(
        "/staf/stock-opname/baru/", {"name": "Opname UI", "location_code": "RAK-A"}
    )
    assert created.status_code == 302
    session = __import__("catalog.models", fromlist=["StocktakeSession"]).StocktakeSession.objects.get(
        name="Opname UI"
    )
    detail_url = f"/staf/stock-opname/{session.pk}/"
    detail = client.get(detail_url)
    assert detail.status_code == 200
    assert b'data-testid="stocktake-scan-input"' in detail.content
    assert b'data-testid="stocktake-summary"' in detail.content
    assert b"<h2>Belum Terpindai</h2>" in detail.content
    assert (
        b"onsubmit=\"return confirm('Selesaikan stock opname? Tindakan ini final.');\""
        in detail.content
    )

    assert client.get(f"{detail_url}scan/").status_code == 405
    scan = client.post(f"{detail_url}scan/", {"barcode": "BC-A"}, follow=True)
    assert scan.status_code == 200
    assert b"BC-A" in scan.content
    assert b'data-testid="stocktake-unexpected-list"' in scan.content
    # RAK-B item belongs to another location, so it must not leak into this session page.
    assert b"BC-B" not in client.get(detail_url).content

    assert client.post(f"{detail_url}scan/", {"barcode": "UNPA-1"}, follow=True).status_code == 200
    assert client.get(f"{detail_url}selesai/").status_code == 405
    completed = client.post(f"{detail_url}selesai/", follow=True)
    assert completed.status_code == 200
    session.refresh_from_db()
    assert session.status == "completed"
    assert b'data-testid="stocktake-completed"' in completed.content


@pytest.mark.django_db
def test_stocktake_detail_shows_missing_and_unexpected_after_complete(client):
    bib, a, b = make_items()
    petugas = make_staff("sirkulasi2", role="Petugas Sirkulasi")
    client.force_login(petugas)
    session = create_stocktake_session(name="Opname Lengkap", actor=petugas)
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    scan_item(session_id=session.pk, barcode="BC-A", actor=petugas, now=now)
    scan_item(session_id=session.pk, barcode="EXTRA-2", actor=petugas, now=now)
    complete_stocktake(session_id=session.pk, actor=petugas, now=now)
    response = client.get(f"/staf/stock-opname/{session.pk}/")
    assert response.status_code == 200
    raw = response.content.decode()
    import re
    missing_match = re.search(
        r'<ul data-testid="stocktake-missing-list">(.*?)</ul>', raw, re.DOTALL
    )
    unexpected_match = re.search(
        r'<ul data-testid="stocktake-unexpected-list">(.*?)</ul>', raw, re.DOTALL
    )
    assert missing_match and "BC-B" in missing_match.group(1)
    assert "BC-A" not in missing_match.group(1)
    assert unexpected_match and "EXTRA-2" in unexpected_match.group(1)
    assert "BC-A" in raw
    assert 'data-testid="stocktake-completed"' in raw
    assert "<h2>Tidak Ditemukan</h2>" in raw


@pytest.mark.django_db
def test_input_length_and_location_validation(client):
    bib, a, b = make_items()
    staff = make_staff("validasi")
    with pytest.raises(StocktakeError) as exc:
        create_stocktake_session(name="x" * 151, actor=staff)
    assert exc.value.code == "name_too_long"
    with pytest.raises(StocktakeError) as exc:
        create_stocktake_session(name="Ok", location_code="R" * 65, actor=staff)
    assert exc.value.code == "location_too_long"
    session = create_stocktake_session(name="Lokasi Valid", location_code="RAK-A", actor=staff)
    with pytest.raises(StocktakeError) as exc:
        scan_item(session_id=session.pk, barcode="B" * 65, actor=staff)
    assert exc.value.code == "barcode_too_long"
    with pytest.raises(StocktakeError) as exc:
        create_stocktake_session(name="Lokasi Salah", location_code="TIDAK-ADA", actor=staff)
    assert exc.value.code == "location_not_found"

    petugas = make_staff("sirkulasi", role="Petugas Sirkulasi")
    client.force_login(petugas)
    before = __import__("catalog.models", fromlist=["StocktakeSession"]).StocktakeSession.objects.count()
    long_name = client.post("/staf/stock-opname/baru/", {"name": "N" * 151})
    assert long_name.status_code == 200
    assert b"terlalu panjang" in long_name.content.lower() or b"150" in long_name.content
    bad_location = client.post(
        "/staf/stock-opname/baru/", {"name": "Sesi Salah Lokasi", "location_code": "TIDAK-ADA"}
    )
    assert bad_location.status_code == 200
    from catalog.models import StocktakeSession
    assert StocktakeSession.objects.count() == before
    form = client.get("/staf/stock-opname/baru/")
    assert b'maxlength="150"' in form.content
    assert b'maxlength="64"' in form.content
    invalid_scan = client.post(
        f"/staf/stock-opname/{session.pk}/scan/", {"barcode": "B" * 65}, follow=True
    )
    assert invalid_scan.status_code == 200
    assert b"terlalu panjang" in invalid_scan.content.lower() or b"64" in invalid_scan.content
    assert session.entries.filter(scanned_at__isnull=False).count() == 0
    detail = client.get(f"/staf/stock-opname/{session.pk}/")
    assert b'maxlength="64"' in detail.content


@pytest.mark.django_db
def test_out_of_scope_list_limited_to_same_location_items_added_after_snapshot(client):
    bib, a, b = make_items()
    petugas = make_staff("sirkulasi3", role="Petugas Sirkulasi")
    session = create_stocktake_session(name="Rak A", location_code="RAK-A", actor=petugas)
    new_a = Item.objects.create(bib=bib, barcode="BC-A2", location_code="RAK-A")
    client.force_login(petugas)
    response = client.get(f"/staf/stock-opname/{session.pk}/")
    raw = response.content.decode()
    import re
    out_match = re.search(
        r'<ul data-testid="stocktake-out-of-scope-list">(.*?)</ul>', raw, re.DOTALL
    )
    assert out_match is not None
    assert "BC-A2" in out_match.group(1)
    assert "BC-B" not in out_match.group(1)
    assert new_a.location_code == "RAK-A"


@pytest.mark.django_db
def test_detail_limits_expected_display_and_summary_counts_all():
    bib = BibliographicRecord.objects.create(title="Banyak")
    for i in range(60):
        Item.objects.create(bib=bib, barcode=f"BULK-{i:03d}", location_code="RAK-Z")
    petugas = make_staff("sirkulasi4", role="Petugas Sirkulasi")
    session = create_stocktake_session(name="Skala", location_code="RAK-Z", actor=petugas)
    from django.test import Client
    client = Client()
    client.force_login(petugas)
    response = client.get(f"/staf/stock-opname/{session.pk}/")
    assert response.status_code == 200
    assert len(response.context["expected_entries"]) == 50
    assert response.context["summary"]["expected"] == 60


@pytest.mark.django_db(transaction=True)
def test_concurrent_scan_same_barcode_only_one_succeeds():
    from concurrent.futures import ThreadPoolExecutor

    from django.db import close_old_connections

    bib, a, b = make_items()
    staff = make_staff("konkuren")
    session = create_stocktake_session(name="Konkuren", actor=staff)

    def do_scan(_):
        close_old_connections()
        try:
            scan_item(session_id=session.pk, barcode="BC-A", actor=staff)
            return "ok"
        except StocktakeError as exc:
            return exc.code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(do_scan, range(2)))
    assert sorted(results) == ["already_scanned", "ok"]
    assert session.entries.filter(barcode="BC-A", scanned_at__isnull=False).count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_scan_and_complete_are_serialized():
    from concurrent.futures import ThreadPoolExecutor

    from django.db import close_old_connections

    bib, a, b = make_items()
    staff = make_staff("konkuren2")
    session = create_stocktake_session(name="Konkuren Selesai", actor=staff)

    def do_scan(_):
        close_old_connections()
        try:
            scan_item(session_id=session.pk, barcode="BC-A", actor=staff)
            return "scanned"
        except StocktakeError as exc:
            return exc.code
        finally:
            close_old_connections()

    def do_complete(_):
        close_old_connections()
        try:
            complete_stocktake(session_id=session.pk, actor=staff)
            return "completed"
        except StocktakeError as exc:
            return exc.code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(do_scan, 1)
        f2 = pool.submit(do_complete, 2)
        results = [f1.result(), f2.result()]
    session.refresh_from_db()
    assert session.status == "completed"
    assert "completed" in results
    assert any(r in ("scanned", "session_closed") for r in results)


@pytest.mark.django_db
def test_role_matrix_and_closed_session_view_errors(client):
    bib, a, b = make_items()
    pustakawan = make_staff("pustaka", role="Pustakawan")
    client.force_login(pustakawan)
    assert client.get("/staf/stock-opname/").status_code == 200

    kiosk = make_staff("kioskuser", role="Petugas Kiosk")
    client.force_login(kiosk)
    assert client.get("/staf/stock-opname/").status_code == 403
    assert client.post("/staf/stock-opname/baru/", {"name": "X"}).status_code == 403

    anggota = User.objects.create_user("anggota_biasa", password="x")
    client.force_login(anggota)
    assert client.get("/staf/stock-opname/").status_code == 403

    petugas = make_staff("sirkulasi5", role="Petugas Sirkulasi")
    session = create_stocktake_session(name="Selesai View", actor=petugas)
    client.force_login(petugas)
    detail_url = f"/staf/stock-opname/{session.pk}/"
    complete = client.post(f"{detail_url}selesai/", follow=True)
    assert complete.status_code == 200
    assert b'data-testid="stocktake-completed"' in complete.content
    assert b'data-testid="stocktake-scan-input"' not in complete.content
    scan_after = client.post(f"{detail_url}scan/", {"barcode": "BC-A"}, follow=True)
    assert scan_after.status_code == 200
    assert b"sudah selesai" in scan_after.content.lower()
    assert b'data-testid="stocktake-scan-input"' not in scan_after.content
