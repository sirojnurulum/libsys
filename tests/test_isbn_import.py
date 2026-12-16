import json
import urllib.error

import pytest
from django.contrib.auth.models import Permission, User

from catalog.isbn import IsbnLookupError, lookup_isbn, normalize_isbn
from catalog.models import BibliographicRecord
from core.models import AuditLog

# Contoh ISBN valid untuk pengujian normalisasi & checksum.
ISBN_10_VALID = "0-306-40615-2"
ISBN_10_X_VALID = "0-8044-2957-x"
ISBN_13_VALID = "978-0-306-40615-7"
ISBN_13_NORMALIZED = "9780306406157"


# Respons palsu berperilaku seperti context manager hasil urllib.request.urlopen.
class FakeResponse:
    def __init__(self, payload=None, *, raw=None, status=200):
        self._body = raw if raw is not None else json.dumps(payload).encode("utf-8")
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return self._body


# Opener palsu: catat setiap request (URL, header, timeout) lalu panggil handler.
class FakeOpener:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def __call__(self, request, timeout=None):
        url = request.full_url if hasattr(request, "full_url") else str(request)
        self.calls.append((url, request, timeout))
        return self.handler(url, request)


# Buat user staf dengan permission tertentu (berdasarkan codename).
def make_staff(username, *codenames):
    user = User.objects.create_user(username=username, password="rahasia123", is_staff=True)
    if codenames:
        user.user_permissions.add(*[Permission.objects.get(codename=c) for c in codenames])
    return User.objects.get(pk=user.pk)


# ---------- Normalisasi & validasi ISBN ----------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("0-306-40615-2", "0306406152"),
        (" 0 306 40615 2 ", "0306406152"),
        ("0-8044-2957-x", "080442957X"),
        ("978-0-306-40615-7", ISBN_13_NORMALIZED),
        ("978 0 306 40615 7", ISBN_13_NORMALIZED),
    ],
)
def test_normalize_isbn_accepts_valid_formats(raw, expected):
    assert normalize_isbn(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "123",
        "1234567890",
        "0-306-40615-3",
        "0-8044-2957-0",
        "978-0-306-40615-8",
        "978030640615X",
        "abcdefghij",
    ],
)
def test_normalize_isbn_rejects_invalid(raw):
    with pytest.raises(IsbnLookupError) as exc:
        normalize_isbn(raw)
    assert exc.value.code == "invalid_isbn"


# ---------- Lookup ISBN: Open Library & fallback Google Books ----------


def test_lookup_isbn_parses_open_library_response():
    payload = {
        "title": "Pemrograman Python Modern",
        "authors": [
            {"key": "/authors/OL1A", "name": "Budi Santoso"},
            {"key": "/authors/OL2A", "name": "Ani"},
        ],
        "publishers": ["Pustaka Nusantara"],
        "publish_date": "January 15, 2021",
        "languages": [{"key": "/languages/ind"}],
        "subjects": ["Python", "Pemrograman"],
        "description": {"type": "/type/text", "value": "Buku tentang Python."},
        "isbn_13": [ISBN_13_NORMALIZED],
    }

    def handler(url, request):
        assert f"openlibrary.org/isbn/{ISBN_13_NORMALIZED}.json" in url
        assert request.get_header("User-agent")
        return FakeResponse(payload)

    fake = FakeOpener(handler)
    result = lookup_isbn(ISBN_13_VALID, opener=fake, timeout=3)

    assert fake.calls[0][2] == 3
    assert result == {
        "title": "Pemrograman Python Modern",
        "author": "Budi Santoso, Ani",
        "publisher": "Pustaka Nusantara",
        "publication_year": 2021,
        "language": "ind",
        "isbn": ISBN_13_NORMALIZED,
        "subjects": "Python, Pemrograman",
        "summary": "Buku tentang Python.",
    }


def test_lookup_isbn_open_library_uses_author_name_and_string_description():
    payload = {
        "title": "Buku Open Library",
        "authors": [{"key": "/authors/OL1A"}],
        "author_name": ["Penulis Cadangan"],
        "publishers": "Penerbit Tunggal",
        "publish_date": "2001",
        "languages": [{"key": "/languages/eng"}],
        "subjects": ["Sejarah"],
        "description": "Deskripsi teks biasa.",
    }

    def handler(url, request):
        return FakeResponse(payload)

    result = lookup_isbn(ISBN_10_VALID, opener=FakeOpener(handler))
    assert result["author"] == "Penulis Cadangan"
    assert result["publisher"] == "Penerbit Tunggal"
    assert result["publication_year"] == 2001
    assert result["summary"] == "Deskripsi teks biasa."
    assert result["isbn"] == "0306406152"


def test_lookup_isbn_falls_back_to_google_books():
    google_payload = {
        "totalItems": 1,
        "items": [
            {
                "volumeInfo": {
                    "title": "Buku Google",
                    "authors": ["Penulis A", "Penulis B"],
                    "publisher": "Google Publisher",
                    "publishedDate": "2019-05-01",
                    "language": "id",
                    "categories": ["Fiction", "Technology"],
                    "description": "Ringkasan Google.",
                    "industryIdentifiers": [
                        {"type": "ISBN_10", "identifier": "0306406152"},
                        {"type": "ISBN_13", "identifier": ISBN_13_NORMALIZED},
                    ],
                }
            }
        ],
    }

    def handler(url, request):
        if "openlibrary.org" in url:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        assert f"googleapis.com/books/v1/volumes?q=isbn:{ISBN_13_NORMALIZED}" in url
        assert request.get_header("User-agent")
        return FakeResponse(google_payload)

    fake = FakeOpener(handler)
    result = lookup_isbn(ISBN_13_VALID, opener=fake)

    assert len(fake.calls) == 2
    assert result == {
        "title": "Buku Google",
        "author": "Penulis A, Penulis B",
        "publisher": "Google Publisher",
        "publication_year": 2019,
        "language": "id",
        "isbn": ISBN_13_NORMALIZED,
        "subjects": "Fiction, Technology",
        "summary": "Ringkasan Google.",
    }


def test_lookup_isbn_falls_back_when_open_library_title_empty():
    google_payload = {
        "items": [
            {
                "volumeInfo": {
                    "title": "Judul Dari Google",
                    "publishedDate": "2020",
                }
            }
        ]
    }

    def handler(url, request):
        if "openlibrary.org" in url:
            return FakeResponse({"title": "", "authors": []})
        return FakeResponse(google_payload)

    result = lookup_isbn(ISBN_13_VALID, opener=FakeOpener(handler))
    assert result["title"] == "Judul Dari Google"
    assert result["publication_year"] == 2020
    assert result["author"] == ""
    assert result["publisher"] == ""
    assert result["language"] == ""
    assert result["subjects"] == ""
    assert result["summary"] == ""
    assert result["isbn"] == ISBN_13_NORMALIZED


def test_lookup_isbn_not_found_when_both_sources_empty():
    def handler(url, request):
        if "openlibrary.org" in url:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        return FakeResponse({"totalItems": 0, "items": []})

    with pytest.raises(IsbnLookupError) as exc:
        lookup_isbn(ISBN_13_VALID, opener=FakeOpener(handler))
    assert exc.value.code == "not_found"


def test_lookup_isbn_lookup_failed_on_network_error():
    def handler(url, request):
        raise urllib.error.URLError("dns gagal")

    with pytest.raises(IsbnLookupError) as exc:
        lookup_isbn(ISBN_13_VALID, opener=FakeOpener(handler))
    assert exc.value.code == "lookup_failed"


def test_lookup_isbn_lookup_failed_on_timeout_or_json_error():
    def timeout_handler(url, request):
        raise TimeoutError("timeout")

    with pytest.raises(IsbnLookupError) as exc:
        lookup_isbn(ISBN_13_VALID, opener=FakeOpener(timeout_handler))
    assert exc.value.code == "lookup_failed"

    def bad_json_handler(url, request):
        return FakeResponse(raw=b"bukan json")

    with pytest.raises(IsbnLookupError) as exc:
        lookup_isbn(ISBN_13_VALID, opener=FakeOpener(bad_json_handler))
    assert exc.value.code == "lookup_failed"


def test_lookup_isbn_invalid_input_never_calls_opener():
    def handler(url, request):
        raise AssertionError("opener tidak boleh dipanggil untuk ISBN tidak valid")

    with pytest.raises(IsbnLookupError) as exc:
        lookup_isbn("12345", opener=FakeOpener(handler))
    assert exc.value.code == "invalid_isbn"


# ---------- View impor ISBN staf ----------

IMPORT_URL = "/staf/katalog/impor-isbn/"


@pytest.mark.django_db
def test_isbn_import_requires_permission(client):
    # Anonim diarahkan ke login staf.
    anon = client.get(IMPORT_URL)
    assert anon.status_code == 302
    assert "/staf/login/" in anon.url

    # Anggota bukan staf ditolak 403.
    member = User.objects.create_user(username="anggota-isbn", password="rahasia123")
    client.force_login(member)
    assert client.get(IMPORT_URL).status_code == 403
    assert client.post(IMPORT_URL, {"isbn": ISBN_13_VALID}).status_code == 403

    # Staf tanpa permission katalog ditolak 403.
    plain = make_staff("staf-isbn-polos")
    client.force_login(plain)
    assert client.get(IMPORT_URL).status_code == 403
    assert client.post(IMPORT_URL, {"isbn": ISBN_13_VALID}).status_code == 403

    # Staf hanya dengan izin lihat katalog tetap ditolak 403.
    viewer = make_staff("staf-isbn-lihat", "view_bibliographicrecord")
    client.force_login(viewer)
    assert client.get(IMPORT_URL).status_code == 403
    assert client.post(IMPORT_URL, {"isbn": ISBN_13_VALID}).status_code == 403

    # Staf dengan izin tambah bibliografi boleh mengakses form.
    adder = make_staff(
        "staf-isbn-tambah", "view_bibliographicrecord", "add_bibliographicrecord"
    )
    client.force_login(adder)
    assert client.get(IMPORT_URL).status_code == 200


@pytest.mark.django_db
def test_isbn_import_form_and_nav_link(client):
    viewer = make_staff("staf-nav-lihat", "view_bibliographicrecord")
    client.force_login(viewer)
    index_viewer = client.get("/staf/katalog/")
    assert index_viewer.status_code == 200
    assert b'data-testid="staff-nav-isbn-import"' not in index_viewer.content

    adder = make_staff(
        "staf-nav-tambah", "view_bibliographicrecord", "add_bibliographicrecord"
    )
    client.force_login(adder)
    index_adder = client.get("/staf/katalog/")
    assert b'data-testid="staff-nav-isbn-import"' in index_adder.content

    page = client.get(IMPORT_URL)
    assert page.status_code == 200
    assert b'data-testid="isbn-import-input"' in page.content
    assert b'data-testid="isbn-import-submit-button"' in page.content
    assert b'data-testid="isbn-import-result"' in page.content


@pytest.mark.django_db
def test_isbn_import_creates_bib_and_audit(client, monkeypatch):
    staff = make_staff("staf-isbn-impor", "add_bibliographicrecord")
    client.force_login(staff)
    captured = {}

    def fake_lookup(isbn, **kwargs):
        captured["isbn"] = isbn
        return {
            "title": "Pemrograman Python Modern",
            "author": "Budi Santoso",
            "publisher": "Pustaka Nusantara",
            "publication_year": "2021",
            "language": "ind",
            "isbn": ISBN_13_NORMALIZED,
            "subjects": "Python, Pemrograman",
            "summary": "Buku tentang Python.",
        }

    monkeypatch.setattr("catalog.views.lookup_isbn", fake_lookup)
    response = client.post(IMPORT_URL, {"isbn": ISBN_13_VALID})

    assert response.status_code == 302
    assert response.url == "/staf/katalog/"
    assert captured["isbn"] == ISBN_13_NORMALIZED

    record = BibliographicRecord.objects.get(isbn=ISBN_13_NORMALIZED)
    assert record.title == "Pemrograman Python Modern"
    assert record.author == "Budi Santoso"
    assert record.publisher == "Pustaka Nusantara"
    assert record.publication_year == 2021
    assert record.language == "ind"
    assert record.subjects == "Python, Pemrograman"
    assert record.summary == "Buku tentang Python."
    assert AuditLog.objects.filter(
        actor=staff,
        action="catalog.isbn_import",
        entity_type="catalog.bibliographicrecord",
        entity_id=str(record.pk),
        metadata={"isbn": ISBN_13_NORMALIZED},
    ).exists()


@pytest.mark.django_db
def test_isbn_import_duplicate_is_rejected_without_lookup(client, monkeypatch):
    staff = make_staff("staf-isbn-duplikat", "add_bibliographicrecord")
    client.force_login(staff)
    BibliographicRecord.objects.create(title="Sudah Ada", isbn=ISBN_13_NORMALIZED)

    def fake_lookup(isbn, **kwargs):
        raise AssertionError("lookup tidak boleh dipanggil untuk ISBN duplikat")

    monkeypatch.setattr("catalog.views.lookup_isbn", fake_lookup)
    response = client.post(IMPORT_URL, {"isbn": ISBN_13_VALID})

    assert response.status_code == 200
    assert b'data-testid="isbn-import-error"' in response.content
    assert "ISBN sudah ada di katalog." in response.content.decode()
    assert BibliographicRecord.objects.count() == 1


@pytest.mark.django_db
@pytest.mark.parametrize(
    "code,expected_fragment",
    [
        ("not_found", "tidak ditemukan"),
        ("lookup_failed", "Gagal"),
        ("invalid_isbn", "tidak valid"),
    ],
)
def test_isbn_import_lookup_error_shows_indonesian_message(
    client, monkeypatch, code, expected_fragment
):
    staff = make_staff(f"staf-isbn-{code}", "add_bibliographicrecord")
    client.force_login(staff)

    def fake_lookup(isbn, **kwargs):
        raise IsbnLookupError(code)

    monkeypatch.setattr("catalog.views.lookup_isbn", fake_lookup)
    response = client.post(IMPORT_URL, {"isbn": ISBN_13_VALID})

    assert response.status_code == 200
    assert b'data-testid="isbn-import-error"' in response.content
    assert expected_fragment.lower() in response.content.decode().lower()
    assert BibliographicRecord.objects.count() == 0


@pytest.mark.django_db
def test_isbn_import_rejects_invalid_isbn_input(client, monkeypatch):
    staff = make_staff("staf-isbn-invalid", "add_bibliographicrecord")
    client.force_login(staff)

    def fake_lookup(isbn, **kwargs):
        raise AssertionError("lookup tidak boleh dipanggil untuk ISBN tidak valid")

    monkeypatch.setattr("catalog.views.lookup_isbn", fake_lookup)
    response = client.post(IMPORT_URL, {"isbn": "12345"})

    assert response.status_code == 200
    assert b'data-testid="isbn-import-error"' in response.content
    assert "tidak valid" in response.content.decode().lower()
    assert BibliographicRecord.objects.count() == 0


@pytest.mark.django_db
def test_isbn_import_empty_input_shows_error(client):
    staff = make_staff("staf-isbn-kosong", "add_bibliographicrecord")
    client.force_login(staff)
    response = client.post(IMPORT_URL, {"isbn": ""})
    assert response.status_code == 200
    assert b'data-testid="isbn-import-error"' in response.content
    assert BibliographicRecord.objects.count() == 0


@pytest.mark.django_db
def test_isbn_import_invalid_publication_year_saved_as_null(client, monkeypatch):
    staff = make_staff("staf-isbn-tahun", "add_bibliographicrecord")
    client.force_login(staff)

    def fake_lookup(isbn, **kwargs):
        return {
            "title": "Buku Tanpa Tahun Valid",
            "author": "",
            "publisher": "",
            "publication_year": "tahun lalu",
            "language": "",
            "isbn": ISBN_13_NORMALIZED,
            "subjects": "",
            "summary": "",
        }

    monkeypatch.setattr("catalog.views.lookup_isbn", fake_lookup)
    response = client.post(IMPORT_URL, {"isbn": ISBN_13_VALID})
    assert response.status_code == 302
    record = BibliographicRecord.objects.get(title="Buku Tanpa Tahun Valid")
    assert record.publication_year is None
