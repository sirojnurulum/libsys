import pytest
from django.contrib.auth.models import Group, Permission, User
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.test import Client, RequestFactory

from acquisitions.models import PurchaseOrder, PurchaseOrderLine, Vendor
from acquisitions.services import (
    AcquisitionError,
    add_line,
    cancel_order,
    create_purchase_order,
    mark_ordered,
    receive_order,
    remove_line,
    update_line,
    update_purchase_order,
)
from catalog.models import BibliographicRecord, Item
from core.models import AuditLog
from core.roles import ensure_roles

# Daftar codename permission default model akuisisi yang dipakai helper staf.
DEFAULT_ACQ_CODENAMES = (
    "view_vendor",
    "add_vendor",
    "change_vendor",
    "view_purchaseorder",
    "add_purchaseorder",
    "change_purchaseorder",
    "add_purchaseorderline",
    "change_purchaseorderline",
    "delete_purchaseorderline",
)


def grant_acq_perms(user, *codenames):
    # Beri permission app acquisitions tertentu lalu kembalikan instance user segar (cache bersih).
    perms = Permission.objects.filter(
        content_type__app_label="acquisitions", codename__in=codenames
    )
    user.user_permissions.add(*perms)
    return User.objects.get(pk=user.pk)


def acq_staff(username="staf_akuisisi", *codenames):
    # Buat staf dengan permission akuisisi; tanpa argumen beri semua permission alur utama.
    user = User.objects.create_user(username, password="x", is_staff=True)
    return grant_acq_perms(user, *(codenames or DEFAULT_ACQ_CODENAMES))


@pytest.mark.django_db
def test_vendor_crud_views_and_audit(client):
    staff = acq_staff()
    client.force_login(staff)

    # Halaman daftar vendor menampilkan tautan tambah.
    resp = client.get("/staf/akuisisi/vendor/")
    assert resp.status_code == 200
    assert 'data-testid="acquisition-vendor-add-link"' in resp.content.decode()

    # Form tambah punya label Indonesia & data-testid.
    resp = client.get("/staf/akuisisi/vendor/tambah/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="acquisition-vendor-name-input"' in html
    assert "Nama vendor" in html

    # Validasi nama kosong -> 200 + pesan Indonesia, tidak membuat data.
    resp = client.post("/staf/akuisisi/vendor/tambah/", {"name": "   "})
    assert resp.status_code == 200
    assert "Nama vendor wajib diisi." in resp.content.decode()
    assert Vendor.objects.count() == 0

    # Buat vendor baru.
    resp = client.post(
        "/staf/akuisisi/vendor/tambah/",
        {
            "name": "Toko Buku Nusantara",
            "contact_person": "Bu Sari",
            "email": "sari@toko.example",
            "phone": "0812",
            "address": "Jl. Merdeka 1",
            "is_active": "on",
        },
    )
    assert resp.status_code == 302
    assert resp.url == "/staf/akuisisi/vendor/"
    vendor = Vendor.objects.get(name="Toko Buku Nusantara")
    assert vendor.contact_person == "Bu Sari"
    assert vendor.email == "sari@toko.example"
    assert vendor.phone == "0812"
    assert vendor.address == "Jl. Merdeka 1"
    assert vendor.is_active is True

    entry = AuditLog.objects.get(action="vendor.create")
    assert entry.actor == staff
    assert entry.entity_type == "acquisitions.vendor"
    assert entry.entity_id == str(vendor.pk)
    assert entry.metadata == {"name": "Toko Buku Nusantara"}

    # Daftar menampilkan vendor + tautan ubah.
    html = client.get("/staf/akuisisi/vendor/").content.decode()
    assert "Toko Buku Nusantara" in html
    assert 'data-testid="acquisition-vendor-edit-link"' in html

    # Form ubah terisi data lama.
    resp = client.get(f"/staf/akuisisi/vendor/{vendor.pk}/ubah/")
    assert resp.status_code == 200
    assert "Toko Buku Nusantara" in resp.content.decode()

    # Ubah vendor; checkbox is_active tidak dikirim -> False.
    resp = client.post(
        f"/staf/akuisisi/vendor/{vendor.pk}/ubah/",
        {
            "name": "Toko Buku Nusantara Baru",
            "contact_person": "Pak Budi",
            "email": "",
            "phone": "0813",
            "address": "",
        },
    )
    assert resp.status_code == 302
    assert resp.url == "/staf/akuisisi/vendor/"
    vendor.refresh_from_db()
    assert vendor.name == "Toko Buku Nusantara Baru"
    assert vendor.is_active is False
    entry = AuditLog.objects.get(action="vendor.update")
    assert entry.actor == staff
    assert entry.entity_id == str(vendor.pk)
    assert entry.metadata == {"name": "Toko Buku Nusantara Baru"}


@pytest.mark.django_db
def test_po_draft_lines_totals_and_draft_only_guard():
    vendor = Vendor.objects.create(name="Vendor A")
    actor = User.objects.create_user("pustakawan", password="x", is_staff=True)

    order = create_purchase_order(
        actor=actor, vendor_id=vendor.pk, number="PO-2026-001", notes="Tahap 1"
    )
    assert order.status == "draft"
    assert order.created_by == actor
    assert order.order_date is not None
    assert order.total_cents == 0
    entry = AuditLog.objects.get(action="purchase_order.create")
    assert entry.actor == actor
    assert entry.entity_type == "acquisitions.purchaseorder"
    assert entry.entity_id == str(order.pk)

    # Nomor duplikat ditolak dengan kode domain.
    with pytest.raises(AcquisitionError) as exc:
        create_purchase_order(actor=actor, vendor_id=vendor.pk, number="PO-2026-001")
    assert exc.value.code == "duplicate_number"

    # Update draf berhasil & tercatat audit.
    order = update_purchase_order(
        order.pk,
        actor=actor,
        vendor_id=vendor.pk,
        number="PO-2026-001B",
        order_date=order.order_date,
        expected_date="2027-01-10",
        notes="Revisi",
    )
    assert order.number == "PO-2026-001B"
    assert str(order.expected_date) == "2027-01-10"
    assert order.notes == "Revisi"
    assert AuditLog.objects.filter(
        action="purchase_order.update", entity_id=str(order.pk)
    ).exists()

    # Tambah dua baris; total dihitung dari baris.
    line1 = add_line(
        order.pk, actor=actor, title="Buku A", isbn="978-1", quantity=2, unit_price_cents=15000
    )
    line2 = add_line(order.pk, actor=actor, title="Buku B", quantity=1, unit_price_cents=50000)
    assert line1.line_total_cents == 30000
    assert line2.line_total_cents == 50000
    assert order.total_cents == 80000
    assert AuditLog.objects.filter(action="purchase_order.line_add").count() == 2

    # Update baris hanya mengubah field yang dikirim; total ikut berubah.
    line1 = update_line(line1.pk, actor=actor, quantity=3, unit_price_cents=10000)
    assert line1.quantity == 3
    assert line1.unit_price_cents == 10000
    assert line1.title == "Buku A"
    assert line1.line_total_cents == 30000
    assert order.total_cents == 80000
    assert AuditLog.objects.filter(
        action="purchase_order.line_update", entity_id=str(order.pk)
    ).exists()

    # Hapus baris.
    remove_line(line2.pk, actor=actor)
    assert not PurchaseOrderLine.objects.filter(pk=line2.pk).exists()
    assert order.total_cents == 30000
    assert AuditLog.objects.filter(
        action="purchase_order.line_remove", entity_id=str(order.pk)
    ).exists()

    # Setelah dipesan, semua operasi khusus draf ditolak tanpa mengubah data.
    mark_ordered(order.pk, actor)
    order.refresh_from_db()
    calls = [
        lambda: update_purchase_order(
            order.pk,
            actor=actor,
            vendor_id=vendor.pk,
            number="PO-2026-001C",
            order_date=order.order_date,
        ),
        lambda: add_line(order.pk, actor=actor, title="Buku C", quantity=1, unit_price_cents=1000),
        lambda: update_line(line1.pk, actor=actor, quantity=9),
        lambda: remove_line(line1.pk, actor=actor),
    ]
    for call in calls:
        with pytest.raises(AcquisitionError) as exc:
            call()
        assert exc.value.code == "invalid_status"
    order.refresh_from_db()
    assert order.status == "ordered"
    assert order.number == "PO-2026-001B"
    assert PurchaseOrderLine.objects.filter(order=order).count() == 1


@pytest.mark.django_db
def test_line_validation_domain_errors():
    vendor = Vendor.objects.create(name="V")
    actor = User.objects.create_user("user_validasi", password="x", is_staff=True)
    order = create_purchase_order(actor=actor, vendor_id=vendor.pk, number="PO-VAL")

    with pytest.raises(AcquisitionError) as exc:
        add_line(order.pk, actor=actor, title="   ")
    assert exc.value.code == "title_required"

    with pytest.raises(AcquisitionError) as exc:
        add_line(order.pk, actor=actor, title="Buku", quantity=0)
    assert exc.value.code == "invalid_quantity"

    with pytest.raises(AcquisitionError) as exc:
        add_line(order.pk, actor=actor, title="Buku", unit_price_cents=-5)
    assert exc.value.code == "invalid_price"

    with pytest.raises(AcquisitionError) as exc:
        add_line(order.pk, actor=actor, title="Buku", bib_id=999999)
    assert exc.value.code == "bib_not_found"

    with pytest.raises(AcquisitionError) as exc:
        create_purchase_order(actor=actor, vendor_id=999999, number="PO-TANPA-VENDOR")
    assert exc.value.code == "vendor_not_found"

    assert PurchaseOrderLine.objects.count() == 0
    assert PurchaseOrder.objects.count() == 1


@pytest.mark.django_db
def test_po_status_transitions_and_audit():
    vendor = Vendor.objects.create(name="V")
    actor = User.objects.create_user("pustakawan2", password="x", is_staff=True)

    draft = create_purchase_order(actor=actor, vendor_id=vendor.pk, number="PO-1")
    add_line(draft.pk, actor=actor, title="Buku", quantity=1, unit_price_cents=1000)

    ordered = mark_ordered(draft.pk, actor)
    assert ordered.status == "ordered"
    assert ordered.ordered_by == actor
    entry = AuditLog.objects.get(action="purchase_order.order", entity_id=str(ordered.pk))
    assert entry.actor == actor
    assert entry.metadata["line_count"] == 1
    assert entry.metadata["total_cents"] == 1000

    # Pesan ulang ditolak.
    with pytest.raises(AcquisitionError) as exc:
        mark_ordered(draft.pk, actor)
    assert exc.value.code == "invalid_status"

    # Batalkan pesanan berstatus ordered.
    cancelled = cancel_order(ordered.pk, actor)
    assert cancelled.status == "cancelled"
    entry = AuditLog.objects.get(action="purchase_order.cancel", entity_id=str(ordered.pk))
    assert entry.actor == actor
    assert entry.metadata["previous_status"] == "ordered"

    # Batal ulang ditolak.
    with pytest.raises(AcquisitionError) as exc:
        cancel_order(ordered.pk, actor)
    assert exc.value.code == "invalid_status"

    # Draf juga bisa dibatalkan, tetapi tidak bisa diterima/dipesan setelah batal.
    draft2 = create_purchase_order(actor=actor, vendor_id=vendor.pk, number="PO-2")
    assert cancel_order(draft2.pk, actor).status == "cancelled"
    with pytest.raises(AcquisitionError) as exc:
        receive_order(draft2.pk, actor)
    assert exc.value.code == "invalid_status"
    with pytest.raises(AcquisitionError) as exc:
        mark_ordered(draft2.pk, actor)
    assert exc.value.code == "invalid_status"


@pytest.mark.django_db
def test_receive_order_creates_bib_items_with_unique_barcodes_and_guards_repeat():
    vendor = Vendor.objects.create(name="V")
    actor = User.objects.create_user("pustakawan3", password="x", is_staff=True)
    existing_bib = BibliographicRecord.objects.create(title="Buku Lama", isbn="978-111")

    order = create_purchase_order(actor=actor, vendor_id=vendor.pk, number="2026-001")
    line_existing = add_line(
        order.pk,
        actor=actor,
        title="Buku Lama",
        isbn="978-111",
        quantity=2,
        unit_price_cents=20000,
    )
    line_new = add_line(
        order.pk,
        actor=actor,
        title="Buku Baru",
        isbn="978-222",
        quantity=3,
        unit_price_cents=10000,
    )
    line_no_isbn = add_line(
        order.pk,
        actor=actor,
        title="Buku Tanpa ISBN",
        quantity=1,
        unit_price_cents=5000,
    )
    mark_ordered(order.pk, actor)

    # Barcode kandidat pertama sudah dipakai item lama -> penerimaan wajib memilih barcode unik lain.
    Item.objects.create(
        bib=existing_bib, barcode=f"PO-{order.number}-{line_existing.pk}-1"
    )
    before_ids = list(Item.objects.values_list("pk", flat=True))
    before_bibs = BibliographicRecord.objects.count()

    received = receive_order(order.pk, actor)
    assert received.status == "received"
    assert received.received_by == actor
    assert PurchaseOrderLine.objects.get(pk=line_existing.pk).received_quantity == 2
    assert PurchaseOrderLine.objects.get(pk=line_new.pk).received_quantity == 3
    assert PurchaseOrderLine.objects.get(pk=line_no_isbn.pk).received_quantity == 1
    assert PurchaseOrderLine.objects.get(pk=line_new.pk).bib_id == BibliographicRecord.objects.get(isbn="978-222").pk

    created_items = list(Item.objects.exclude(pk__in=before_ids))
    assert len(created_items) == 6
    barcodes = [item.barcode for item in created_items]
    assert len(set(barcodes)) == 6
    assert all(barcode.startswith(f"PO-{order.number}-") for barcode in barcodes)
    assert all(item.item_type == "book" and item.status == "available" for item in created_items)

    # Bib lama (ISBN cocok) dipakai ulang; bib baru dibuat untuk ISBN baru dan judul tanpa ISBN.
    new_bib = BibliographicRecord.objects.get(isbn="978-222")
    assert new_bib.title == "Buku Baru"
    title_bib = BibliographicRecord.objects.get(title="Buku Tanpa ISBN")
    assert BibliographicRecord.objects.filter(isbn="978-111").count() == 1
    assert BibliographicRecord.objects.count() == before_bibs + 2
    assert sum(1 for item in created_items if item.bib_id == existing_bib.pk) == 2
    assert sum(1 for item in created_items if item.bib_id == new_bib.pk) == 3
    assert sum(1 for item in created_items if item.bib_id == title_bib.pk) == 1

    entry = AuditLog.objects.get(action="purchase_order.receive", entity_id=str(order.pk))
    assert entry.actor == actor
    assert entry.entity_type == "acquisitions.purchaseorder"
    assert entry.metadata["items_created"] == 6
    assert entry.metadata["lines"] == 3
    assert entry.metadata["bibs_created"] == 2
    assert "received_at" in entry.metadata

    # Terima ulang ditolak; tidak ada item/bib/audit baru (guard status).
    total_items = Item.objects.count()
    total_bibs = BibliographicRecord.objects.count()
    with pytest.raises(AcquisitionError) as exc:
        receive_order(order.pk, actor)
    assert exc.value.code == "invalid_status"
    assert Item.objects.count() == total_items
    assert BibliographicRecord.objects.count() == total_bibs
    assert (
        AuditLog.objects.filter(action="purchase_order.receive", entity_id=str(order.pk)).count()
        == 1
    )

    # Pesanan yang sudah diterima tidak bisa dibatalkan.
    with pytest.raises(AcquisitionError) as exc:
        cancel_order(order.pk, actor)
    assert exc.value.code == "invalid_status"


@pytest.mark.django_db
def test_line_check_constraints_rejected_by_database():
    vendor = Vendor.objects.create(name="V")
    order = PurchaseOrder.objects.create(vendor=vendor, number="PO-CONSTRAINT")

    cases = [
        {"quantity": 0, "unit_price_cents": 100, "received_quantity": 0},
        {"quantity": 1, "unit_price_cents": -1, "received_quantity": 0},
        {"quantity": 2, "unit_price_cents": 100, "received_quantity": 3},
        {"quantity": 2, "unit_price_cents": 100, "received_quantity": -1},
    ]
    for data in cases:
        with pytest.raises(IntegrityError), transaction.atomic():
            PurchaseOrderLine.objects.create(order=order, title="Buku", **data)
    assert PurchaseOrderLine.objects.count() == 0


@pytest.mark.django_db
def test_po_views_permissions_404_403_and_workflow(client):
    vendor = Vendor.objects.create(name="Vendor UI")

    # Staf tanpa permission akuisisi -> 403 di semua halaman & aksi.
    plain = User.objects.create_user("staf_biasa", password="x", is_staff=True)
    order0 = create_purchase_order(actor=plain, vendor_id=vendor.pk, number="PO-SEC")
    client.force_login(plain)
    assert client.get("/staf/akuisisi/vendor/").status_code == 403
    assert client.get("/staf/akuisisi/vendor/tambah/").status_code == 403
    assert client.get("/staf/akuisisi/pesanan/").status_code == 403
    assert client.get(f"/staf/akuisisi/pesanan/{order0.pk}/").status_code == 403
    assert client.post(f"/staf/akuisisi/pesanan/{order0.pk}/pesan/").status_code == 403
    assert client.post(f"/staf/akuisisi/pesanan/{order0.pk}/terima/").status_code == 403
    assert client.post(f"/staf/akuisisi/pesanan/{order0.pk}/batal/").status_code == 403
    assert client.get("/staf/akuisisi/pesanan/tambah/").status_code == 403

    # Staf berizin.
    staff = acq_staff("staf_ui")
    client.force_login(staff)

    resp = client.get("/staf/akuisisi/pesanan/")
    assert resp.status_code == 200
    assert 'data-testid="acquisition-po-create-link"' in resp.content.decode()

    # 404 untuk pk yang tidak ada.
    assert client.get("/staf/akuisisi/pesanan/999999/").status_code == 404
    assert client.get("/staf/akuisisi/pesanan/999999/ubah/").status_code == 404
    assert client.post("/staf/akuisisi/pesanan/999999/pesan/").status_code == 404
    assert client.post("/staf/akuisisi/pesanan/999999/terima/").status_code == 404
    assert client.post("/staf/akuisisi/pesanan/999999/batal/").status_code == 404
    assert client.post("/staf/akuisisi/pesanan/999999/baris/tambah/").status_code == 404
    assert client.get("/staf/akuisisi/pesanan/999999/terima/").status_code == 405

    # Form tambah PO.
    resp = client.get("/staf/akuisisi/pesanan/tambah/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="acquisition-po-vendor-select"' in html
    assert 'data-testid="acquisition-po-number-input"' in html

    resp = client.post(
        "/staf/akuisisi/pesanan/tambah/",
        {
            "vendor": vendor.pk,
            "number": "PO-UI-1",
            "order_date": "2026-12-17",
            "expected_date": "",
            "notes": "Pesanan UI",
        },
    )
    assert resp.status_code == 302
    order = PurchaseOrder.objects.get(number="PO-UI-1")
    assert resp.url == f"/staf/akuisisi/pesanan/{order.pk}/"
    assert order.created_by == staff
    assert order.notes == "Pesanan UI"

    # Nomor duplikat -> form 200 dengan pesan Indonesia.
    resp = client.post(
        "/staf/akuisisi/pesanan/tambah/",
        {"vendor": vendor.pk, "number": "PO-UI-1", "order_date": "2026-12-17"},
    )
    assert resp.status_code == 200
    assert "Nomor pesanan sudah dipakai." in resp.content.decode()
    assert PurchaseOrder.objects.filter(number="PO-UI-1").count() == 1

    # Edit draf: GET form & POST update.
    resp = client.get(f"/staf/akuisisi/pesanan/{order.pk}/ubah/")
    assert resp.status_code == 200
    assert 'data-testid="acquisition-po-vendor-select"' in resp.content.decode()
    resp = client.post(
        f"/staf/akuisisi/pesanan/{order.pk}/ubah/",
        {
            "vendor": vendor.pk,
            "number": "PO-UI-1",
            "order_date": "2026-12-17",
            "expected_date": "2026-12-31",
            "notes": "Catatan baru",
        },
    )
    assert resp.status_code == 302
    order.refresh_from_db()
    assert order.notes == "Catatan baru"
    assert str(order.expected_date) == "2026-12-31"

    # Detail draf: testid form baris + tombol aksi.
    resp = client.get(f"/staf/akuisisi/pesanan/{order.pk}/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="acquisition-po-line-title-input"' in html
    assert 'data-testid="acquisition-po-line-add-button"' in html
    assert 'data-testid="acquisition-po-order-button"' in html
    assert "PO-UI-1" in html

    # Tambah baris via POST (harga input rupiah dikonversi ke sen).
    resp = client.post(
        f"/staf/akuisisi/pesanan/{order.pk}/baris/tambah/",
        {"title": "Buku UI", "isbn": "978-UI", "quantity": "2", "unit_price_rupiah": "15000"},
    )
    assert resp.status_code == 302
    assert resp.url == f"/staf/akuisisi/pesanan/{order.pk}/"
    line = order.lines.get()
    assert line.title == "Buku UI"
    assert line.isbn == "978-UI"
    assert line.quantity == 2
    assert line.unit_price_cents == 1_500_000
    assert line.line_total_cents == 3_000_000

    # Hapus baris via POST.
    resp = client.post(f"/staf/akuisisi/pesanan/baris/{line.pk}/hapus/")
    assert resp.status_code == 302
    assert resp.url == f"/staf/akuisisi/pesanan/{order.pk}/"
    assert not PurchaseOrderLine.objects.filter(pk=line.pk).exists()

    # Tambah baris lagi lalu pesan lewat tombol.
    line2 = add_line(order.pk, actor=staff, title="Buku UI 2", quantity=1, unit_price_cents=1000)
    resp = client.post(f"/staf/akuisisi/pesanan/{order.pk}/pesan/")
    assert resp.status_code == 302
    order.refresh_from_db()
    assert order.status == "ordered"
    assert order.ordered_by == staff
    assert AuditLog.objects.filter(action="purchase_order.order", entity_id=str(order.pk)).exists()

    # Pesan ulang -> pesan error Indonesia, status tetap ordered.
    resp = client.post(f"/staf/akuisisi/pesanan/{order.pk}/pesan/", follow=True)
    assert resp.status_code == 200
    assert "Status pesanan tidak mengizinkan aksi ini." in resp.content.decode()
    order.refresh_from_db()
    assert order.status == "ordered"

    # Edit setelah dipesan tidak boleh (redirect + pesan error).
    resp = client.post(
        f"/staf/akuisisi/pesanan/{order.pk}/ubah/",
        {"vendor": vendor.pk, "number": "PO-UI-GANTI", "order_date": "2026-12-17"},
        follow=True,
    )
    assert resp.status_code == 200
    assert "Status pesanan tidak mengizinkan aksi ini." in resp.content.decode()
    order.refresh_from_db()
    assert order.number == "PO-UI-1"

    # Detail ordered: tombol terima ada, form tambah baris tidak ada.
    html = client.get(f"/staf/akuisisi/pesanan/{order.pk}/").content.decode()
    assert 'data-testid="acquisition-po-receive-button"' in html
    assert 'data-testid="acquisition-po-line-title-input"' not in html

    # Terima lewat tombol -> item dibuat dengan barcode unik.
    resp = client.post(f"/staf/akuisisi/pesanan/{order.pk}/terima/")
    assert resp.status_code == 302
    order.refresh_from_db()
    assert order.status == "received"
    assert order.received_by == staff
    assert Item.objects.filter(barcode=f"PO-{order.number}-{line2.pk}-1").exists()
    assert AuditLog.objects.filter(
        action="purchase_order.receive", entity_id=str(order.pk)
    ).exists()

    # Batal setelah diterima -> ditolak dengan pesan Indonesia.
    resp = client.post(f"/staf/akuisisi/pesanan/{order.pk}/batal/", follow=True)
    assert resp.status_code == 200
    assert "Status pesanan tidak mengizinkan aksi ini." in resp.content.decode()
    order.refresh_from_db()
    assert order.status == "received"

    # Batalkan draf lain lewat tombol -> berhasil.
    draft2 = create_purchase_order(actor=staff, vendor_id=vendor.pk, number="PO-UI-BATAL")
    resp = client.post(f"/staf/akuisisi/pesanan/{draft2.pk}/batal/")
    assert resp.status_code == 302
    draft2.refresh_from_db()
    assert draft2.status == "cancelled"


@pytest.mark.django_db
def test_po_action_and_vendor_post_require_csrf_token():
    vendor = Vendor.objects.create(name="Vendor CSRF")
    staff = acq_staff("staf_csrf")
    order = create_purchase_order(actor=staff, vendor_id=vendor.pk, number="PO-CSRF")

    # Client yang memeriksa token CSRF: POST tanpa token ditolak 403.
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(staff)

    resp = csrf_client.post("/staf/akuisisi/vendor/tambah/", {"name": "Tanpa Token"})
    assert resp.status_code == 403
    assert not Vendor.objects.filter(name="Tanpa Token").exists()

    resp = csrf_client.post(f"/staf/akuisisi/pesanan/{order.pk}/pesan/")
    assert resp.status_code == 403
    order.refresh_from_db()
    assert order.status == "draft"

    # Ambil token CSRF dari halaman detail lalu kirim POST dengan token -> sukses.
    resp = csrf_client.get(f"/staf/akuisisi/pesanan/{order.pk}/")
    assert resp.status_code == 200
    csrf_token = resp.cookies["csrftoken"].value
    resp = csrf_client.post(
        f"/staf/akuisisi/pesanan/{order.pk}/pesan/",
        {"csrfmiddlewaretoken": csrf_token},
    )
    assert resp.status_code == 302
    order.refresh_from_db()
    assert order.status == "ordered"


@pytest.mark.django_db
def test_pustakawan_gets_acquisitions_perms_and_petugas_sirkulasi_forbidden(client):
    ensure_roles()
    acq_codenames = set(
        Permission.objects.filter(content_type__app_label="acquisitions").values_list(
            "codename", flat=True
        )
    )
    assert acq_codenames

    # Pustakawan mendapat SEMUA permission akuisisi; Admin juga.
    pustakawan_group = Group.objects.get(name="Pustakawan")
    assert (
        set(
            pustakawan_group.permissions.filter(
                content_type__app_label="acquisitions"
            ).values_list("codename", flat=True)
        )
        == acq_codenames
    )
    admin_group = Group.objects.get(name="Admin")
    assert (
        admin_group.permissions.filter(content_type__app_label="acquisitions").count()
        == len(acq_codenames)
    )

    # Petugas Sirkulasi tidak mendapat permission akuisisi.
    sirkulasi_group = Group.objects.get(name="Petugas Sirkulasi")
    assert sirkulasi_group.permissions.filter(content_type__app_label="acquisitions").count() == 0

    # User Pustakawan bisa membuka halaman akuisisi.
    user_pustakawan = User.objects.create_user(
        "pustakawan_role", password="x", is_staff=True
    )
    user_pustakawan.groups.add(pustakawan_group)
    client.force_login(User.objects.get(pk=user_pustakawan.pk))
    assert client.get("/staf/akuisisi/vendor/").status_code == 200
    assert client.get("/staf/akuisisi/pesanan/").status_code == 200
    assert client.get("/staf/akuisisi/pesanan/tambah/").status_code == 200

    # User Petugas Sirkulasi ditolak 403.
    user_sirkulasi = User.objects.create_user("sirkulasi_role", password="x", is_staff=True)
    user_sirkulasi.groups.add(sirkulasi_group)
    client.force_login(User.objects.get(pk=user_sirkulasi.pk))
    assert client.get("/staf/akuisisi/vendor/").status_code == 403
    assert client.get("/staf/akuisisi/pesanan/").status_code == 403
    assert client.get("/staf/akuisisi/pesanan/tambah/").status_code == 403


@pytest.mark.django_db
def test_nav_acquisitions_partial_gated_by_permissions():
    rf = RequestFactory()

    no_perm = User.objects.create_user("tanpa_izin", password="x", is_staff=True)
    req = rf.get("/")
    req.user = no_perm
    html = render_to_string("staff/_nav_acquisitions.html", request=req)
    assert 'data-testid="acquisition-nav-vendors"' not in html
    assert 'data-testid="acquisition-nav-orders"' not in html

    vendor_only = acq_staff("hanya_vendor", "view_vendor")
    req.user = vendor_only
    html = render_to_string("staff/_nav_acquisitions.html", request=req)
    assert 'data-testid="acquisition-nav-vendors"' in html
    assert 'data-testid="acquisition-nav-orders"' not in html

    full = acq_staff("nav_lengkap")
    req.user = full
    html = render_to_string("staff/_nav_acquisitions.html", request=req)
    assert 'data-testid="acquisition-nav-vendors"' in html
    assert 'data-testid="acquisition-nav-orders"' in html
