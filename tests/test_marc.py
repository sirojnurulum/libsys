# Test MARC21 import/export dan kendali authority (W20).
import pytest
from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError

from catalog.marc import (
    MarcError,
    MarcRecord,
    encode_marc,
    from_bib,
    parse_marc,
    to_bib_fields,
)
from catalog.models import Authority, BibliographicRecord
from core.models import AuditLog

IMPORT_URL = "/staf/katalog/marc/impor/"
EXPORT_URL = "/staf/katalog/marc/ekspor/"
AUTHORITY_URL = "/staf/katalog/authority/"


# Buat user staf dengan permission tertentu (berdasarkan codename).
def make_staff(username, *codenames):
    user = User.objects.create_user(username=username, password="rahasia123", is_staff=True)
    if codenames:
        user.user_permissions.add(*[Permission.objects.get(codename=c) for c in codenames])
    return User.objects.get(pk=user.pk)


# Buat file unggahan .mrc dari bytes MARC mentah.
def mrc_upload(name, data):
    return SimpleUploadedFile(name, data, content_type="application/marc")


# Bangun record MARC mentah untuk menguji fallback latin-1/karakter non-UTF8.
def raw_marc_record(fields):
    # fields: list of (tag, bytes isi field tanpa terminator)
    directory = b""
    body = b""
    for tag, content in fields:
        entry = f"{tag}{len(content) + 1:04d}{len(body):05d}".encode("ascii")
        directory += entry
        body += content + b"\x1e"
    base = 24 + len(directory) + 1
    length = base + len(body) + 1
    leader = f"{length:05d}nam a22{base:05d} a 4500".encode("ascii")
    return leader + directory + b"\x1e" + body + b"\x1d"


# ---------- MARC21 parse / encode ----------


@pytest.mark.parametrize(
    "leader",
    ["00000nam a2200000 a 4500", "00000nam a2200000   4500"],
)
def test_encode_leader_always_24_chars_and_lengths_valid(leader):
    record = MarcRecord(
        leader=leader,
        control_fields={"001": "42"},
        data_fields=[
            ("245", "1", "0", [("a", "Pemrograman Python :"), ("b", "panduan lengkap /")]),
        ],
    )
    data = encode_marc(record)
    assert len(data) >= 24
    parsed_leader = data[:24].decode("ascii")
    assert len(parsed_leader) == 24
    assert int(parsed_leader[0:5]) == len(data)
    base = int(parsed_leader[12:17])
    assert base < len(data)
    assert data.endswith(b"\x1d")


def test_parse_marc_parses_multiple_records_and_roundtrip():
    first = MarcRecord(
        control_fields={"001": "1"},
        data_fields=[
            ("100", "1", " ", [("a", "Budi Santoso")]),
            ("245", "1", "0", [("a", "Pemrograman Python :"), ("b", "panduan lengkap /")]),
            ("264", " ", "1", [("b", "Pustaka Nusantara,"), ("c", "2021.")]),
        ],
    )
    second = MarcRecord(
        control_fields={"001": "2"},
        data_fields=[("245", "0", "0", [("a", "Sains & Teknologi — Edisi Bahasa Indonesia")])],
    )
    encoded = encode_marc(first) + encode_marc(second)
    records = parse_marc(encoded)
    assert len(records) == 2
    assert records[0].control_fields == {"001": "1"}
    assert records[0].data_fields == first.data_fields
    assert records[1].data_fields == second.data_fields
    assert records[1].data_fields[0][3][0][1] == "Sains & Teknologi — Edisi Bahasa Indonesia"
    # Roundtrip ulang menghasilkan bytes yang sama.
    assert encode_marc(records[0]) + encode_marc(records[1]) == encoded


def test_parse_marc_invalid_utf8_falls_back_to_latin1():
    raw = raw_marc_record(
        [
            ("001", b"9"),
            ("245", b"10\x1faCaf\xe9"),
        ]
    )
    records = parse_marc(raw)
    assert len(records) == 1
    assert records[0].data_fields[0][3] == [("a", "Café")]


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"pendek",
        b"00000nam a2200000 a 4500",  # leader tanpa isi record
        b"abcdenam a2200000 a 4500\x1d",  # panjang record bukan angka
        b"00050nam a2200000 a 4500\x1d",  # record terpotong (klaim 50 byte)
    ],
)
def test_parse_marc_malformed_raises_marc_error(data):
    with pytest.raises(MarcError) as exc:
        parse_marc(data)
    assert exc.value.code == "invalid_marc"
    assert str(exc.value) == "invalid_marc"


def test_parse_marc_truncated_mid_record_raises_marc_error():
    record = MarcRecord(
        control_fields={"001": "1"},
        data_fields=[("245", "1", "0", [("a", "Judul Buku")])],
    )
    encoded = encode_marc(record)
    with pytest.raises(MarcError):
        parse_marc(encoded[:-5])


# ---------- to_bib_fields extraction ----------


def test_to_bib_fields_extracts_all_metadata():
    record = MarcRecord(
        control_fields={"001": "99"},
        data_fields=[
            ("020", " ", " ", [("a", "978-0-306-40615-7 (pbk.)")]),
            ("041", " ", " ", [("a", "ind")]),
            ("082", "0", "0", [("a", "005.133")]),
            ("100", "1", " ", [("a", "Budi Santoso")]),
            ("245", "1", "0", [("a", "Pemrograman Python :"), ("b", "panduan lengkap /")]),
            ("264", " ", "1", [("b", "Pustaka Nusantara,"), ("c", "c2021.")]),
            ("520", " ", " ", [("a", "Buku tentang Python.")]),
            ("650", " ", "0", [("a", "Python")]),
            ("650", " ", "0", [("a", "Pemrograman")]),
        ],
    )
    fields = to_bib_fields(record)
    assert fields["title"] == "Pemrograman Python : panduan lengkap"
    assert fields["author"] == "Budi Santoso"
    assert fields["publisher"] == "Pustaka Nusantara"
    assert fields["publication_year"] == 2021
    assert fields["language"] == "Indonesia"
    assert fields["isbn"] == "978-0-306-40615-7"
    assert fields["ddc"] == "005.133"
    assert fields["subjects"] == "Python; Pemrograman"
    assert fields["summary"] == "Buku tentang Python."


def test_to_bib_fields_fallbacks_700_260_and_language():
    record = MarcRecord(
        data_fields=[
            ("041", " ", " ", [("a", "eng")]),
            ("245", "0", "0", [("a", "Judul Tanpa Titik Dua")]),
            ("260", " ", " ", [("b", "Penerbit Lama"), ("c", "1999")]),
            ("700", "1", " ", [("a", "Pengarang Tambahan")]),
        ]
    )
    fields = to_bib_fields(record)
    assert fields["author"] == "Pengarang Tambahan"
    assert fields["publisher"] == "Penerbit Lama"
    assert fields["publication_year"] == 1999
    assert fields["language"] == "English"
    assert fields["title"] == "Judul Tanpa Titik Dua"
    assert fields["subjects"] == ""
    assert fields["summary"] == ""
    assert fields["isbn"] == ""


def test_to_bib_fields_unknown_language_and_missing_title():
    record = MarcRecord(data_fields=[("041", " ", " ", [("a", "fre")])])
    fields = to_bib_fields(record)
    assert fields["language"] == "fre"
    assert fields["title"] == ""
    assert fields["author"] == ""
    assert fields["publisher"] == ""
    assert fields["publication_year"] is None
    assert fields["ddc"] == ""


def test_to_bib_fields_isbn_strips_spaces_and_qualifier():
    record = MarcRecord(
        data_fields=[("020", " ", " ", [("a", " 978 0 306 40615 7 (hardcover) ")])]
    )
    assert to_bib_fields(record)["isbn"] == "9780306406157"


# ---------- from_bib ----------


@pytest.mark.django_db
def test_from_bib_generates_valid_record_and_roundtrip():
    bib = BibliographicRecord.objects.create(
        title="Pemrograman Python Modern",
        author="Budi Santoso",
        publisher="Pustaka Nusantara",
        publication_year=2021,
        language="Indonesia",
        isbn="9780306406157",
        subjects="Python; Pemrograman",
        ddc="005.133",
        summary="Buku tentang Python.",
    )
    record = from_bib(bib)
    assert len(record.leader) == 24
    assert record.control_fields["001"] == str(bib.pk)
    tags = [tag for tag, _i1, _i2, _subs in record.data_fields]
    for expected in ("020", "041", "082", "100", "245", "264", "520", "650"):
        assert expected in tags
    # Dua subjek dipisah menjadi dua field 650.
    assert tags.count("650") == 2

    data = encode_marc(record)
    parsed = parse_marc(data)[0]
    fields = to_bib_fields(parsed)
    assert fields["title"] == "Pemrograman Python Modern"
    assert fields["author"] == "Budi Santoso"
    assert fields["publisher"] == "Pustaka Nusantara"
    assert fields["publication_year"] == 2021
    assert fields["language"] == "Indonesia"
    assert fields["isbn"] == "9780306406157"
    assert fields["subjects"] == "Python; Pemrograman"
    assert fields["ddc"] == "005.133"
    assert fields["summary"] == "Buku tentang Python."


@pytest.mark.django_db
def test_from_bib_splits_subjects_comma_and_handles_empty_optional_fields():
    bib = BibliographicRecord.objects.create(
        title="Buku Minimal", subjects="Fiksi, Sejarah; Biografi"
    )
    record = from_bib(bib)
    tags = [tag for tag, _i1, _i2, _subs in record.data_fields]
    assert tags == ["245", "650", "650", "650"]
    assert to_bib_fields(encode_and_parse(record))["subjects"] == "Fiksi; Sejarah; Biografi"
    assert to_bib_fields(encode_and_parse(record))["publication_year"] is None


# Encode lalu parse satu record untuk pemeriksaan roundtrip.
def encode_and_parse(record):
    return parse_marc(encode_marc(record))[0]


# ---------- Import view ----------


@pytest.mark.django_db
def test_marc_import_permissions_and_form(client):
    anon = client.get(IMPORT_URL)
    assert anon.status_code == 302
    assert "/staf/login/" in anon.url

    member = User.objects.create_user(username="anggota-marc", password="rahasia123")
    client.force_login(member)
    assert client.get(IMPORT_URL).status_code == 403
    assert client.post(IMPORT_URL).status_code == 403

    plain = make_staff("staf-marc-polos")
    client.force_login(plain)
    assert client.get(IMPORT_URL).status_code == 403

    viewer = make_staff("staf-marc-lihat", "view_bibliographicrecord")
    client.force_login(viewer)
    assert client.get(IMPORT_URL).status_code == 403
    assert client.post(IMPORT_URL).status_code == 403

    adder = make_staff(
        "staf-marc-tambah", "view_bibliographicrecord", "add_bibliographicrecord"
    )
    client.force_login(adder)
    page = client.get(IMPORT_URL)
    assert page.status_code == 200
    assert b'data-testid="marc-import-file-input"' in page.content
    assert b'data-testid="marc-import-submit-button"' in page.content
    assert b'data-testid="marc-export-link"' in page.content


@pytest.mark.django_db
def test_marc_import_creates_records_and_audit(client):
    staff = make_staff("staf-marc-impor", "add_bibliographicrecord")
    client.force_login(staff)
    records = [
        MarcRecord(
            control_fields={"001": "1"},
            data_fields=[
                ("020", " ", " ", [("a", "9780306406157")]),
                ("041", " ", " ", [("a", "ind")]),
                ("100", "1", " ", [("a", "Budi Santoso")]),
                ("245", "1", "0", [("a", "Judul Pertama /")]),
                ("264", " ", "1", [("b", "Penerbit A"), ("c", "2020")]),
                ("650", " ", "0", [("a", "Python")]),
            ],
        ),
        MarcRecord(
            control_fields={"001": "2"},
            data_fields=[("245", "0", "0", [("a", "Judul Kedua")])],
        ),
    ]
    data = b"".join(encode_marc(r) for r in records)
    response = client.post(IMPORT_URL, {"file": mrc_upload("koleksi.mrc", data)})
    assert response.status_code == 200
    assert b'data-testid="marc-import-result"' in response.content
    assert BibliographicRecord.objects.count() == 2
    first = BibliographicRecord.objects.get(title="Judul Pertama")
    assert first.author == "Budi Santoso"
    assert first.isbn == "9780306406157"
    assert first.publication_year == 2020
    assert first.language == "Indonesia"
    assert AuditLog.objects.filter(action="catalog.marc_import").exists()
    assert response.context["result"]["created"] == 2
    assert response.context["result"]["skipped"] == 0


@pytest.mark.django_db
def test_marc_import_skips_duplicate_isbn_and_empty_title(client):
    BibliographicRecord.objects.create(title="Sudah Ada", isbn="9780306406157")
    staff = make_staff("staf-marc-duplikat", "add_bibliographicrecord")
    client.force_login(staff)
    records = [
        MarcRecord(
            data_fields=[
                ("020", " ", " ", [("a", "9780306406157")]),
                ("245", "0", "0", [("a", "Duplikat ISBN")]),
            ]
        ),
        MarcRecord(
            data_fields=[
                ("020", " ", " ", [("a", "9781111111111")]),
                ("245", "0", "0", [("a", "Judul Baru")]),
            ]
        ),
        MarcRecord(data_fields=[("100", "1", " ", [("a", "Tanpa Judul")])]),
    ]
    data = b"".join(encode_marc(r) for r in records)
    response = client.post(IMPORT_URL, {"file": mrc_upload("campur.mrc", data)})
    assert response.status_code == 200
    assert response.context["result"]["created"] == 1
    assert response.context["result"]["skipped"] == 2
    assert BibliographicRecord.objects.filter(title="Judul Baru").exists()
    assert not BibliographicRecord.objects.filter(title="Duplikat ISBN").exists()


@pytest.mark.django_db
def test_marc_import_invalid_file_and_missing_file(client):
    staff = make_staff("staf-marc-gagal", "add_bibliographicrecord")
    client.force_login(staff)

    missing = client.post(IMPORT_URL, {})
    assert missing.status_code == 200
    assert missing.context["error"]
    assert b'data-testid="marc-import-error"' in missing.content

    broken = client.post(IMPORT_URL, {"file": mrc_upload("rusak.mrc", b"bukan-marc")})
    assert broken.status_code == 200
    assert broken.context["error"]
    assert BibliographicRecord.objects.count() == 0


# ---------- Export view ----------


@pytest.mark.django_db
def test_marc_export_requires_view_permission(client):
    anon = client.get(EXPORT_URL)
    assert anon.status_code == 302
    assert "/staf/login/" in anon.url

    member = User.objects.create_user(username="anggota-ekspor", password="rahasia123")
    client.force_login(member)
    assert client.get(EXPORT_URL).status_code == 403

    plain = make_staff("staf-ekspor-polos")
    client.force_login(plain)
    assert client.get(EXPORT_URL).status_code == 403


@pytest.mark.django_db
def test_marc_export_returns_encoded_bytes_and_headers(client):
    BibliographicRecord.objects.create(
        title="Pemrograman Python", author="Budi", publication_year=2020, language="Indonesia"
    )
    BibliographicRecord.objects.create(title="Sains Modern", isbn="9780306406157")
    viewer = make_staff("staf-ekspor", "view_bibliographicrecord")
    client.force_login(viewer)
    response = client.get(EXPORT_URL)
    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/marc")
    assert "attachment" in response["Content-Disposition"]
    assert ".mrc" in response["Content-Disposition"]
    records = parse_marc(response.content)
    assert len(records) == 2
    titles = {to_bib_fields(r)["title"] for r in records}
    assert titles == {"Pemrograman Python", "Sains Modern"}


# ---------- Authority model & CRUD ----------


@pytest.mark.django_db
def test_authority_model_unique_and_ordering():
    Authority.objects.create(heading="Budi Santoso", heading_type="personal")
    Authority.objects.create(heading="Budi Santoso", heading_type="subject")
    Authority.objects.create(heading="Andi", heading_type="personal")
    assert list(Authority.objects.values_list("heading", flat=True)) == [
        "Andi",
        "Budi Santoso",
        "Budi Santoso",
    ]
    with pytest.raises(IntegrityError):
        Authority.objects.create(heading="Budi Santoso", heading_type="personal")
    assert set(Authority.HeadingType.values) == {"personal", "corporate", "subject", "uniform"}
    assert Authority._meta.get_field("heading").max_length == 255


@pytest.mark.django_db
def test_authority_crud_permissions_and_404(client):
    anon = client.get(AUTHORITY_URL)
    assert anon.status_code == 302
    assert "/staf/login/" in anon.url

    member = User.objects.create_user(username="anggota-auth", password="rahasia123")
    client.force_login(member)
    assert client.get(AUTHORITY_URL).status_code == 403

    plain = make_staff("staf-auth-polos")
    client.force_login(plain)
    assert client.get(AUTHORITY_URL).status_code == 403
    assert client.post(AUTHORITY_URL, {"heading": "X", "heading_type": "personal"}).status_code == 403

    viewer = make_staff("staf-auth-lihat", "view_authority")
    client.force_login(viewer)
    assert client.get(AUTHORITY_URL).status_code == 200
    assert client.post(AUTHORITY_URL, {"heading": "X", "heading_type": "personal"}).status_code == 403
    assert client.post(AUTHORITY_URL + "1/ubah/", {"heading": "X"}).status_code == 403
    assert client.post(AUTHORITY_URL + "1/hapus/").status_code == 403

    adder = make_staff("staf-auth-tambah", "add_authority")
    client.force_login(adder)
    # Tanpa view_authority, daftar tetap ditolak 403.
    assert client.get(AUTHORITY_URL).status_code == 403

    full = make_staff(
        "staf-auth-penuh",
        "view_authority",
        "add_authority",
        "change_authority",
        "delete_authority",
    )
    client.force_login(full)
    assert client.get(AUTHORITY_URL + "99999/ubah/").status_code == 404
    assert client.post(AUTHORITY_URL + "99999/hapus/").status_code == 404


@pytest.mark.django_db
def test_authority_create_list_edit_delete_with_audit(client):
    staff = make_staff(
        "staf-auth-crud",
        "view_authority",
        "add_authority",
        "change_authority",
        "delete_authority",
    )
    client.force_login(staff)

    # Halaman daftar memuat form tambah dengan data-testid kontrak.
    page = client.get(AUTHORITY_URL)
    assert page.status_code == 200
    assert b'data-testid="authority-heading-input"' in page.content
    assert b'data-testid="authority-save-button"' in page.content

    created = client.post(
        AUTHORITY_URL,
        {
            "heading": "Budi Santoso",
            "heading_type": "personal",
            "see_also": "Santoso, Budi",
            "source": "LC",
        },
    )
    assert created.status_code == 302
    authority = Authority.objects.get(heading="Budi Santoso")
    assert authority.heading_type == "personal"
    assert authority.see_also == "Santoso, Budi"
    assert AuditLog.objects.filter(
        action="authority.create", entity_type="catalog.authority", entity_id=str(authority.pk)
    ).exists()

    # Daftar menampilkan heading.
    listing = client.get(AUTHORITY_URL)
    assert b"Budi Santoso" in listing.content

    # Duplikat heading+tipe: tidak membuat record baru, tampil error validasi.
    duplicate = client.post(AUTHORITY_URL, {"heading": "Budi Santoso", "heading_type": "personal"})
    assert duplicate.status_code == 200
    assert Authority.objects.filter(heading="Budi Santoso").count() == 1

    # Edit via GET form lalu POST.
    edit_page = client.get(f"{AUTHORITY_URL}{authority.pk}/ubah/")
    assert edit_page.status_code == 200
    assert b'data-testid="authority-heading-input"' in edit_page.content
    updated = client.post(
        f"{AUTHORITY_URL}{authority.pk}/ubah/",
        {
            "heading": "Budi Santoso, 1970-",
            "heading_type": "personal",
            "see_also": "Santoso, Budi",
            "source": "LC",
        },
    )
    assert updated.status_code == 302
    authority.refresh_from_db()
    assert authority.heading == "Budi Santoso, 1970-"
    assert AuditLog.objects.filter(
        action="authority.update", entity_id=str(authority.pk)
    ).exists()

    # Hapus hanya via POST; GET ditolak 405.
    pk = authority.pk
    assert client.get(f"{AUTHORITY_URL}{pk}/hapus/").status_code == 405
    deleted = client.post(f"{AUTHORITY_URL}{pk}/hapus/")
    assert deleted.status_code == 302
    assert not Authority.objects.filter(pk=pk).exists()
    assert AuditLog.objects.filter(action="authority.delete", entity_id=str(pk)).exists()


@pytest.mark.django_db
def test_authority_create_page_route(client):
    staff = make_staff("staf-auth-form", "view_authority", "add_authority")
    client.force_login(staff)
    page = client.get(AUTHORITY_URL + "baru/")
    assert page.status_code == 200
    assert b'data-testid="authority-heading-input"' in page.content


# ---------- Navigasi katalog ----------


@pytest.mark.django_db
def test_catalog_nav_gates_marc_and_authority_links(client):
    viewer = make_staff("nav-marc-lihat", "view_bibliographicrecord")
    client.force_login(viewer)
    index = client.get("/staf/katalog/")
    assert b'data-testid="staff-nav-marc-import"' not in index.content
    assert b'data-testid="staff-nav-authority"' not in index.content

    adder = make_staff("nav-marc-tambah", "view_bibliographicrecord", "add_bibliographicrecord")
    client.force_login(adder)
    index = client.get("/staf/katalog/")
    assert b'data-testid="staff-nav-marc-import"' in index.content
    assert b'data-testid="staff-nav-authority"' not in index.content

    authority_viewer = make_staff(
        "nav-auth-lihat", "view_bibliographicrecord", "view_authority"
    )
    client.force_login(authority_viewer)
    index = client.get("/staf/katalog/")
    assert b'data-testid="staff-nav-authority"' in index.content
    assert b'data-testid="staff-nav-marc-import"' not in index.content


# Pastikan admin mendaftarkan model Authority.
def test_authority_registered_in_admin():
    from django.contrib import admin

    assert admin.site.is_registered(Authority)
