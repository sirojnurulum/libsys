from datetime import date, datetime

import pytest
from django.contrib import admin
from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.test import Client
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.models import LoanPolicy
from circulation.services import checkout_item, renew_loan
from core.models import AuditLog
from core.roles import ensure_roles
from patrons.models import Patron
from reserves.models import Course, CourseReserve
from reserves.services import (
    ReserveError,
    active_reserve_for_item,
    add_reserve_item,
    create_course,
    remove_reserve_item,
    update_course,
)

# Daftar codename permission default app reserves yang dipakai helper staf.
DEFAULT_RESERVE_CODENAMES = (
    "view_course",
    "add_course",
    "change_course",
    "delete_course",
    "view_coursereserve",
    "add_coursereserve",
    "change_coursereserve",
    "delete_coursereserve",
)


def grant_reserve_perms(user, *codenames):
    # Beri permission app reserves tertentu lalu kembalikan instance user segar (cache bersih).
    perms = Permission.objects.filter(
        content_type__app_label="reserves", codename__in=codenames
    )
    user.user_permissions.add(*perms)
    return User.objects.get(pk=user.pk)


def reserve_staff(username="staf_reserve", *codenames):
    # Buat staf dengan permission reserves; tanpa argumen beri semua permission alur utama.
    user = User.objects.create_user(username, password="x", is_staff=True)
    return grant_reserve_perms(user, *(codenames or DEFAULT_RESERVE_CODENAMES))


def make_item(barcode="BC-001"):
    # Helper: buat satu bibliografi + eksemplar fisik dengan barcode tertentu.
    bib = BibliographicRecord.objects.create(title=f"Judul {barcode}")
    return Item.objects.create(bib=bib, barcode=barcode)


# ---------------------------------------------------------------------------
# Service: course CRUD + audit
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_course_service_crud_and_audit():
    actor = reserve_staff()

    course = create_course(
        code=" IF101 ",
        name=" Pengantar Ilmu Perpustakaan ",
        instructor="Dr. Budi",
        department="Ilmu Informasi",
        semester="Ganjil 2026",
        actor=actor,
    )
    assert course.code == "IF101"
    assert course.name == "Pengantar Ilmu Perpustakaan"
    assert course.instructor == "Dr. Budi"
    assert course.department == "Ilmu Informasi"
    assert course.semester == "Ganjil 2026"
    assert course.is_active is True
    assert course.created_at is not None
    assert course.updated_at is not None

    entry = AuditLog.objects.get(action="course.create", entity_id=str(course.pk))
    assert entry.actor == actor
    assert entry.entity_type == "reserves.course"
    assert entry.metadata["code"] == "IF101"
    assert entry.metadata["name"] == "Pengantar Ilmu Perpustakaan"

    # Kode duplikat, kode kosong, dan nama kosong ditolak dengan kode domain.
    with pytest.raises(ReserveError) as exc:
        create_course(code="IF101", name="Mata Kuliah Lain", actor=actor)
    assert exc.value.code == "duplicate_code"

    with pytest.raises(ReserveError) as exc:
        create_course(code="   ", name="Tanpa Kode", actor=actor)
    assert exc.value.code == "code_required"

    with pytest.raises(ReserveError) as exc:
        create_course(code="IF102", name="   ", actor=actor)
    assert exc.value.code == "name_required"

    # Update mengubah field dan tercatat di audit (kode sendiri tidak dianggap duplikat).
    updated = update_course(
        course.pk,
        code="IF101",
        name="Pengantar Ilmu Perpustakaan (Revisi)",
        instructor="Dr. Sari",
        department="Ilmu Informasi",
        semester="Genap 2026",
        is_active=False,
        actor=actor,
    )
    assert updated.name == "Pengantar Ilmu Perpustakaan (Revisi)"
    assert updated.instructor == "Dr. Sari"
    assert updated.semester == "Genap 2026"
    assert updated.is_active is False
    assert AuditLog.objects.filter(action="course.update", entity_id=str(course.pk)).exists()

    # Update dengan kode milik course lain ditolak; course tak dikenal juga ditolak.
    create_course(code="IF102", name="Katalogisasi", actor=actor)
    with pytest.raises(ReserveError) as exc:
        update_course(
            course.pk, code="IF102", name="Revisi Bentrok", actor=actor
        )
    assert exc.value.code == "duplicate_code"

    with pytest.raises(ReserveError) as exc:
        update_course(999999, code="IF999", name="Tidak Ada", actor=actor)
    assert exc.value.code == "course_not_found"

    # Ordering default: name lalu id.
    create_course(code="ZZ001", name="Alfabet", actor=actor)
    create_course(code="ZZ002", name="Beta", actor=actor)
    names = list(Course.objects.values_list("name", flat=True))
    assert names == sorted(names)


# ---------------------------------------------------------------------------
# Service: reserve item add/remove + validasi + audit
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_add_remove_reserve_item_validation_and_audit():
    actor = reserve_staff()
    course = create_course(code="MK201", name="Manajemen Koleksi", actor=actor)
    item = make_item("BC-RES-1")
    other_item = make_item("BC-RES-2")

    reserve = add_reserve_item(course.pk, item.pk, 2, actor)
    assert reserve.course_id == course.pk
    assert reserve.item_id == item.pk
    assert reserve.loan_days == 2
    assert reserve.is_active is True
    assert reserve.added_by == actor

    entry = AuditLog.objects.get(action="reserve.add", entity_id=str(reserve.pk))
    assert entry.actor == actor
    assert entry.entity_type == "reserves.coursereserve"
    assert entry.metadata["course_id"] == course.pk
    assert entry.metadata["item_id"] == item.pk
    assert entry.metadata["loan_days"] == 2

    # Duplikat eksemplar pada mata kuliah yang sama ditolak.
    with pytest.raises(ReserveError) as exc:
        add_reserve_item(course.pk, item.pk, 3, actor)
    assert exc.value.code == "already_reserved"

    # Eksemplar tidak ada.
    with pytest.raises(ReserveError) as exc:
        add_reserve_item(course.pk, 999999, 2, actor)
    assert exc.value.code == "reserve_item_not_found"

    # Lama pinjam harus 1..30.
    for bad_days in (0, 31, -1):
        with pytest.raises(ReserveError) as exc:
            add_reserve_item(course.pk, other_item.pk, bad_days, actor)
        assert exc.value.code == "invalid_loan_days"

    # Mata kuliah tidak ada.
    with pytest.raises(ReserveError) as exc:
        add_reserve_item(999999, other_item.pk, 2, actor)
    assert exc.value.code == "course_not_found"

    # Eksemplar yang sama boleh dicadangkan di mata kuliah lain.
    course2 = create_course(code="MK202", name="Layanan Referensi", actor=actor)
    other_reserve = add_reserve_item(course2.pk, item.pk, 1, actor)
    assert other_reserve.loan_days == 1

    # Hapus reserve item + audit.
    remove_reserve_item(other_reserve.pk, actor)
    assert not CourseReserve.objects.filter(pk=other_reserve.pk).exists()
    entry = AuditLog.objects.get(action="reserve.remove")
    assert entry.actor == actor
    assert entry.entity_type == "reserves.coursereserve"
    assert entry.entity_id == str(other_reserve.pk)
    assert entry.metadata["course_id"] == course2.pk
    assert entry.metadata["item_id"] == item.pk

    with pytest.raises(ReserveError) as exc:
        remove_reserve_item(other_reserve.pk, actor)
    assert exc.value.code == "reserve_not_found"


# ---------------------------------------------------------------------------
# Service: active_reserve_for_item memilih loan_days aktif terkecil
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_active_reserve_for_item_picks_shortest_active_loan_days():
    actor = reserve_staff()
    item = make_item("BC-ACT-1")
    no_reserve_item = make_item("BC-ACT-2")

    course_long = create_course(code="PJ1", name="Panjang", actor=actor)
    course_short = create_course(code="PD1", name="Pendek", actor=actor)
    course_inactive = create_course(code="PN1", name="Nonaktif", is_active=False, actor=actor)
    reserve_long = add_reserve_item(course_long.pk, item.pk, 5, actor)
    reserve_short = add_reserve_item(course_short.pk, item.pk, 2, actor)
    add_reserve_item(course_inactive.pk, item.pk, 1, actor)

    # Mata kuliah nonaktif (loan_days 1) diabaikan; dipilih reserve aktif terpendek (2 hari).
    picked = active_reserve_for_item(item)
    assert picked.pk == reserve_short.pk
    assert active_reserve_for_item(item, now=timezone.now()).pk == reserve_short.pk

    # Reserve berstatus nonaktif diabaikan.
    reserve_short.is_active = False
    reserve_short.save(update_fields=["is_active"])
    assert active_reserve_for_item(item).pk == reserve_long.pk

    # Semua reserve nonaktif -> tidak ada reserve aktif.
    reserve_long.is_active = False
    reserve_long.save(update_fields=["is_active"])
    assert active_reserve_for_item(item) is None

    # Item tanpa reserve -> None; parameter now tetap diterima.
    assert active_reserve_for_item(no_reserve_item) is None


# ---------------------------------------------------------------------------
# Integrasi sirkulasi: due date dibatasi loan_days course reserve
# ---------------------------------------------------------------------------


def _make_checkout_env():
    # Helper: siapkan staf, anggota, bibliografi, kebijakan pinjam 7 hari.
    staff = User.objects.create_user("staf_sirk", password="x", is_staff=True)
    user = User.objects.create_user("R001", email="r1@example.id", password="x")
    patron = Patron.objects.create(
        user=user,
        member_no="R001",
        full_name="Rina",
        email="r1@example.id",
        category="general",
        membership_expires_at=date(2027, 12, 31),
    )
    bib = BibliographicRecord.objects.create(title="Buku Course Reserve")
    policy = LoanPolicy.objects.create(
        patron_category="general",
        item_type="book",
        loan_days=7,
        renewal_days=3,
        max_items=5,
        max_renewals=2,
        block_fine_threshold_cents=0,
        block_overdue_count=0,
    )
    return staff, patron, bib, policy


@pytest.mark.django_db
def test_checkout_due_date_capped_by_course_reserve_loan_days():
    staff, patron, bib, policy = _make_checkout_env()
    reserved_item = Item.objects.create(bib=bib, barcode="BC-CR-1")
    normal_item = Item.objects.create(bib=bib, barcode="BC-CR-2")
    long_reserve_item = Item.objects.create(bib=bib, barcode="BC-CR-3")
    inactive_reserve_item = Item.objects.create(bib=bib, barcode="BC-CR-4")

    course = create_course(code="MK301", name="Praktikum", actor=staff)
    add_reserve_item(course.pk, reserved_item.pk, 2, staff)
    add_reserve_item(course.pk, long_reserve_item.pk, 20, staff)
    inactive_reserve = add_reserve_item(course.pk, inactive_reserve_item.pk, 1, staff)
    inactive_reserve.is_active = False
    inactive_reserve.save(update_fields=["is_active"])

    now = timezone.make_aware(datetime(2026, 12, 17, 9, 0))

    # Item dengan course reserve 2 hari -> jatuh tempo 2 hari (bukan 7 hari kebijakan).
    loan_reserved = checkout_item(
        item_id=reserved_item.id,
        member_no=patron.member_no,
        actor=staff,
        idempotency_key="cr-k1",
        now=now,
    )
    assert loan_reserved.due_at == date(2026, 12, 19)

    # Item tanpa reserve aktif -> tetap memakai 7 hari kebijakan.
    loan_normal = checkout_item(
        item_id=normal_item.id,
        member_no=patron.member_no,
        actor=staff,
        idempotency_key="cr-k2",
        now=now,
    )
    assert loan_normal.due_at == date(2026, 12, 24)

    # Reserve 20 hari tidak memperpanjang kebijakan -> tetap 7 hari.
    loan_long = checkout_item(
        item_id=long_reserve_item.id,
        member_no=patron.member_no,
        actor=staff,
        idempotency_key="cr-k3",
        now=now,
    )
    assert loan_long.due_at == date(2026, 12, 24)

    # Reserve nonaktif tidak membatasi -> tetap 7 hari.
    loan_inactive = checkout_item(
        item_id=inactive_reserve_item.id,
        member_no=patron.member_no,
        actor=staff,
        idempotency_key="cr-k4",
        now=now,
    )
    assert loan_inactive.due_at == date(2026, 12, 24)

    # Perpanjangan juga dibatasi reserve loan_days (min renewal_days 3 vs reserve 2).
    renewed = renew_loan(
        loan_id=loan_reserved.pk,
        actor=staff,
        now=timezone.make_aware(datetime(2026, 12, 18, 9, 0)),
    )
    assert renewed.due_at == date(2026, 12, 20)


# ---------------------------------------------------------------------------
# View staf: CRUD course + kelola reserve item
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_course_views_crud_and_reserve_items(client):
    staff = reserve_staff()
    client.force_login(staff)
    item = make_item("BC-VIEW-1")

    # Halaman daftar course kosong + tautan tambah.
    resp = client.get("/staf/reserve/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="reserve-course-add-link"' in html
    assert "Belum ada mata kuliah." in html

    # Form tambah punya label & data-testid Indonesia.
    resp = client.get("/staf/reserve/baru/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="reserve-course-code-input"' in html
    assert 'data-testid="reserve-course-name-input"' in html
    assert 'data-testid="reserve-course-instructor-input"' in html
    assert 'data-testid="reserve-course-department-input"' in html
    assert 'data-testid="reserve-course-semester-input"' in html
    assert 'data-testid="reserve-course-active-checkbox"' in html
    assert 'data-testid="reserve-course-submit-button"' in html
    assert "Kode mata kuliah" in html

    # Validasi kode kosong -> 200 + pesan Indonesia, tidak membuat data.
    resp = client.post("/staf/reserve/baru/", {"code": "   ", "name": "Tanpa Kode"})
    assert resp.status_code == 200
    assert "Kode mata kuliah wajib diisi." in resp.content.decode()
    assert Course.objects.count() == 0

    # Validasi nama kosong.
    resp = client.post("/staf/reserve/baru/", {"code": "MK-V1", "name": "   "})
    assert resp.status_code == 200
    assert "Nama mata kuliah wajib diisi." in resp.content.decode()
    assert Course.objects.count() == 0

    # Buat course baru.
    resp = client.post(
        "/staf/reserve/baru/",
        {
            "code": "MK-V1",
            "name": "Literasi Informasi",
            "instructor": "Ibu Dewi",
            "department": "Perpustakaan",
            "semester": "Ganjil",
            "is_active": "on",
        },
    )
    assert resp.status_code == 302
    course = Course.objects.get(code="MK-V1")
    assert resp.url == f"/staf/reserve/{course.pk}/"
    assert course.name == "Literasi Informasi"
    assert course.instructor == "Ibu Dewi"
    assert course.department == "Perpustakaan"
    assert course.semester == "Ganjil"
    assert course.is_active is True
    assert AuditLog.objects.filter(action="course.create", entity_id=str(course.pk)).exists()

    # Kode duplikat via view -> 200 + pesan Indonesia.
    resp = client.post(
        "/staf/reserve/baru/",
        {"code": "MK-V1", "name": "Duplikat", "is_active": "on"},
    )
    assert resp.status_code == 200
    assert "Kode mata kuliah sudah dipakai." in resp.content.decode()
    assert Course.objects.count() == 1

    # Detail course menampilkan form tambah eksemplar (user punya izin change_course).
    resp = client.get(f"/staf/reserve/{course.pk}/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert "Literasi Informasi" in html
    assert 'data-testid="reserve-item-barcode-input"' in html
    assert 'data-testid="reserve-item-loan-days-input"' in html
    assert 'data-testid="reserve-item-add-button"' in html
    assert "Belum ada eksemplar cadangan." in html

    # Tambah eksemplar ke course.
    resp = client.post(
        f"/staf/reserve/{course.pk}/tambah/",
        {"item_barcode": "BC-VIEW-1", "loan_days": "2"},
    )
    assert resp.status_code == 302
    reserve = CourseReserve.objects.get(course=course, item=item)
    assert reserve.loan_days == 2
    assert reserve.added_by == staff
    assert AuditLog.objects.filter(action="reserve.add", entity_id=str(reserve.pk)).exists()

    # Detail menampilkan baris reserve + tombol hapus.
    resp = client.get(f"/staf/reserve/{course.pk}/")
    html = resp.content.decode()
    assert 'data-testid="reserve-item-row"' in html
    assert "BC-VIEW-1" in html
    assert 'data-testid="reserve-item-remove-button"' in html

    # Duplikat eksemplar ditolak dengan pesan Indonesia.
    resp = client.post(
        f"/staf/reserve/{course.pk}/tambah/",
        {"item_barcode": "BC-VIEW-1", "loan_days": "3"},
        follow=True,
    )
    assert "Eksemplar sudah terdaftar pada mata kuliah ini." in resp.content.decode()

    # Barcode tidak dikenal ditolak.
    resp = client.post(
        f"/staf/reserve/{course.pk}/tambah/",
        {"item_barcode": "TIDAK-ADA", "loan_days": "2"},
        follow=True,
    )
    assert "Eksemplar tidak ditemukan." in resp.content.decode()

    # Lama pinjam di luar 1..30 ditolak.
    resp = client.post(
        f"/staf/reserve/{course.pk}/tambah/",
        {"item_barcode": "BC-VIEW-1", "loan_days": "31"},
        follow=True,
    )
    assert "Lama pinjam harus antara 1 dan 30 hari." in resp.content.decode()
    assert Course.objects.get(pk=course.pk).reserves.count() == 1

    # Ubah course.
    resp = client.get(f"/staf/reserve/{course.pk}/ubah/")
    assert resp.status_code == 200
    assert 'data-testid="reserve-course-code-input"' in resp.content.decode()
    resp = client.post(
        f"/staf/reserve/{course.pk}/ubah/",
        {
            "code": "MK-V1",
            "name": "Literasi Informasi Lanjut",
            "instructor": "Ibu Dewi",
            "department": "Perpustakaan",
            "semester": "Genap",
            "is_active": "on",
        },
    )
    assert resp.status_code == 302
    course.refresh_from_db()
    assert course.name == "Literasi Informasi Lanjut"
    assert course.semester == "Genap"
    assert AuditLog.objects.filter(action="course.update", entity_id=str(course.pk)).exists()

    # Ubah course dengan kode milik course lain ditolak.
    other_course = create_course(code="MK-V2", name="Course Lain", actor=staff)
    resp = client.post(
        f"/staf/reserve/{other_course.pk}/ubah/",
        {"code": "MK-V1", "name": "Bentrok", "is_active": "on"},
    )
    assert resp.status_code == 200
    assert "Kode mata kuliah sudah dipakai." in resp.content.decode()
    other_course.refresh_from_db()
    assert other_course.code == "MK-V2"

    # Hapus eksemplar dari course.
    resp = client.post(f"/staf/reserve/eksemplar/{reserve.pk}/hapus/")
    assert resp.status_code == 302
    assert not CourseReserve.objects.filter(pk=reserve.pk).exists()
    assert AuditLog.objects.filter(action="reserve.remove", entity_id=str(reserve.pk)).exists()


# ---------------------------------------------------------------------------
# View staf: permission 403, 404, 405, CSRF
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_course_views_permissions_404_405_and_csrf():
    actor = reserve_staff("staf_pembuat")
    course = create_course(code="MK-P1", name="Matkul Izin", actor=actor)
    item = make_item("BC-PERM-1")
    make_item("BC-PERM-2")
    reserve = add_reserve_item(course.pk, item.pk, 2, actor)

    # Tanpa login -> redirect ke halaman login staf.
    anon = Client()
    assert anon.get("/staf/reserve/").status_code == 302
    assert anon.get("/staf/reserve/baru/").status_code == 302
    assert anon.get(f"/staf/reserve/{course.pk}/").status_code == 302
    assert anon.get(f"/staf/reserve/{course.pk}/ubah/").status_code == 302
    assert anon.post(f"/staf/reserve/{course.pk}/tambah/").status_code == 302
    assert anon.post(f"/staf/reserve/eksemplar/{reserve.pk}/hapus/").status_code == 302

    # Staf tanpa permission reserves -> 403 di semua halaman & aksi.
    plain = User.objects.create_user("staf_tanpa_izin", password="x", is_staff=True)
    client = Client()
    client.force_login(plain)
    assert client.get("/staf/reserve/").status_code == 403
    assert client.get("/staf/reserve/baru/").status_code == 403
    assert client.get(f"/staf/reserve/{course.pk}/").status_code == 403
    assert client.get(f"/staf/reserve/{course.pk}/ubah/").status_code == 403
    assert (
        client.post(
            f"/staf/reserve/{course.pk}/tambah/",
            {"item_barcode": item.barcode, "loan_days": "2"},
        ).status_code
        == 403
    )
    assert client.post(f"/staf/reserve/eksemplar/{reserve.pk}/hapus/").status_code == 403

    # Staf hanya dengan view_course: boleh lihat daftar & detail, aksi lain 403.
    viewer = reserve_staff("staf_lihat_saja", "view_course")
    client.force_login(viewer)
    assert client.get("/staf/reserve/").status_code == 200
    resp = client.get(f"/staf/reserve/{course.pk}/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="reserve-item-add-button"' not in html
    assert 'data-testid="reserve-item-remove-button"' not in html
    assert client.get("/staf/reserve/baru/").status_code == 403
    assert client.get(f"/staf/reserve/{course.pk}/ubah/").status_code == 403
    assert (
        client.post(
            f"/staf/reserve/{course.pk}/tambah/",
            {"item_barcode": item.barcode, "loan_days": "2"},
        ).status_code
        == 403
    )
    assert client.post(f"/staf/reserve/eksemplar/{reserve.pk}/hapus/").status_code == 403

    # Objek tidak ditemukan -> 404; metode salah untuk aksi -> 405.
    editor = reserve_staff("staf_editor")
    client.force_login(editor)
    assert client.get("/staf/reserve/999999/").status_code == 404
    assert client.get("/staf/reserve/999999/ubah/").status_code == 404
    assert (
        client.post(
            "/staf/reserve/999999/tambah/",
            {"item_barcode": item.barcode, "loan_days": "2"},
        ).status_code
        == 404
    )
    assert client.post("/staf/reserve/eksemplar/999999/hapus/").status_code == 404
    assert client.get(f"/staf/reserve/{course.pk}/tambah/").status_code == 405
    assert client.get(f"/staf/reserve/eksemplar/{reserve.pk}/hapus/").status_code == 405

    # CSRF: POST tanpa token ditolak 403, dengan token dari halaman detail berhasil.
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(editor)
    resp = csrf_client.post(
        f"/staf/reserve/{course.pk}/tambah/",
        {"item_barcode": item.barcode, "loan_days": "2"},
    )
    assert resp.status_code == 403
    assert CourseReserve.objects.filter(course=course, item=item).count() == 1
    resp = csrf_client.get(f"/staf/reserve/{course.pk}/")
    assert resp.status_code == 200
    csrf_token = resp.cookies["csrftoken"].value
    resp = csrf_client.post(
        f"/staf/reserve/{course.pk}/tambah/",
        {
            "item_barcode": "BC-PERM-2",
            "loan_days": "2",
            "csrfmiddlewaretoken": csrf_token,
        },
    )
    assert resp.status_code == 302
    assert CourseReserve.objects.filter(
        course=course, item__barcode="BC-PERM-2"
    ).exists()


# ---------------------------------------------------------------------------
# Halaman publik course reserve
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_public_course_reserves_only_active_with_availability(client):
    actor = reserve_staff()
    bib = BibliographicRecord.objects.create(title="Buku Reserve Publik")
    item_available = Item.objects.create(bib=bib, barcode="BC-PUB-A", status="available")
    item_on_loan = Item.objects.create(bib=bib, barcode="BC-PUB-L", status="on_loan")
    item_hidden = Item.objects.create(bib=bib, barcode="BC-PUB-H", status="available")

    active_course = create_course(code="PUB1", name="Kursus Publik Aktif", actor=actor)
    add_reserve_item(active_course.pk, item_available.pk, 2, actor)
    add_reserve_item(active_course.pk, item_on_loan.pk, 3, actor)
    hidden_reserve = add_reserve_item(active_course.pk, item_hidden.pk, 4, actor)
    hidden_reserve.is_active = False
    hidden_reserve.save(update_fields=["is_active"])

    inactive_course = create_course(
        code="PUB2", name="Kursus Publik Nonaktif", is_active=False, actor=actor
    )
    add_reserve_item(inactive_course.pk, item_available.pk, 1, actor)

    empty_course = create_course(code="PUB3", name="Kursus Tanpa Cadangan", actor=actor)
    empty_reserve = add_reserve_item(
        empty_course.pk, make_item("BC-PUB-E").pk, 2, actor
    )
    empty_reserve.is_active = False
    empty_reserve.save(update_fields=["is_active"])

    resp = client.get("/reserve/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="reserve-public-course"' in html
    assert "Kursus Publik Aktif" in html
    assert "Kursus Publik Nonaktif" not in html
    assert "Kursus Tanpa Cadangan" not in html
    assert "BC-PUB-A" in html
    assert "BC-PUB-L" in html
    assert "BC-PUB-H" not in html
    assert "Tersedia" in html
    assert "Dipinjam" in html


# ---------------------------------------------------------------------------
# Batasan database, validator, admin, peran, navigasi
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_constraints_validator_and_cascade_protect():
    actor = reserve_staff()
    course = create_course(code="MK-C1", name="Constraint", actor=actor)
    item = make_item("BC-CON-1")
    reserve = add_reserve_item(course.pk, item.pk, 2, actor)

    # UniqueConstraint (course, item).
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            CourseReserve.objects.create(course=course, item=item, loan_days=2)

    # CheckConstraint loan_days >= 1.
    other_item = make_item("BC-CON-2")
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            CourseReserve.objects.create(course=course, item=other_item, loan_days=0)

    # Validator MinValueValidator(1) pada model.
    invalid = CourseReserve(course=course, item=other_item, loan_days=0)
    with pytest.raises(ValidationError) as exc:
        invalid.full_clean()
    assert "loan_days" in exc.value.message_dict

    # Item dilindungi PROTECT selama masih dipakai course reserve.
    with pytest.raises(ProtectedError):
        with transaction.atomic():
            item.delete()
    assert Item.objects.filter(pk=item.pk).exists()

    # Course dihapus -> reserve item ikut terhapus (CASCADE).
    course.delete()
    assert not CourseReserve.objects.filter(pk=reserve.pk).exists()

    # Model terdaftar di admin Django.
    assert Course in admin.site._registry
    assert CourseReserve in admin.site._registry


@pytest.mark.django_db
def test_nav_partial_gated_by_view_course_permission(client):
    viewer = reserve_staff("staf_nav_lihat", "view_course")
    client.force_login(viewer)
    resp = client.get("/staf/")
    assert resp.status_code == 200
    assert 'data-testid="reserves-nav-courses"' in resp.content.decode()

    plain = User.objects.create_user("staf_nav_biasa", password="x", is_staff=True)
    client.force_login(plain)
    resp = client.get("/staf/")
    assert resp.status_code == 200
    assert 'data-testid="reserves-nav-courses"' not in resp.content.decode()


@pytest.mark.django_db
def test_pustakawan_gets_reserves_perms_and_petugas_sirkulasi_forbidden(client):
    groups = ensure_roles()
    reserve_app_perms = set(
        Permission.objects.filter(content_type__app_label="reserves").values_list(
            "codename", flat=True
        )
    )
    assert reserve_app_perms == set(DEFAULT_RESERVE_CODENAMES)

    pustakawan_perms = set(
        groups["Pustakawan"].permissions.filter(
            content_type__app_label="reserves"
        ).values_list("codename", flat=True)
    )
    assert pustakawan_perms == reserve_app_perms

    sirkulasi_perms = groups["Petugas Sirkulasi"].permissions.filter(
        content_type__app_label="reserves"
    )
    assert not sirkulasi_perms.exists()

    course = Course.objects.create(code="MK-ROLE", name="Role Test")

    sirkulasi = User.objects.create_user("petugas_sirk", password="x", is_staff=True)
    sirkulasi.groups.add(groups["Petugas Sirkulasi"])
    client.force_login(sirkulasi)
    assert client.get("/staf/reserve/").status_code == 403

    pustakawan = User.objects.create_user("pustakawan_res", password="x", is_staff=True)
    pustakawan.groups.add(groups["Pustakawan"])
    client.force_login(pustakawan)
    assert client.get("/staf/reserve/").status_code == 200
    assert client.get(f"/staf/reserve/{course.pk}/").status_code == 200
