from datetime import date
from io import BytesIO

import pytest
from django.contrib.auth.models import Permission, User
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook, load_workbook

from catalog.excel import (
    CATALOG_HEADERS,
    export_catalog_workbook,
    import_catalog_workbook,
)
from catalog.models import BibliographicRecord, Item
from patrons.excel import (
    PATRON_HEADERS,
    export_patrons_workbook,
    import_patrons_workbook,
)
from patrons.models import Patron
from patrons.services import register_patron


def workbook_bytes(headers, rows, title="Katalog"):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.django_db
def test_catalog_export_contains_headers_and_rows():
    bib = BibliographicRecord.objects.create(
        title="Buku Ekspor", author="Penulis", isbn="978-1", publication_year=2024
    )
    Item.objects.create(
        bib=bib,
        barcode="BC-EXP",
        item_type="book",
        location_code="RAK-1",
        status="available",
        replacement_price_cents=5000000,
    )
    data = export_catalog_workbook().getvalue()
    wb = load_workbook(BytesIO(data))
    ws = wb["Katalog"]
    rows = list(ws.values)
    assert list(rows[0]) == CATALOG_HEADERS
    assert rows[1][0] == "Buku Ekspor"
    assert rows[1][9] == "BC-EXP"
    assert rows[1][14] == 50000


@pytest.mark.django_db
def test_catalog_import_creates_bib_items_and_reports_errors():
    data = workbook_bytes(
        CATALOG_HEADERS,
        [
            ["Buku Baru", "Ani", "Pustaka", 2025, "Indonesia", "978-2", "sains", "500", "ringkas", "BC-1", "book", "RAK-2", "good", "available", 75000],
            ["", "Tanpa Judul", "", None, "", "", "", "", "", "BC-X", "book", "", "good", "available", ""],
            ["Buku Duplikat", "Ani", "", None, "", "978-2", "", "", "", "BC-1", "book", "", "good", "available", ""],
        ],
    )
    result = import_catalog_workbook(BytesIO(data))
    assert result.created_bib == 1
    assert result.created_items == 1
    assert result.skipped == 2
    assert len(result.errors) == 2
    bib = BibliographicRecord.objects.get(title="Buku Baru")
    assert bib.isbn == "978-2"
    item = Item.objects.get(barcode="BC-1")
    assert item.bib == bib
    assert item.replacement_price_cents == 7500000


@pytest.mark.django_db
def test_catalog_import_reuses_existing_bib_by_isbn_and_rejects_blank_barcode():
    data = workbook_bytes(
        CATALOG_HEADERS,
        [
            ["Buku Satu", "A", "", None, "", "978-9", "", "", "", "BC-A", "book", "", "good", "available", ""],
            ["Buku Satu", "A", "", None, "", "978-9", "", "", "", "BC-B", "journal", "", "fair", "processing", ""],
            ["Judul Tanpa Eksemplar", "B", "", None, "", "", "", "", "", "", "", "", "", "", ""],
        ],
    )
    result = import_catalog_workbook(BytesIO(data))
    assert result.created_bib == 1
    assert result.created_items == 2
    assert result.skipped == 1
    assert len(result.errors) == 1
    bib = BibliographicRecord.objects.get(isbn="978-9")
    assert bib.items.count() == 2
    assert not BibliographicRecord.objects.filter(title="Judul Tanpa Eksemplar").exists()


@pytest.mark.django_db
def test_patron_export_and_import_with_opt_in_and_duplicates():
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    register_patron(
        member_no="M001",
        full_name="Siti",
        email="siti@example.id",
        phone="0812",
        category="general",
        membership_expires_at=date(2027, 12, 31),
        actor=staff,
        initial_password="rahasia123",
        history_retention_opt_in=True,
    )
    data = export_patrons_workbook().getvalue()
    wb = load_workbook(BytesIO(data))
    ws = wb["Anggota"]
    rows = list(ws.values)
    assert list(rows[0]) == PATRON_HEADERS
    assert rows[1][0] == "M001"
    assert rows[1][7] == "ya"

    import_data = workbook_bytes(
        PATRON_HEADERS,
        [
            ["M002", "Budi", "budi@example.id", "0813", "student", "2027-06-30", "rahasia123", "tidak"],
            ["M003", "Rina", "rina@example.id", "", "teacher", date(2027, 1, 15), "rahasia456", "ya"],
            ["M001", "Duplikat", "dup@example.id", "", "general", "2027-01-01", "rahasia789", "tidak"],
            ["M004", "Pendek", "p4@example.id", "", "general", "2027-01-01", "123", "tidak"],
        ],
        title="Anggota",
    )
    result = import_patrons_workbook(BytesIO(import_data), actor=staff)
    assert result.created == 2
    assert result.skipped == 2
    assert len(result.errors) == 2
    budi = Patron.objects.get(member_no="M002")
    assert budi.user.check_password("rahasia123")
    assert budi.category == "student"
    assert budi.history_retention_opt_in is False
    assert Patron.objects.get(member_no="M003").history_retention_opt_in is True


@pytest.mark.django_db
def test_catalog_import_export_views_and_permissions(client):
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    bib = BibliographicRecord.objects.create(title="Katalog UI")
    Item.objects.create(bib=bib, barcode="BC-UI")
    client.force_login(staff)
    assert client.get("/staf/katalog/").status_code == 403
    assert client.get("/staf/katalog/ekspor/").status_code == 403
    assert client.post("/staf/katalog/impor/").status_code == 403
    staff.user_permissions.add(
        Permission.objects.get(codename="view_bibliographicrecord"),
        Permission.objects.get(codename="add_bibliographicrecord"),
    )
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)

    index = client.get("/staf/katalog/")
    assert index.status_code == 200
    assert b"Katalog UI" in index.content
    assert b'data-testid="catalog-export-link"' in index.content

    export = client.get("/staf/katalog/ekspor/")
    assert export.status_code == 200
    assert export["Content-Type"] == (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "attachment" in export["Content-Disposition"]
    assert load_workbook(BytesIO(export.content))["Katalog"].max_row == 2

    bad = client.post(
        "/staf/katalog/impor/",
        {"file": SimpleUploadedFile("bad.xlsx", b"not-an-excel", content_type="application/octet-stream")},
    )
    assert bad.status_code == 200
    assert b"tidak" in bad.content.lower() or b"gagal" in bad.content.lower()

    upload = SimpleUploadedFile(
        "katalog.xlsx",
        workbook_bytes(
            CATALOG_HEADERS,
            [["Buku Upload", "A", "", None, "", "978-UP", "", "", "", "BC-UP", "book", "", "good", "available", ""]],
        ),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response = client.post("/staf/katalog/impor/", {"file": upload})
    assert response.status_code == 200
    assert b"1" in response.content
    assert Item.objects.filter(barcode="BC-UP").exists()


@pytest.mark.django_db
def test_patron_import_export_views_and_permissions(client):
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    client.force_login(staff)
    assert client.get("/staf/anggota/ekspor/").status_code == 403
    assert client.post("/staf/anggota/impor/").status_code == 403
    staff.user_permissions.add(
        Permission.objects.get(codename="view_patron"),
        Permission.objects.get(codename="add_patron"),
        Permission.objects.get(codename="can_export_patrons"),
    )
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    export = client.get("/staf/anggota/ekspor/")
    assert export.status_code == 200
    assert "attachment" in export["Content-Disposition"]
    assert load_workbook(BytesIO(export.content))["Anggota"].max_row == 1

    upload = SimpleUploadedFile(
        "anggota.xlsx",
        workbook_bytes(
            PATRON_HEADERS,
            [["M100", "Anggota Upload", "m100@example.id", "", "general", "2027-12-31", "rahasia123", "tidak"]],
            title="Anggota",
        ),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response = client.post("/staf/anggota/impor/", {"file": upload})
    assert response.status_code == 200
    assert Patron.objects.filter(member_no="M100").exists()
    page = client.get("/staf/anggota/impor/")
    assert b'data-testid="import-file-input"' in page.content
    assert b'data-testid="import-submit-button"' in page.content


@pytest.mark.django_db
def test_exports_sanitize_formula_injection_in_catalog_and_patrons():
    bib = BibliographicRecord.objects.create(title="=CMD|'/C calc'!A0", author="@SUM(1,2)")
    Item.objects.create(bib=bib, barcode="BC-FORMULA")
    staff = User.objects.create_user("staf-f", password="x", is_staff=True)
    register_patron(
        member_no="M-F", full_name="+EVIL()", email="m-f@example.id", phone="@0812",
        category="general", membership_expires_at=date(2027, 12, 31), actor=staff,
        initial_password="rahasia123",
    )
    ws_cat = load_workbook(BytesIO(export_catalog_workbook().getvalue()))["Katalog"]
    assert ws_cat.cell(row=2, column=1).value == "'=CMD|'/C calc'!A0"
    assert ws_cat.cell(row=2, column=1).data_type == "s"
    assert ws_cat.cell(row=2, column=2).value == "'@SUM(1,2)"
    assert ws_cat.cell(row=2, column=2).data_type == "s"

    ws_pat = load_workbook(BytesIO(export_patrons_workbook().getvalue()))["Anggota"]
    assert ws_pat.cell(row=2, column=2).value == "'+EVIL()"
    assert ws_pat.cell(row=2, column=2).data_type == "s"
    assert ws_pat.cell(row=2, column=4).value == "'@0812"
    assert ws_pat.cell(row=2, column=4).data_type == "s"


@pytest.mark.django_db
def test_catalog_import_rejects_invalid_rows_without_partial_books():
    data = workbook_bytes(
        CATALOG_HEADERS,
        [
            ["Valid", "A", "", 2025, "", "", "", "", "", "BC-VALID", "book", "", "good", "available", ""],
            ["Tahun Jumbo", "", "", 70000, "", "", "", "", "", "BC-YEAR", "book", "", "good", "available", ""],
            ["Harga Negatif", "", "", 2025, "", "", "", "", "", "BC-NEG", "book", "", "good", "available", -5],
            ["Jenis Invalid", "", "", 2025, "", "", "", "", "", "BC-TYPE", "availabel", "", "good", "available", ""],
            ["X" * 300, "", "", 2025, "", "", "", "", "", "BC-LONG", "book", "", "good", "available", ""],
            ["Tanpa Barcode", "", "", 2025, "", "", "", "", "", "", "book", "", "good", "available", ""],
        ],
    )
    result = import_catalog_workbook(BytesIO(data))
    assert result.created_bib == 1
    assert result.created_items == 1
    assert result.skipped == 5
    assert len(result.errors) == 5
    assert list(BibliographicRecord.objects.values_list("title", flat=True)) == ["Valid"]
    assert Item.objects.filter(barcode="BC-VALID").exists()
    for title in ["Tahun Jumbo", "Harga Negatif", "Jenis Invalid", "Tanpa Barcode"]:
        assert not BibliographicRecord.objects.filter(title=title).exists()
    assert not BibliographicRecord.objects.filter(title__startswith="XXXX").exists()


@pytest.mark.django_db
def test_catalog_import_requires_barcode_header():
    headers = [h for h in CATALOG_HEADERS if h != "barcode"]
    data = workbook_bytes(
        headers,
        [["Buku", "A", "", 2025, "", "", "", "", "", "book", "", "good", "available", ""]],
    )
    with pytest.raises(ValueError) as exc:
        import_catalog_workbook(BytesIO(data))
    assert "barcode" in str(exc.value)


@pytest.mark.django_db
def test_patron_import_rejects_overlong_rows_without_crashing():
    staff = User.objects.create_user("staf-p", password="x", is_staff=True)
    data = workbook_bytes(
        PATRON_HEADERS,
        [
            ["M200", "Valid", "m200@example.id", "", "general", "2027-01-01", "rahasia123", "tidak"],
            ["M201", "N" * 300, "m201@example.id", "", "general", "2027-01-01", "rahasia123", "tidak"],
            ["M202", "Email Panjang", "e" * 250 + "@example.id", "", "general", "2027-01-01", "rahasia123", "tidak"],
            ["M" * 100, "Nomor Panjang", "m203@example.id", "", "general", "2027-01-01", "rahasia123", "tidak"],
        ],
        title="Anggota",
    )
    result = import_patrons_workbook(BytesIO(data), actor=staff)
    assert result.created == 1
    assert result.skipped == 3
    assert len(result.errors) == 3
    assert list(Patron.objects.values_list("member_no", flat=True)) == ["M200"]


@pytest.mark.django_db
def test_patron_export_requires_export_permission(client):
    from django.contrib.auth.models import Group

    from core.roles import ensure_roles

    ensure_roles()
    staff = User.objects.create_user("staff-circulation", password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name="Petugas Sirkulasi"))
    client.force_login(staff)
    assert client.get("/staf/anggota/ekspor/").status_code == 403

    librarian = User.objects.create_user("pustakawan", password="x", is_staff=True)
    librarian.groups.add(Group.objects.get(name="Pustakawan"))
    client.force_login(librarian)
    assert client.get("/staf/anggota/ekspor/").status_code == 200
