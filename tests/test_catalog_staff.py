from datetime import date, timedelta
from io import BytesIO
from pathlib import Path

import pytest
from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from PIL import Image

from catalog.models import BibliographicRecord, Item
from circulation.models import Loan
from core.models import AuditLog
from patrons.models import Patron

# Daftar seluruh permission katalog yang dibutuhkan untuk CRUD staf.
CATALOG_PERMS = [
    "view_bibliographicrecord",
    "add_bibliographicrecord",
    "change_bibliographicrecord",
    "delete_bibliographicrecord",
    "view_item",
    "add_item",
    "change_item",
    "delete_item",
]


# Buat user staf dengan permission tertentu (berdasarkan codename).
def make_staff(username, *codenames):
    user = User.objects.create_user(username=username, password="rahasia123", is_staff=True)
    if codenames:
        # Ambil objek Permission sesuai codename yang diminta lalu pasang ke user.
        user.user_permissions.add(*[Permission.objects.get(codename=c) for c in codenames])
    # Muat ulang user agar cache permission ikut segar.
    return User.objects.get(pk=user.pk)


# Buat file PNG kecil valid untuk pengujian unggah sampul.
def png_upload(name="sampul.png", color="red"):
    buf = BytesIO()
    Image.new("RGB", (2, 2), color).save(buf, format="PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


# Buat data anggota beserta user login-nya (untuk uji proteksi riwayat pinjam).
def make_patron(member_no="M001"):
    user = User.objects.create_user(
        username=member_no,
        password="rahasia123",
        email=f"{member_no.lower()}@example.id",
    )
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=f"Anggota {member_no}",
        email=f"{member_no.lower()}@example.id",
        category="general",
        membership_expires_at=date(2030, 12, 31),
    )


# Fixture: arahkan MEDIA_ROOT ke folder sementara agar file unggahan tidak mengotori repo.
@pytest.fixture
def media_root(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    return tmp_path


@pytest.mark.django_db
def test_staff_catalog_crud_views_require_permissions(client):
    # Anonim diarahkan ke halaman login staf untuk semua endpoint mutasi.
    anon_get = client.get("/staf/katalog/baru/")
    assert anon_get.status_code == 302
    assert "/staf/login/" in anon_get.url
    assert client.get("/staf/katalog/1/ubah/").status_code == 302
    assert client.post("/staf/katalog/1/hapus/").status_code == 302
    assert client.get("/staf/katalog/1/eksemplar/baru/").status_code == 302
    assert client.get("/staf/katalog/eksemplar/1/ubah/").status_code == 302
    assert client.post("/staf/katalog/eksemplar/1/hapus/").status_code == 302

    # Anggota (bukan staf) selalu mendapat 403.
    member = make_patron("M900").user
    client.force_login(member)
    assert client.get("/staf/katalog/baru/").status_code == 403
    assert client.get("/staf/katalog/1/ubah/").status_code == 403
    assert client.post("/staf/katalog/1/hapus/").status_code == 403
    assert client.get("/staf/katalog/1/eksemplar/baru/").status_code == 403
    assert client.get("/staf/katalog/eksemplar/1/ubah/").status_code == 403
    assert client.post("/staf/katalog/eksemplar/1/hapus/").status_code == 403

    # Staf tanpa permission katalog ditolak 403.
    plain = make_staff("staf-polos")
    client.force_login(plain)
    assert client.get("/staf/katalog/baru/").status_code == 403
    assert client.get("/staf/katalog/1/ubah/").status_code == 403
    assert client.post("/staf/katalog/1/hapus/").status_code == 403
    assert client.get("/staf/katalog/1/eksemplar/baru/").status_code == 403
    assert client.get("/staf/katalog/eksemplar/1/ubah/").status_code == 403
    assert client.post("/staf/katalog/eksemplar/1/hapus/").status_code == 403

    # Staf yang hanya boleh melihat katalog tetap tidak boleh mutasi.
    viewer = make_staff("staf-lihat", "view_bibliographicrecord", "view_item")
    client.force_login(viewer)
    assert client.get("/staf/katalog/baru/").status_code == 403
    assert client.get("/staf/katalog/1/ubah/").status_code == 403
    assert client.post("/staf/katalog/1/hapus/").status_code == 403
    assert client.get("/staf/katalog/1/eksemplar/baru/").status_code == 403
    assert client.get("/staf/katalog/eksemplar/1/ubah/").status_code == 403
    assert client.post("/staf/katalog/eksemplar/1/hapus/").status_code == 403


@pytest.mark.django_db
def test_catalog_index_shows_add_link_only_with_add_permission(client):
    # Staf dengan izin lihat saja: tidak melihat tautan tambah judul.
    viewer = make_staff("staf-view", "view_bibliographicrecord")
    client.force_login(viewer)
    index = client.get("/staf/katalog/")
    assert index.status_code == 200
    assert b'data-testid="catalog-bib-add-link"' not in index.content
    assert b'data-testid="staff-nav-catalog-add"' not in index.content

    # Staf dengan izin tambah: tautan di indeks dan navigasi katalog tampil.
    adder = make_staff("staf-add", "view_bibliographicrecord", "add_bibliographicrecord")
    client.force_login(adder)
    index = client.get("/staf/katalog/")
    assert index.status_code == 200
    assert b'data-testid="catalog-bib-add-link"' in index.content
    assert b'data-testid="staff-nav-catalog-add"' in index.content


@pytest.mark.django_db
def test_staff_bib_create_edit_delete_with_audit(client):
    # Staf dengan izin penuh catalog agar semua tautan aksi tampil.
    staff = make_staff("pustakawan-bib", *CATALOG_PERMS)
    client.force_login(staff)

    # Form tambah judul tampil dengan label Indonesia & data-testid.
    create_page = client.get("/staf/katalog/baru/")
    assert create_page.status_code == 200
    for testid in (
        "catalog-bib-title-input",
        "catalog-bib-author-input",
        "catalog-bib-cover-input",
        "catalog-bib-save-button",
    ):
        assert f'data-testid="{testid}"'.encode() in create_page.content
    assert b"Judul" in create_page.content

    # POST tidak valid (judul kosong) mengembalikan form dengan error, tanpa membuat record.
    invalid = client.post("/staf/katalog/baru/", {"title": ""})
    assert invalid.status_code == 200
    assert BibliographicRecord.objects.count() == 0

    # POST valid membuat record baru dan mencatat audit bib_create.
    response = client.post(
        "/staf/katalog/baru/",
        {
            "title": "Buku Staf Baru",
            "author": "Ani",
            "publisher": "Pustaka",
            "publication_year": 2025,
            "language": "Indonesia",
            "isbn": "978-STAFF-1",
            "subjects": "sains",
            "ddc": "500",
            "summary": "Ringkasan buku.",
            "cover_url": "",
        },
    )
    assert response.status_code == 302
    record = BibliographicRecord.objects.get(title="Buku Staf Baru")
    assert record.author == "Ani"
    assert record.isbn == "978-STAFF-1"
    assert AuditLog.objects.filter(
        action="bib_create",
        entity_type="catalog.bibliographicrecord",
        entity_id=str(record.pk),
    ).exists()

    # Indeks menampilkan tautan aksi CRUD untuk staf berizin penuh.
    index = client.get("/staf/katalog/")
    assert index.status_code == 200
    for testid in (
        "catalog-bib-add-link",
        "catalog-bib-edit-link",
        "catalog-bib-delete-button",
        "catalog-item-add-link",
    ):
        assert f'data-testid="{testid}"'.encode() in index.content

    # Form ubah terisi data record yang ada.
    edit_page = client.get(f"/staf/katalog/{record.pk}/ubah/")
    assert edit_page.status_code == 200
    assert b'value="Buku Staf Baru"' in edit_page.content
    assert b'data-testid="catalog-bib-save-button"' in edit_page.content

    # POST ubah memperbarui judul dan mencatat audit bib_update.
    edit = client.post(
        f"/staf/katalog/{record.pk}/ubah/",
        {
            "title": "Buku Staf Edisi 2",
            "author": "Ani",
            "publisher": "Pustaka",
            "publication_year": 2025,
            "language": "Indonesia",
            "isbn": "978-STAFF-1",
            "subjects": "sains",
            "ddc": "500",
            "summary": "Ringkasan buku.",
            "cover_url": "",
        },
    )
    assert edit.status_code == 302
    record.refresh_from_db()
    assert record.title == "Buku Staf Edisi 2"
    assert AuditLog.objects.filter(
        action="bib_update", entity_id=str(record.pk)
    ).exists()

    # Hapus hanya via POST; GET ditolak 405.
    assert client.get(f"/staf/katalog/{record.pk}/hapus/").status_code == 405
    delete = client.post(f"/staf/katalog/{record.pk}/hapus/")
    assert delete.status_code == 302
    assert not BibliographicRecord.objects.filter(pk=record.pk).exists()
    assert AuditLog.objects.filter(
        action="bib_delete", entity_id=str(record.pk)
    ).exists()


@pytest.mark.django_db
def test_staff_item_create_edit_delete_with_audit(client):
    staff = make_staff("pustakawan-item", *CATALOG_PERMS)
    client.force_login(staff)
    bib = BibliographicRecord.objects.create(title="Buku Item")

    # Form tambah eksemplar menampilkan testid input & tombol simpan.
    create_page = client.get(f"/staf/katalog/{bib.pk}/eksemplar/baru/")
    assert create_page.status_code == 200
    for testid in ("catalog-item-barcode-input", "catalog-item-save-button"):
        assert f'data-testid="{testid}"'.encode() in create_page.content

    # POST valid membuat item terhubung ke bib dan mencatat audit item_create.
    response = client.post(
        f"/staf/katalog/{bib.pk}/eksemplar/baru/",
        {
            "barcode": "BC-STAFF-1",
            "item_type": "book",
            "location_code": "RAK-1",
            "condition": "good",
            "status": "available",
            "replacement_price_cents": 50000,
        },
    )
    assert response.status_code == 302
    item = Item.objects.get(barcode="BC-STAFF-1")
    assert item.bib == bib
    assert item.location_code == "RAK-1"
    assert item.replacement_price_cents == 50000
    assert AuditLog.objects.filter(
        action="item_create",
        entity_type="catalog.item",
        entity_id=str(item.pk),
    ).exists()

    # Barcode duplikat ditolak di form (status 200, tidak ada item baru).
    duplicate = client.post(
        f"/staf/katalog/{bib.pk}/eksemplar/baru/",
        {
            "barcode": "BC-STAFF-1",
            "item_type": "book",
            "location_code": "",
            "condition": "good",
            "status": "available",
            "replacement_price_cents": "",
        },
    )
    assert duplicate.status_code == 200
    assert Item.objects.count() == 1

    # Indeks menampilkan tautan aksi eksemplar.
    index = client.get("/staf/katalog/")
    for testid in (
        "catalog-item-add-link",
        "catalog-item-edit-link",
        "catalog-item-delete-button",
    ):
        assert f'data-testid="{testid}"'.encode() in index.content

    # Form ubah eksemplar terisi barcode yang ada.
    edit_page = client.get(f"/staf/katalog/eksemplar/{item.pk}/ubah/")
    assert edit_page.status_code == 200
    assert b'value="BC-STAFF-1"' in edit_page.content

    # POST ubah memperbarui lokasi & kondisi lalu mencatat audit item_update.
    edit = client.post(
        f"/staf/katalog/eksemplar/{item.pk}/ubah/",
        {
            "barcode": "BC-STAFF-1",
            "item_type": "book",
            "location_code": "RAK-2",
            "condition": "fair",
            "status": "processing",
            "replacement_price_cents": 75000,
        },
    )
    assert edit.status_code == 302
    item.refresh_from_db()
    assert item.location_code == "RAK-2"
    assert item.condition == "fair"
    assert item.status == "processing"
    assert AuditLog.objects.filter(
        action="item_update", entity_id=str(item.pk)
    ).exists()

    # Hapus hanya via POST; GET ditolak 405.
    assert client.get(f"/staf/katalog/eksemplar/{item.pk}/hapus/").status_code == 405
    delete = client.post(f"/staf/katalog/eksemplar/{item.pk}/hapus/")
    assert delete.status_code == 302
    assert not Item.objects.filter(pk=item.pk).exists()
    assert AuditLog.objects.filter(
        action="item_delete", entity_id=str(item.pk)
    ).exists()


@pytest.mark.django_db
def test_protected_delete_shows_message_without_500(client):
    staff = make_staff("pustakawan-protect", *CATALOG_PERMS)
    client.force_login(staff)
    bib = BibliographicRecord.objects.create(title="Buku Ada Riwayat Pinjam")
    item = Item.objects.create(bib=bib, barcode="BC-LOAN-1", status="on_loan")
    patron = make_patron("M901")
    # Pinjaman aktif melindungi item (FK PROTECT) sehingga item & bib tidak boleh dihapus.
    Loan.objects.create(
        item=item,
        patron=patron,
        checked_out_at=timezone.now(),
        due_at=timezone.localdate() + timedelta(days=7),
    )

    # Hapus item dengan riwayat pinjam: redirect dengan pesan Indonesia, data tetap ada.
    item_delete = client.post(
        f"/staf/katalog/eksemplar/{item.pk}/hapus/", follow=True
    )
    assert item_delete.status_code == 200
    assert b"tidak dapat dihapus" in item_delete.content.lower()
    assert Item.objects.filter(pk=item.pk).exists()
    # Audit item_delete tidak boleh tersimpan karena transaksi di-rollback.
    assert not AuditLog.objects.filter(action="item_delete").exists()

    # Hapus bib yang punya item dengan riwayat pinjam juga dilindungi (tanpa 500).
    bib_delete = client.post(f"/staf/katalog/{bib.pk}/hapus/", follow=True)
    assert bib_delete.status_code == 200
    assert b"tidak dapat dihapus" in bib_delete.content.lower()
    assert BibliographicRecord.objects.filter(pk=bib.pk).exists()
    assert not AuditLog.objects.filter(action="bib_delete").exists()


@pytest.mark.django_db
def test_bib_cover_upload_served_and_shown_on_opac_detail(client, media_root):
    staff = make_staff("pustakawan-cover", *CATALOG_PERMS)
    client.force_login(staff)
    upload = png_upload("sampul.png", "red")
    raw_bytes = upload.read()
    upload.seek(0)

    # Buat judul dengan unggahan sampul PNG.
    response = client.post(
        "/staf/katalog/baru/",
        {"title": "Buku Bersampul", "cover_file": upload},
    )
    assert response.status_code == 302
    record = BibliographicRecord.objects.get(title="Buku Bersampul")
    assert record.cover_file
    assert record.cover_file.name.startswith("covers/")
    assert Path(record.cover_file.path).exists()

    # View sampul publik dapat diakses tanpa login dan mengembalikan konten gambar.
    client.logout()
    cover = client.get(f"/katalog/{record.pk}/cover/")
    assert cover.status_code == 200
    assert cover["Content-Type"] == "image/png"
    assert b"".join(cover.streaming_content) == raw_bytes
    # Nama file pada header disposisi aman (hanya basename, tanpa path folder).
    disposition = cover["Content-Disposition"]
    assert "inline" in disposition
    assert "covers/" not in disposition

    # Detail OPAC menampilkan elemen gambar sampul saat sampul ada.
    detail = client.get(f"/katalog/{record.pk}/")
    assert detail.status_code == 200
    assert b'data-testid="opac-cover-image"' in detail.content
    assert f"/katalog/{record.pk}/cover/".encode() in detail.content


@pytest.mark.django_db
def test_bib_cover_missing_returns_404(client, media_root):
    bib = BibliographicRecord.objects.create(title="Tanpa Sampul")
    assert client.get(f"/katalog/{bib.pk}/cover/").status_code == 404
    assert client.get("/katalog/999999/cover/").status_code == 404

    # Detail OPAC tidak menampilkan gambar sampul bila record tidak punya sampul.
    detail = client.get(f"/katalog/{bib.pk}/")
    assert detail.status_code == 200
    assert b'data-testid="opac-cover-image"' not in detail.content


@pytest.mark.django_db
def test_bib_cover_replaced_on_update_and_removed_on_delete(client, media_root):
    staff = make_staff("pustakawan-cover2", *CATALOG_PERMS)
    client.force_login(staff)
    first = png_upload("sampul.png", "red")
    create = client.post(
        "/staf/katalog/baru/",
        {"title": "Buku Ganti Sampul", "cover_file": first},
    )
    assert create.status_code == 302
    record = BibliographicRecord.objects.get(title="Buku Ganti Sampul")
    old_name = record.cover_file.name
    old_path = Path(record.cover_file.path)
    assert old_path.exists()

    # Ubah tanpa mengunggah sampul baru: sampul lama tetap dipertahankan.
    keep = client.post(
        f"/staf/katalog/{record.pk}/ubah/", {"title": "Buku Ganti Sampul"}
    )
    assert keep.status_code == 302
    record.refresh_from_db()
    assert record.cover_file.name == old_name
    assert old_path.exists()

    # Unggah sampul baru: nama file berubah, file lama dihapus (tidak yatim).
    second = png_upload("sampul-baru.png", "blue")
    second_bytes = second.read()
    second.seek(0)
    edit = client.post(
        f"/staf/katalog/{record.pk}/ubah/",
        {"title": "Buku Ganti Sampul", "cover_file": second},
    )
    assert edit.status_code == 302
    record.refresh_from_db()
    assert record.cover_file.name != old_name
    new_path = Path(record.cover_file.path)
    assert new_path.exists()
    assert not old_path.exists()

    # View sampul menyajikan konten sampul terbaru.
    client.logout()
    cover = client.get(f"/katalog/{record.pk}/cover/")
    assert cover.status_code == 200
    assert b"".join(cover.streaming_content) == second_bytes
    client.force_login(staff)

    # Hapus judul ikut menghapus file sampul dari storage.
    delete = client.post(f"/staf/katalog/{record.pk}/hapus/")
    assert delete.status_code == 302
    assert not BibliographicRecord.objects.filter(pk=record.pk).exists()
    assert not new_path.exists()
