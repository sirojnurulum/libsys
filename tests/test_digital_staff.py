from pathlib import Path

import pytest
from django.contrib.auth.models import Group, Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

from core.models import AuditLog
from core.roles import ensure_roles
from digital.models import AllowedNetwork, EbookAsset


def pdf_upload(name="buku.pdf", content=b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n"):
    return SimpleUploadedFile(name, content, content_type="application/pdf")


@pytest.mark.django_db
def test_roles_grant_pustakawan_all_digital_permissions():
    groups = ensure_roles()
    perms = set(groups["Pustakawan"].permissions.values_list("codename", flat=True))
    assert "add_ebookasset" in perms
    assert "change_ebookasset" in perms
    assert "delete_ebookasset" in perms
    assert "view_ebookasset" in perms
    assert "add_allowednetwork" in perms
    assert "change_allowednetwork" in perms
    assert "delete_allowednetwork" in perms
    assert "view_allowednetwork" in perms
    admin_perms = set(groups["Admin"].permissions.values_list("codename", flat=True))
    assert "add_ebookasset" in admin_perms


@pytest.mark.django_db
@override_settings(MEDIA_ROOT="/tmp/libsys-test-media")
def test_staff_can_create_edit_delete_ebook_with_audit(tmp_path):
    ensure_roles()
    staff = User.objects.create_user("pustakawan", password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name="Pustakawan"))
    staff = User.objects.get(pk=staff.pk)
    from django.test import Client

    client = Client()
    client.force_login(staff)
    assert client.get("/staf/ebook/").status_code == 200
    assert b'data-testid="ebook-add-link"' in client.get("/staf/ebook/").content

    response = client.post(
        "/staf/ebook/baru/",
        {
            "title": "Panduan Digital",
            "author": "Tim",
            "publisher": "Pustaka",
            "publication_year": 2026,
            "isbn": "978-1",
            "description": "Deskripsi",
            "category": "referensi",
            "format": "pdf",
            "file": pdf_upload(),
        },
    )
    assert response.status_code == 302
    asset = EbookAsset.objects.get(title="Panduan Digital")
    assert asset.uploaded_by == staff
    assert asset.access_scope == "in_library_only"
    assert asset.allow_download is False
    assert asset.is_published is False
    assert AuditLog.objects.filter(action="ebook.create", entity_id=str(asset.pk)).exists()

    edit = client.post(
        f"/staf/ebook/{asset.pk}/ubah/",
        {
            "title": "Panduan Digital Edisi 2",
            "author": "Tim",
            "publisher": "Pustaka",
            "publication_year": 2026,
            "isbn": "978-1",
            "description": "Deskripsi baru",
            "category": "referensi",
            "format": "pdf",
            "is_published": "on",
        },
    )
    assert edit.status_code == 302
    asset.refresh_from_db()
    assert asset.title == "Panduan Digital Edisi 2"
    assert asset.is_published is True
    assert AuditLog.objects.filter(action="ebook.update", entity_id=str(asset.pk)).exists()

    file_path = Path(asset.file.path)
    assert file_path.exists()
    delete = client.post(f"/staf/ebook/{asset.pk}/hapus/")
    assert delete.status_code == 302
    assert not EbookAsset.objects.filter(pk=asset.pk).exists()
    assert not file_path.exists()
    assert AuditLog.objects.filter(action="ebook.delete", entity_id=str(asset.pk)).exists()
    # GET delete is not allowed
    assert client.get(f"/staf/ebook/{asset.pk}/hapus/").status_code == 405


@pytest.mark.django_db
@override_settings(MEDIA_ROOT="/tmp/libsys-test-media")
def test_ebook_form_rejects_wrong_extension_or_format():
    ensure_roles()
    staff = User.objects.create_user("pustakawan2", password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name="Pustakawan"))
    from django.test import Client

    client = Client()
    client.force_login(staff)
    response = client.post(
        "/staf/ebook/baru/",
        {
            "title": "Salah Format",
            "author": "A",
            "format": "pdf",
            "category": "umum",
            "file": SimpleUploadedFile("salah.txt", b"text", content_type="text/plain"),
        },
    )
    assert response.status_code == 200
    assert EbookAsset.objects.count() == 0
    assert b"PDF" in response.content or b"format" in response.content.lower()

    mismatch = client.post(
        "/staf/ebook/baru/",
        {
            "title": "Tidak Cocok",
            "author": "A",
            "format": "epub",
            "category": "umum",
            "file": pdf_upload("buku.pdf"),
        },
    )
    assert mismatch.status_code == 200
    assert EbookAsset.objects.count() == 0


@pytest.mark.django_db
def test_staff_ebook_views_require_permissions(client):
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    client.force_login(staff)
    assert client.get("/staf/ebook/").status_code == 403
    assert client.get("/staf/ebook/baru/").status_code == 403
    assert client.get("/staf/jaringan/").status_code == 403
    assert client.post("/staf/jaringan/baru/", {"label": "LAN", "cidr": "192.168.1.0/24"}).status_code == 403
    staff.user_permissions.add(
        Permission.objects.get(codename="view_ebookasset"),
        Permission.objects.get(codename="view_allowednetwork"),
    )
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    assert client.get("/staf/ebook/").status_code == 200
    assert client.get("/staf/jaringan/").status_code == 200


@pytest.mark.django_db
def test_staff_manage_allowed_networks_with_audit(client):
    ensure_roles()
    staff = User.objects.create_user("pustakawan3", password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name="Pustakawan"))
    client.force_login(staff)
    page = client.get("/staf/jaringan/")
    assert page.status_code == 200
    assert b'data-testid="network-add-link"' in page.content

    invalid = client.post("/staf/jaringan/baru/", {"label": "Rusak", "cidr": "999.1.1.1/24"})
    assert invalid.status_code == 200
    assert AllowedNetwork.objects.count() == 0

    already = AllowedNetwork.objects.create(label="Lama", cidr="10.0.0.0/8")
    duplicate = client.post("/staf/jaringan/baru/", {"label": "Dup", "cidr": "10.0.0.0/8"})
    assert duplicate.status_code == 200
    assert AllowedNetwork.objects.count() == 1

    created = client.post(
        "/staf/jaringan/baru/",
        {"label": "LAN Perpustakaan", "cidr": "192.168.10.0/24", "is_active": "on"},
    )
    assert created.status_code == 302
    network = AllowedNetwork.objects.get(cidr="192.168.10.0/24")
    assert network.is_active is True
    assert AuditLog.objects.filter(action="network.create", entity_id=str(network.pk)).exists()

    delete = client.post(f"/staf/jaringan/{already.pk}/hapus/")
    assert delete.status_code == 302
    assert not AllowedNetwork.objects.filter(pk=already.pk).exists()
    assert AuditLog.objects.filter(action="network.delete", entity_id=str(already.pk)).exists()


@pytest.mark.django_db
def test_ebook_edit_with_new_file_removes_old_file(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    ensure_roles()
    staff = User.objects.create_user("pustakawan4", password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name="Pustakawan"))
    staff = User.objects.get(pk=staff.pk)
    client = __import__("django.test", fromlist=["Client"]).Client()
    client.force_login(staff)
    create = client.post(
        "/staf/ebook/baru/",
        {
            "title": "Ganti Berkas",
            "format": "pdf",
            "category": "umum",
            "file": pdf_upload("lama.pdf"),
        },
    )
    assert create.status_code == 302
    asset = EbookAsset.objects.get(title="Ganti Berkas")
    old_path = Path(asset.file.path)
    assert old_path.exists()
    edit = client.post(
        f"/staf/ebook/{asset.pk}/ubah/",
        {
            "title": "Ganti Berkas",
            "format": "pdf",
            "category": "umum",
            "file": pdf_upload("baru.pdf", b"%PDF-1.7\nnew content\n"),
        },
    )
    assert edit.status_code == 302
    asset.refresh_from_db()
    new_path = Path(asset.file.path)
    assert new_path.exists()
    assert new_path != old_path
    assert not old_path.exists()


@pytest.mark.django_db
def test_ebook_form_rejects_fake_content_and_oversized_upload(client, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    ensure_roles()
    staff = User.objects.create_user("pustakawan5", password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name="Pustakawan"))
    client.force_login(staff)

    fake_pdf = client.post(
        "/staf/ebook/baru/",
        {
            "title": "Palsu PDF",
            "format": "pdf",
            "category": "umum",
            "file": SimpleUploadedFile("palsu.pdf", b"<html>not pdf</html>", content_type="application/pdf"),
        },
    )
    assert fake_pdf.status_code == 200
    assert not EbookAsset.objects.filter(title="Palsu PDF").exists()

    fake_epub = client.post(
        "/staf/ebook/baru/",
        {
            "title": "Palsu EPUB",
            "format": "epub",
            "category": "umum",
            "file": SimpleUploadedFile("palsu.epub", b"not a zip", content_type="application/epub+zip"),
        },
    )
    assert fake_epub.status_code == 200
    assert not EbookAsset.objects.filter(title="Palsu EPUB").exists()

    settings.EBOOK_MAX_UPLOAD_BYTES = 100
    oversized = client.post(
        "/staf/ebook/baru/",
        {
            "title": "Terlalu Besar",
            "format": "pdf",
            "category": "umum",
            "file": SimpleUploadedFile("besar.pdf", b"%PDF-1.4\n" + b"x" * 200, content_type="application/pdf"),
        },
    )
    assert oversized.status_code == 200
    assert not EbookAsset.objects.filter(title="Terlalu Besar").exists()


@pytest.mark.django_db
def test_staff_nav_links_to_ebooks_and_networks(client):
    ensure_roles()
    staff = User.objects.create_user("pustakawan6", password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name="Pustakawan"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.get("/staf/")
    assert response.status_code == 200
    assert b'data-testid="staff-nav-ebooks"' in response.content
    assert b'data-testid="staff-nav-networks"' in response.content
