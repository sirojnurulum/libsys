from datetime import date, datetime

import pytest
from django.contrib import admin
from django.contrib.auth.models import Group, Permission, User
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.template.loader import render_to_string
from django.test import Client, RequestFactory
from django.utils import timezone

from core.models import AuditLog
from core.roles import ensure_roles
from ill.models import IllRequest
from ill.services import (
    IllError,
    cancel_request,
    create_request,
    mark_received,
    mark_returned,
    mark_shipped,
)
from patrons.models import Patron, PatronRestriction

# Daftar codename permission default model ILL yang dipakai helper staf.
DEFAULT_ILL_CODENAMES = (
    "view_illrequest",
    "add_illrequest",
    "change_illrequest",
)

# Waktu acuan timezone-aware (WIB) untuk pengujian transisi status.
NOW1 = timezone.make_aware(datetime(2026, 12, 17, 9, 0))
NOW2 = timezone.make_aware(datetime(2026, 12, 18, 10, 0))
NOW3 = timezone.make_aware(datetime(2026, 12, 19, 11, 0))
NOW4 = timezone.make_aware(datetime(2026, 12, 30, 12, 0))


def make_patron(member_no="M1", *, is_active=True, expires=date(2027, 12, 31)):
    # Buat akun user + profil Patron untuk pengujian.
    email = f"{member_no.lower()}@example.id"
    user = User.objects.create_user(member_no, email=email, password="x")
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=f"Anggota {member_no}",
        email=email,
        category="general",
        is_active=is_active,
        membership_expires_at=expires,
    )


def grant_ill_perms(user, *codenames):
    # Beri permission app ill tertentu lalu kembalikan user segar (cache bersih).
    perms = Permission.objects.filter(
        content_type__app_label="ill", codename__in=codenames
    )
    user.user_permissions.add(*perms)
    return User.objects.get(pk=user.pk)


def ill_staff(username="staf_ill", *codenames):
    # Buat staf dengan permission ILL; tanpa argumen beri semua permission alur utama.
    user = User.objects.create_user(username, password="x", is_staff=True)
    return grant_ill_perms(user, *(codenames or DEFAULT_ILL_CODENAMES))


@pytest.mark.django_db
def test_create_request_defaults_and_audit():
    patron = make_patron("M001")
    actor = User.objects.create_user("pustakawan_ill", password="x", is_staff=True)

    req = create_request(
        patron_id=patron.pk,
        title="  Pemrograman Python Modern  ",
        author="Budi Santoso",
        isbn="978-602-001",
        lender_name="Perpustakaan Nasional",
        notes="Pinjam antar perpustakaan",
        actor=actor,
        now=NOW1,
    )

    assert req.status == "requested"
    assert req.title == "Pemrograman Python Modern"
    assert req.author == "Budi Santoso"
    assert req.isbn == "978-602-001"
    assert req.lender_name == "Perpustakaan Nasional"
    assert req.notes == "Pinjam antar perpustakaan"
    assert req.patron_id == patron.pk
    assert req.created_by == actor
    assert req.requested_at == NOW1
    assert req.shipped_at is None
    assert req.received_at is None
    assert req.due_date is None
    assert req.returned_at is None

    entry = AuditLog.objects.get(action="ill.create")
    assert entry.actor == actor
    assert entry.entity_type == "ill.illrequest"
    assert entry.entity_id == str(req.pk)
    assert entry.metadata["patron_id"] == patron.pk
    assert entry.metadata["title"] == "Pemrograman Python Modern"


@pytest.mark.django_db
def test_create_request_validation_errors():
    actor = User.objects.create_user("pustakawan_validasi", password="x", is_staff=True)
    good = make_patron("M001")

    # Patron tidak ditemukan.
    with pytest.raises(IllError) as exc:
        create_request(patron_id=999999, title="Buku", actor=actor, now=NOW1)
    assert exc.value.code == "patron_not_found"

    # Judul kosong / hanya spasi.
    for bad_title in ("", "   "):
        with pytest.raises(IllError) as exc:
            create_request(patron_id=good.pk, title=bad_title, actor=actor, now=NOW1)
        assert exc.value.code == "invalid_title"

    # Patron nonaktif.
    inactive = make_patron("M002", is_active=False)
    with pytest.raises(IllError) as exc:
        create_request(patron_id=inactive.pk, title="Buku", actor=actor, now=NOW1)
    assert exc.value.code == "patron_inactive"

    # Keanggotaan kedaluwarsa (sebelum tanggal lokal hari ini).
    expired = make_patron("M003", expires=date(2026, 12, 16))
    with pytest.raises(IllError) as exc:
        create_request(patron_id=expired.pk, title="Buku", actor=actor, now=NOW1)
    assert exc.value.code == "patron_expired"

    # Patron terkena restriksi aktif.
    restricted = make_patron("M004")
    PatronRestriction.objects.create(patron=restricted, reason="Buku belum dikembalikan")
    with pytest.raises(IllError) as exc:
        create_request(patron_id=restricted.pk, title="Buku", actor=actor, now=NOW1)
    assert exc.value.code == "patron_restricted"

    assert IllRequest.objects.count() == 0
    assert AuditLog.objects.filter(action="ill.create").count() == 0


@pytest.mark.django_db
def test_state_machine_ship_receive_return_and_timestamps():
    patron = make_patron("M010")
    actor = User.objects.create_user("pustakawan_alur", password="x", is_staff=True)
    req = create_request(
        patron_id=patron.pk, title="Buku Langka", actor=actor, now=NOW1
    )

    # Menerima langsung dari status requested ditolak (harus shipped dulu).
    with pytest.raises(IllError) as exc:
        mark_received(req.pk, actor=actor, due_date=date(2027, 1, 5), now=NOW3)
    assert exc.value.code == "invalid_status"

    # requested -> shipped.
    req = mark_shipped(req.pk, actor=actor, now=NOW2)
    assert req.status == "shipped"
    assert req.shipped_at == NOW2
    assert req.received_at is None
    entry = AuditLog.objects.get(action="ill.ship", entity_id=str(req.pk))
    assert entry.actor == actor
    assert entry.entity_type == "ill.illrequest"
    assert entry.metadata["previous_status"] == "requested"

    # Kirim ulang ditolak.
    with pytest.raises(IllError) as exc:
        mark_shipped(req.pk, actor=actor, now=NOW2)
    assert exc.value.code == "invalid_status"

    # Tanggal jatuh tempo wajib ada dan tidak boleh sebelum tanggal lokal diterima.
    for bad_due in (None, date(2026, 12, 18), "bukan-tanggal"):
        with pytest.raises(IllError) as exc:
            mark_received(req.pk, actor=actor, due_date=bad_due, now=NOW3)
        assert exc.value.code == "invalid_due_date"
    req.refresh_from_db()
    assert req.status == "shipped"
    assert req.received_at is None
    assert req.due_date is None

    # shipped -> received dengan due_date sama dengan tanggal diterima (boleh).
    req = mark_received(
        req.pk, actor=actor, due_date=date(2026, 12, 19), now=NOW3
    )
    assert req.status == "received"
    assert req.received_at == NOW3
    assert req.due_date == date(2026, 12, 19)
    entry = AuditLog.objects.get(action="ill.receive", entity_id=str(req.pk))
    assert entry.actor == actor
    assert entry.metadata["due_date"] == "2026-12-19"

    # received -> returned.
    req = mark_returned(req.pk, actor=actor, now=NOW4)
    assert req.status == "returned"
    assert req.returned_at == NOW4
    entry = AuditLog.objects.get(action="ill.return", entity_id=str(req.pk))
    assert entry.actor == actor
    assert entry.entity_type == "ill.illrequest"

    # Kembalikan ulang ditolak.
    with pytest.raises(IllError) as exc:
        mark_returned(req.pk, actor=actor, now=NOW4)
    assert exc.value.code == "invalid_status"

    assert AuditLog.objects.filter(entity_id=str(req.pk), action__startswith="ill.").count() == 4


@pytest.mark.django_db
def test_cancel_transitions_and_invalid_transitions():
    patron = make_patron("M020")
    actor = User.objects.create_user("pustakawan_batal", password="x", is_staff=True)

    # Batal dari requested berhasil.
    r1 = create_request(patron_id=patron.pk, title="Buku 1", actor=actor, now=NOW1)
    r1 = cancel_request(r1.pk, actor=actor, now=NOW2)
    assert r1.status == "cancelled"
    entry = AuditLog.objects.get(action="ill.cancel", entity_id=str(r1.pk))
    assert entry.actor == actor
    assert entry.metadata["previous_status"] == "requested"

    # Semua transisi lanjutan dari cancelled ditolak.
    for call in (
        lambda: cancel_request(r1.pk, actor=actor, now=NOW2),
        lambda: mark_shipped(r1.pk, actor=actor, now=NOW2),
        lambda: mark_received(r1.pk, actor=actor, due_date=date(2027, 1, 5), now=NOW2),
        lambda: mark_returned(r1.pk, actor=actor, now=NOW2),
    ):
        with pytest.raises(IllError) as exc:
            call()
        assert exc.value.code == "invalid_status"

    # Batal dari shipped berhasil.
    r2 = create_request(patron_id=patron.pk, title="Buku 2", actor=actor, now=NOW1)
    mark_shipped(r2.pk, actor=actor, now=NOW2)
    r2 = cancel_request(r2.pk, actor=actor, now=NOW3)
    assert r2.status == "cancelled"
    entry = AuditLog.objects.get(action="ill.cancel", entity_id=str(r2.pk))
    assert entry.metadata["previous_status"] == "shipped"

    # Batal dari received / returned ditolak.
    r3 = create_request(patron_id=patron.pk, title="Buku 3", actor=actor, now=NOW1)
    mark_shipped(r3.pk, actor=actor, now=NOW2)
    mark_received(r3.pk, actor=actor, due_date=date(2027, 1, 5), now=NOW3)
    with pytest.raises(IllError) as exc:
        cancel_request(r3.pk, actor=actor, now=NOW4)
    assert exc.value.code == "invalid_status"
    mark_returned(r3.pk, actor=actor, now=NOW4)
    with pytest.raises(IllError) as exc:
        cancel_request(r3.pk, actor=actor, now=NOW4)
    assert exc.value.code == "invalid_status"

    # Pengembalian dari shipped (belum received) ditolak.
    r4 = create_request(patron_id=patron.pk, title="Buku 4", actor=actor, now=NOW1)
    mark_shipped(r4.pk, actor=actor, now=NOW2)
    with pytest.raises(IllError) as exc:
        mark_returned(r4.pk, actor=actor, now=NOW3)
    assert exc.value.code == "invalid_status"

    # Id tidak ada -> request_not_found pada semua aksi.
    for call in (
        lambda: mark_shipped(999999, actor=actor, now=NOW1),
        lambda: mark_received(999999, actor=actor, due_date=date(2027, 1, 5), now=NOW1),
        lambda: mark_returned(999999, actor=actor, now=NOW1),
        lambda: cancel_request(999999, actor=actor, now=NOW1),
    ):
        with pytest.raises(IllError) as exc:
            call()
        assert exc.value.code == "request_not_found"

    assert AuditLog.objects.filter(action="ill.cancel").count() == 2


@pytest.mark.django_db
def test_model_constraints_fk_protect_ordering_and_admin():
    patron = make_patron("M030")
    actor = User.objects.create_user("pustakawan_model", password="x", is_staff=True)

    # due_date tanpa received_at ditolak constraint database.
    with pytest.raises(IntegrityError), transaction.atomic():
        IllRequest.objects.create(
            patron=patron, title="Tanpa diterima", due_date=date(2027, 1, 5), created_by=actor
        )
    # received_at tanpa due_date diperbolehkan (constraint hanya due_date -> received_at).
    ok = IllRequest.objects.create(
        patron=patron, title="Diterima tanpa due", received_at=NOW3, created_by=actor
    )
    assert ok.pk is not None

    first = create_request(patron_id=patron.pk, title="Urut 1", actor=actor, now=NOW1)
    second = create_request(patron_id=patron.pk, title="Urut 2", actor=actor, now=NOW2)
    ordered = list(IllRequest.objects.filter(pk__in=[first.pk, second.pk]))
    assert [item.pk for item in ordered] == [second.pk, first.pk]
    assert ordered[0].status == "requested"

    # Menghapus patron yang punya permintaan ILL dilindungi FK PROTECT.
    with pytest.raises(ProtectedError):
        patron.delete()

    # Model terdaftar di admin Django.
    assert IllRequest in admin.site._registry

    # Peta status Indonesia.
    assert dict(IllRequest.Status.choices) == {
        "requested": "Diminta",
        "shipped": "Dikirim",
        "received": "Diterima",
        "returned": "Dikembalikan",
        "cancelled": "Dibatalkan",
    }


@pytest.mark.django_db
def test_views_permissions_member_403_404_405_and_csrf(client):
    patron = make_patron("M040")
    plain = User.objects.create_user("staf_biasa", password="x", is_staff=True)
    req = create_request(patron_id=patron.pk, title="Buku Izin", actor=plain, now=NOW1)

    urls = {
        "list": "/staf/ill/",
        "create": "/staf/ill/baru/",
        "detail": f"/staf/ill/{req.pk}/",
        "ship": f"/staf/ill/{req.pk}/kirim/",
        "receive": f"/staf/ill/{req.pk}/terima/",
        "return": f"/staf/ill/{req.pk}/kembalikan/",
        "cancel": f"/staf/ill/{req.pk}/batal/",
    }

    # Staf tanpa permission ILL -> 403 di semua halaman & aksi.
    client.force_login(plain)
    assert client.get(urls["list"]).status_code == 403
    assert client.get(urls["create"]).status_code == 403
    assert client.get(urls["detail"]).status_code == 403
    for action in ("ship", "receive", "return", "cancel"):
        assert client.post(urls[action]).status_code == 403
    # POST create juga 403.
    assert client.post(urls["create"], {"patron": patron.pk, "title": "X"}).status_code == 403

    # Anggota (bukan staf) -> 403.
    member = User.objects.create_user("anggota_biasa", password="x", is_staff=False)
    client.force_login(member)
    assert client.get(urls["list"]).status_code == 403
    assert client.get(urls["detail"]).status_code == 403
    assert client.post(urls["ship"]).status_code == 403

    # Staf hanya lihat: boleh list/detail, ditolak create & aksi.
    viewer = ill_staff("hanya_lihat", "view_illrequest")
    client.force_login(viewer)
    assert client.get(urls["list"]).status_code == 200
    assert client.get(urls["detail"]).status_code == 200
    assert client.get(urls["create"]).status_code == 403
    for action in ("ship", "receive", "return", "cancel"):
        assert client.post(urls[action]).status_code == 403

    # Staf lengkap.
    staff = ill_staff("staf_lengkap")
    client.force_login(staff)

    # 404 untuk pk tidak ada.
    assert client.get("/staf/ill/999999/").status_code == 404
    for action in ("kirim", "terima", "kembalikan", "batal"):
        assert client.post(f"/staf/ill/999999/{action}/").status_code == 404

    # 405 untuk metode GET pada endpoint aksi.
    assert client.get(urls["ship"]).status_code == 405
    assert client.get(urls["receive"]).status_code == 405
    assert client.get(urls["return"]).status_code == 405
    assert client.get(urls["cancel"]).status_code == 405

    # CSRF: POST tanpa token dari client yang memeriksa CSRF ditolak 403.
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(staff)
    resp = csrf_client.post(urls["ship"])
    assert resp.status_code == 403
    assert IllRequest.objects.get(pk=req.pk).status == "requested"


@pytest.mark.django_db
def test_roles_pustakawan_and_admin_get_ill_perms(client):
    ensure_roles()
    ill_codenames = set(
        Permission.objects.filter(content_type__app_label="ill").values_list(
            "codename", flat=True
        )
    )
    assert {"view_illrequest", "add_illrequest", "change_illrequest"} <= ill_codenames

    # Pustakawan & Admin mendapat SEMUA permission ILL.
    pustakawan = Group.objects.get(name="Pustakawan")
    assert (
        set(
            pustakawan.permissions.filter(
                content_type__app_label="ill"
            ).values_list("codename", flat=True)
        )
        == ill_codenames
    )
    admin_group = Group.objects.get(name="Admin")
    assert (
        admin_group.permissions.filter(content_type__app_label="ill").count()
        == len(ill_codenames)
    )

    # Petugas Sirkulasi tidak mendapat permission ILL.
    sirkulasi = Group.objects.get(name="Petugas Sirkulasi")
    assert sirkulasi.permissions.filter(content_type__app_label="ill").count() == 0

    # User Pustakawan bisa membuka halaman ILL; Petugas Sirkulasi ditolak 403.
    user_pustakawan = User.objects.create_user("pustakawan_peran", password="x", is_staff=True)
    user_pustakawan.groups.add(pustakawan)
    client.force_login(User.objects.get(pk=user_pustakawan.pk))
    assert client.get("/staf/ill/").status_code == 200
    assert client.get("/staf/ill/baru/").status_code == 200

    user_sirkulasi = User.objects.create_user("sirkulasi_peran", password="x", is_staff=True)
    user_sirkulasi.groups.add(sirkulasi)
    client.force_login(User.objects.get(pk=user_sirkulasi.pk))
    assert client.get("/staf/ill/").status_code == 403
    assert client.get("/staf/ill/baru/").status_code == 403


@pytest.mark.django_db
def test_views_list_filter_form_workflow_and_indonesian_messages(client):
    active = make_patron("M050")
    inactive = make_patron("M051", is_active=False)
    restricted = make_patron("M052")
    PatronRestriction.objects.create(patron=restricted, reason="Denda belum lunas")
    staff = ill_staff("staf_ui_ill")
    client.force_login(staff)

    # Halaman daftar kosong menampilkan pesan Indonesia & tautan buat.
    resp = client.get("/staf/ill/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="ill-create-link"' in html
    assert "Belum ada permintaan ILL." in html
    assert 'data-testid="ill-nav-requests"' in html

    # Form buat: select anggota aktif saja + data-testid.
    resp = client.get("/staf/ill/baru/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="ill-patron-select"' in html
    assert 'data-testid="ill-title-input"' in html
    assert 'data-testid="ill-create-submit-button"' in html
    assert "Anggota M050" in html
    assert "Anggota M051" not in html
    assert "Anggota M052" in html

    # Validasi form: judul kosong & patron kosong -> 200 pesan Indonesia.
    resp = client.post("/staf/ill/baru/", {"patron": active.pk, "title": "   "})
    assert resp.status_code == 200
    assert "Judul permintaan ILL wajib diisi." in resp.content.decode()
    resp = client.post("/staf/ill/baru/", {"patron": "", "title": "Buku"})
    assert resp.status_code == 200
    assert "Anggota wajib dipilih." in resp.content.decode()
    # Patron nonaktif ditolak form.
    resp = client.post("/staf/ill/baru/", {"patron": inactive.pk, "title": "Buku"})
    assert resp.status_code == 200
    html = resp.content.decode()
    assert "Anggota tidak valid." in html
    # Patron terkena restriksi -> pesan domain Indonesia.
    resp = client.post("/staf/ill/baru/", {"patron": restricted.pk, "title": "Buku"})
    assert resp.status_code == 200
    assert "Anggota sedang terkena restriksi." in resp.content.decode()
    assert IllRequest.objects.count() == 0

    # Buat permintaan valid -> redirect ke detail + audit.
    resp = client.post(
        "/staf/ill/baru/",
        {
            "patron": active.pk,
            "title": "Buku Antar Perpustakaan",
            "author": "Penulis",
            "isbn": "978-999",
            "lender_name": "Perpustakaan Kota",
            "notes": "Catatan uji",
        },
        follow=True,
    )
    assert resp.status_code == 200
    req = IllRequest.objects.get(title="Buku Antar Perpustakaan")
    assert req.status == "requested"
    assert req.patron_id == active.pk
    assert req.created_by == staff
    assert req.author == "Penulis"
    assert req.isbn == "978-999"
    assert req.lender_name == "Perpustakaan Kota"
    assert req.notes == "Catatan uji"
    assert "Permintaan ILL berhasil dibuat." in resp.content.decode()
    assert AuditLog.objects.filter(action="ill.create", entity_id=str(req.pk)).exists()

    detail_url = f"/staf/ill/{req.pk}/"

    # Detail requested: tombol kirim & batal ada; tombol terima/kembali belum ada.
    html = client.get(detail_url).content.decode()
    assert 'data-testid="ill-status"' in html
    assert "Diminta" in html
    assert 'data-testid="ill-ship-button"' in html
    assert 'data-testid="ill-cancel-button"' in html
    assert 'data-testid="ill-receive-button"' not in html
    assert 'data-testid="ill-return-button"' not in html

    # Daftar & filter status.
    resp = client.get("/staf/ill/?status=requested")
    html = resp.content.decode()
    assert resp.status_code == 200
    assert "Buku Antar Perpustakaan" in html
    assert 'data-testid="ill-request-row"' in html
    assert 'data-testid="ill-request-detail-link"' in html
    resp = client.get("/staf/ill/?status=shipped")
    assert "Buku Antar Perpustakaan" not in resp.content.decode()

    # Kirim permintaan -> shipped.
    resp = client.post(f"{detail_url}kirim/", follow=True)
    assert resp.status_code == 200
    req.refresh_from_db()
    assert req.status == "shipped"
    assert req.shipped_at is not None
    assert "Permintaan ILL ditandai dikirim." in resp.content.decode()
    html = resp.content.decode()
    assert 'data-testid="ill-due-date-input"' in html
    assert 'data-testid="ill-receive-button"' in html
    assert 'data-testid="ill-cancel-button"' in html
    assert 'data-testid="ill-ship-button"' not in html

    # Terima tanpa tanggal jatuh tempo -> pesan Indonesia, status tetap shipped.
    resp = client.post(f"{detail_url}terima/", {"due_date": ""}, follow=True)
    assert resp.status_code == 200
    assert "Tanggal jatuh tempo wajib diisi." in resp.content.decode()
    req.refresh_from_db()
    assert req.status == "shipped"

    # Terima dengan tanggal lampau -> pesan domain Indonesia, status tetap shipped.
    resp = client.post(f"{detail_url}terima/", {"due_date": "2020-01-01"}, follow=True)
    assert resp.status_code == 200
    assert "Tanggal jatuh tempo tidak valid atau sudah lewat." in resp.content.decode()
    req.refresh_from_db()
    assert req.status == "shipped"
    assert req.due_date is None

    # Terima dengan tanggal valid -> received.
    resp = client.post(f"{detail_url}terima/", {"due_date": "2027-01-15"}, follow=True)
    assert resp.status_code == 200
    req.refresh_from_db()
    assert req.status == "received"
    assert req.received_at is not None
    assert req.due_date == date(2027, 1, 15)
    assert "Permintaan ILL ditandai diterima." in resp.content.decode()
    html = resp.content.decode()
    assert 'data-testid="ill-return-button"' in html
    assert 'data-testid="ill-cancel-button"' not in html
    assert 'data-testid="ill-receive-button"' not in html

    # Kembalikan -> returned.
    resp = client.post(f"{detail_url}kembalikan/", follow=True)
    assert resp.status_code == 200
    req.refresh_from_db()
    assert req.status == "returned"
    assert req.returned_at is not None
    assert "Permintaan ILL ditandai dikembalikan." in resp.content.decode()
    html = resp.content.decode()
    assert 'data-testid="ill-return-button"' not in html
    assert 'data-testid="ill-cancel-button"' not in html

    # Aksi tidak valid -> pesan Indonesia, status tetap returned.
    resp = client.post(f"{detail_url}batal/", follow=True)
    assert resp.status_code == 200
    assert "Status permintaan ILL tidak mengizinkan aksi ini." in resp.content.decode()
    req.refresh_from_db()
    assert req.status == "returned"

    # Batal dari requested lewat tombol -> cancelled.
    req2 = create_request(
        patron_id=active.pk, title="Buku Dibatalkan", actor=staff, now=NOW2
    )
    resp = client.post(f"/staf/ill/{req2.pk}/batal/", follow=True)
    assert resp.status_code == 200
    assert "Permintaan ILL dibatalkan." in resp.content.decode()
    req2.refresh_from_db()
    assert req2.status == "cancelled"

    # Filter status tidak dikenal diabaikan (menampilkan semua).
    resp = client.get("/staf/ill/?status=ngawur")
    assert resp.status_code == 200
    assert "Buku Dibatalkan" in resp.content.decode()


@pytest.mark.django_db
def test_nav_ill_partial_gated_by_permissions():
    rf = RequestFactory()

    no_perm = User.objects.create_user("tanpa_izin_ill", password="x", is_staff=True)
    req = rf.get("/")
    req.user = no_perm
    html = render_to_string("staff/_nav_ill.html", request=req)
    assert 'data-testid="ill-nav-requests"' not in html

    create_only = ill_staff("hanya_tambah_ill", "add_illrequest")
    req.user = create_only
    html = render_to_string("staff/_nav_ill.html", request=req)
    assert 'data-testid="ill-nav-requests"' not in html

    viewer = ill_staff("hanya_lihat_nav", "view_illrequest")
    req.user = viewer
    html = render_to_string("staff/_nav_ill.html", request=req)
    assert 'data-testid="ill-nav-requests"' in html

    full = ill_staff("nav_lengkap_ill")
    req.user = full
    html = render_to_string("staff/_nav_ill.html", request=req)
    assert 'data-testid="ill-nav-requests"' in html
