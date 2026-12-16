import zipfile
from datetime import date
from io import BytesIO

import pytest
from django.contrib.auth.models import User
from django.core import signing
from django.core.files.base import ContentFile
from django.urls import reverse

from digital.models import AllowedNetwork, EbookAsset
from patrons.models import Patron


@pytest.fixture
def media_root(tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    return tmp_path


def make_patron(member_no="M001", full_name="Siti"):
    user = User.objects.create_user(
        member_no, email=f"{member_no.lower()}@example.id", password="rahasia123"
    )
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=full_name,
        email=f"{member_no.lower()}@example.id",
        category="general",
        membership_expires_at=date(2030, 12, 31),
    )


def make_staff(username="staf"):
    return User.objects.create_user(username, password="x", is_staff=True)


def epub_bytes(chapter_text="Halo dari EPUB", script="alert(1)"):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" '
            'media-type="application/oebps-package+xml"/></rootfiles></container>',
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf">'
            '<manifest><item id="c1" href="chapter1.xhtml" media-type="application/xhtml+xml"/>'
            '</manifest><spine><itemref idref="c1"/></spine></package>',
        )
        zf.writestr(
            "OEBPS/chapter1.xhtml",
            f'<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Bab 1</h1>'
            f'<p>{chapter_text}</p><script>{script}</script></body></html>',
        )
    return buf.getvalue()


def make_ebook(*, fmt="pdf", published=True, title="E-book Uji", content=None, filename=None):
    if content is None:
        content = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n" if fmt == "pdf" else epub_bytes()
    if filename is None:
        filename = f"buku.{fmt}"
    ebook = EbookAsset(
        title=title,
        author="Penulis",
        format=fmt,
        is_published=published,
        category="umum",
    )
    ebook.file.save(filename, ContentFile(content), save=False)
    ebook.save()
    return ebook


@pytest.mark.django_db
def test_ebook_public_list_detail_and_nav(client, media_root):
    make_ebook(title="E-book Terbit", published=True)
    hidden = make_ebook(title="E-book Draf", published=False)
    patron = make_patron()

    listing = client.get("/ebook/")
    assert listing.status_code == 200
    assert b"E-book Terbit" in listing.content
    assert b"E-book Draf" not in listing.content
    assert b'data-testid="ebook-list"' in listing.content
    assert b'data-testid="ebook-detail-link"' in listing.content
    assert b'data-testid="public-nav-ebooks"' in listing.content

    assert client.get(f"/ebook/{hidden.pk}/").status_code == 404
    shown = make_ebook(title="E-book Detail", published=True)
    detail = client.get(f"/ebook/{shown.pk}/")
    assert detail.status_code == 200
    assert b"E-book Detail" in detail.content
    assert b'data-testid="ebook-detail"' in detail.content
    assert b'data-testid="ebook-read-button"' in detail.content

    client.force_login(patron.user)
    patron_detail = client.get(f"/ebook/{shown.pk}/")
    assert patron_detail.status_code == 200
    assert b'data-testid="ebook-read-button"' in patron_detail.content


@pytest.mark.django_db
def test_pdf_reader_requires_login_patron_and_library_network(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    ebook = make_ebook(fmt="pdf", title="PDF Dalam")
    patron = make_patron()
    staff = make_staff()

    anon = client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3")
    assert anon.status_code == 302
    assert "/masuk/" in anon.url

    client.force_login(staff)
    assert client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3").status_code == 403

    client.force_login(patron.user)
    outside = client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="203.0.113.5")
    assert outside.status_code == 403
    assert b"E-book hanya dapat diakses dari komputer di dalam perpustakaan." in outside.content
    assert b'data-testid="ebook-error"' in outside.content

    inside = client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3")
    assert inside.status_code == 200
    assert b'data-testid="ebook-viewer"' in inside.content
    assert b'data-testid="ebook-watermark"' in inside.content
    assert b"M001" in inside.content and b"Siti" in inside.content
    assert b"#toolbar=0&navpanes=0" in inside.content
    assert b"stream/?token=" in inside.content

    stream_url = reverse("ebook_stream", args=[ebook.pk])
    token = signing.dumps({"ebook_id": ebook.pk, "user_id": patron.user.pk}, salt="ebook-stream")
    stream = client.get(stream_url, {"token": token}, REMOTE_ADDR="10.1.2.3")
    assert stream.status_code == 200
    assert stream["Content-Type"] == "application/pdf"
    assert stream["Content-Disposition"].startswith("inline")
    assert stream["Cache-Control"] == "private, no-store"
    assert stream["X-Content-Type-Options"] == "nosniff"
    assert b"".join(stream.streaming_content).startswith(b"%PDF")

    tampered = client.get(stream_url, {"token": token + "x"}, REMOTE_ADDR="10.1.2.3")
    assert tampered.status_code == 403

    other = make_patron("M002", "Budi")
    client.force_login(other.user)
    wrong_user = client.get(stream_url, {"token": token}, REMOTE_ADDR="10.1.2.3")
    assert wrong_user.status_code == 403

    client.force_login(patron.user)
    outside_stream = client.get(stream_url, {"token": token}, REMOTE_ADDR="203.0.113.5")
    assert outside_stream.status_code == 403


@pytest.mark.django_db
def test_stream_token_expired_and_unpublished_hides_content(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    ebook = make_ebook(fmt="pdf")
    patron = make_patron()
    client.force_login(patron.user)
    token = signing.dumps({"ebook_id": ebook.pk, "user_id": patron.user.pk}, salt="ebook-stream")
    stream_url = reverse("ebook_stream", args=[ebook.pk])

    import django.core.signing as signing_module

    real_time = signing_module.time.time
    try:
        signing_module.time.time = lambda: 1000.0
        old_token = signing_module.dumps(
            {"ebook_id": ebook.pk, "user_id": patron.user.pk}, salt="ebook-stream"
        )
        signing_module.time.time = lambda: 2000.0
        expired = client.get(stream_url, {"token": old_token}, REMOTE_ADDR="10.1.2.3")
        assert expired.status_code == 403
    finally:
        signing_module.time.time = real_time

    ebook.is_published = False
    ebook.save()
    assert client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3").status_code == 404
    assert client.get(f"/ebook/{ebook.pk}/").status_code == 404
    assert client.get(stream_url, {"token": token}, REMOTE_ADDR="10.1.2.3").status_code == 403


@pytest.mark.django_db
def test_epub_reader_extracts_text_and_blocks_public_media_route(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    ebook = make_ebook(fmt="epub", title="EPUB Uji", content=epub_bytes("Isi bab pertama"))
    patron = make_patron("M003", "Rina")
    client.force_login(patron.user)

    viewer = client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3")
    assert viewer.status_code == 200
    assert b'data-testid="ebook-content"' in viewer.content
    assert b"Isi bab pertama" in viewer.content
    assert b"alert(1)" not in viewer.content
    assert b"Rina" in viewer.content

    token = signing.dumps({"ebook_id": ebook.pk, "user_id": patron.user.pk}, salt="ebook-stream")
    stream = client.get(
        reverse("ebook_stream", args=[ebook.pk]), {"token": token}, REMOTE_ADDR="10.1.2.3"
    )
    assert stream.status_code == 200
    assert stream["Content-Type"] == "application/epub+zip"
    assert stream["Content-Disposition"].startswith("inline")

    # No public media route is wired.
    assert client.get(f"/private-media/{ebook.file.name}").status_code == 404


@pytest.mark.django_db
def test_malformed_epub_shows_error_in_viewer(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    ebook = make_ebook(fmt="epub", content=b"not a zip")
    patron = make_patron()
    client.force_login(patron.user)
    response = client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3")
    assert response.status_code == 200
    assert b'data-testid="ebook-error"' in response.content
    assert b"tidak dapat dibaca" in response.content.lower()


@pytest.mark.django_db
def test_pdf_stream_allows_same_origin_iframe(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    ebook = make_ebook(fmt="pdf", filename="buku-é.pdf")
    patron = make_patron()
    client.force_login(patron.user)
    token = signing.dumps({"ebook_id": ebook.pk, "user_id": patron.user.pk}, salt="ebook-stream")
    stream = client.get(
        reverse("ebook_stream", args=[ebook.pk]), {"token": token}, REMOTE_ADDR="10.1.2.3"
    )
    assert stream.status_code == 200
    assert stream["X-Frame-Options"] == "SAMEORIGIN"
    assert stream["Content-Disposition"].startswith("inline")
    assert stream["Content-Type"] == "application/pdf"


@pytest.mark.django_db
def test_inactive_or_expired_patron_cannot_read_or_stream(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    ebook = make_ebook(fmt="pdf")
    patron = make_patron("M010", "Nonaktif")
    token = signing.dumps({"ebook_id": ebook.pk, "user_id": patron.user.pk}, salt="ebook-stream")
    stream_url = reverse("ebook_stream", args=[ebook.pk])
    client.force_login(patron.user)

    patron.is_active = False
    patron.save()
    assert client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3").status_code == 403
    assert client.get(stream_url, {"token": token}, REMOTE_ADDR="10.1.2.3").status_code == 403

    patron.is_active = True
    patron.membership_expires_at = date(2020, 1, 1)
    patron.save()
    assert client.get(f"/ebook/{ebook.pk}/baca/", REMOTE_ADDR="10.1.2.3").status_code == 403
    assert client.get(stream_url, {"token": token}, REMOTE_ADDR="10.1.2.3").status_code == 403


@pytest.mark.django_db
def test_epub_bad_encoding_and_oversized_container_do_not_crash(client, media_root):
    AllowedNetwork.objects.create(label="Gedung", cidr="10.0.0.0/8")
    patron = make_patron("M011", "Pembaca")
    client.force_login(patron.user)

    bad_xml = BytesIO()
    with zipfile.ZipFile(bad_xml, "w") as zf:
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0" encoding="bogus-encoding"?><container/>',
        )
    bad = make_ebook(fmt="epub", content=bad_xml.getvalue(), filename="bad-xml.epub")
    response = client.get(f"/ebook/{bad.pk}/baca/", REMOTE_ADDR="10.1.2.3")
    assert response.status_code == 200
    assert b'data-testid="ebook-error"' in response.content

    huge_xml = BytesIO()
    with zipfile.ZipFile(huge_xml, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("META-INF/container.xml", "x" * 1_200_000)
    huge = make_ebook(fmt="epub", content=huge_xml.getvalue(), filename="huge-xml.epub")
    response = client.get(f"/ebook/{huge.pk}/baca/", REMOTE_ADDR="10.1.2.3")
    assert response.status_code == 200
    assert b'data-testid="ebook-error"' in response.content
