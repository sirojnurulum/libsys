from dataclasses import dataclass, field
from io import BytesIO

from django.core.exceptions import ValidationError
from django.db import DataError, IntegrityError, transaction
from openpyxl import Workbook, load_workbook

from core.excel import safe_excel_cell

from .models import BibliographicRecord, Item

CATALOG_HEADERS = [
    "judul",
    "pengarang",
    "penerbit",
    "tahun",
    "bahasa",
    "isbn",
    "subjek",
    "ddc",
    "ringkasan",
    "barcode",
    "jenis",
    "lokasi",
    "kondisi",
    "status",
    "harga_pengganti",
]


@dataclass
class CatalogImportResult:
    created_bib: int = 0
    created_items: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


def _text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _optional_int(value) -> int | None:
    if value is None or str(value).strip() == "":
        return None
    if isinstance(value, bool):
        raise TypeError("format angka tidak valid")
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError("format angka tidak valid")
        return int(value)
    return int(str(value).strip())


def _optional_text(row, cell, name: str, max_length: int) -> str:
    value = _text(cell(row, name))
    if len(value) > max_length:
        raise ValueError(f"kolom {name} maksimal {max_length} karakter")
    return value


def _required_text(row, cell, name: str, max_length: int) -> str:
    value = _text(cell(row, name))
    if not value:
        raise ValueError(f"{name} wajib diisi")
    if len(value) > max_length:
        raise ValueError(f"kolom {name} maksimal {max_length} karakter")
    return value


def _enum_value(row, cell, name: str, allowed, default: str) -> str:
    value = _text(cell(row, name)) or default
    if value not in allowed:
        raise ValueError(f"nilai {name} tidak dikenal: {value}")
    return value


def export_catalog_workbook() -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Katalog"
    ws.append([safe_excel_cell(value) for value in CATALOG_HEADERS])
    for bib in BibliographicRecord.objects.prefetch_related("items").order_by("id"):
        items = list(bib.items.all()) or [None]
        for item in items:
            values = [
                bib.title,
                bib.author,
                bib.publisher,
                bib.publication_year,
                bib.language,
                bib.isbn,
                bib.subjects,
                bib.ddc,
                bib.summary,
                item.barcode if item else "",
                item.item_type if item else "",
                item.location_code if item else "",
                item.condition if item else "",
                item.status if item else "",
                (
                    (item.replacement_price_cents or 0) // 100
                    if item and item.replacement_price_cents is not None
                    else ""
                ),
            ]
            ws.append([safe_excel_cell(value) for value in values])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _import_catalog_row(row, cell) -> bool:
    title = _required_text(row, cell, "judul", 255)
    barcode = _required_text(row, cell, "barcode", 64)
    if Item.objects.filter(barcode=barcode).exists():
        raise ValueError(f"barcode {barcode} sudah ada")

    author = _optional_text(row, cell, "pengarang", 255)
    publisher = _optional_text(row, cell, "penerbit", 255)
    language = _optional_text(row, cell, "bahasa", 32)
    isbn = _optional_text(row, cell, "isbn", 32)
    subjects = _text(cell(row, "subjek"))
    ddc = _optional_text(row, cell, "ddc", 32)
    summary = _text(cell(row, "ringkasan"))
    location = _optional_text(row, cell, "lokasi", 64)

    year = _optional_int(cell(row, "tahun"))
    if year is not None and not (1 <= year <= 9999):
        raise ValueError("tahun tidak valid")
    rupiah = _optional_int(cell(row, "harga_pengganti"))
    if rupiah is not None and not (0 <= rupiah <= 20_000_000):
        raise ValueError("harga pengganti tidak valid")

    item_type = _enum_value(row, cell, "jenis", Item.Type.values, Item.Type.BOOK)
    status = _enum_value(row, cell, "status", Item.Status.values, Item.Status.AVAILABLE)
    condition = _enum_value(row, cell, "kondisi", Item.Condition.values, Item.Condition.GOOD)

    bib = None
    if isbn:
        bib = BibliographicRecord.objects.filter(isbn=isbn).first()
    else:
        bib = BibliographicRecord.objects.filter(title=title, author=author).first()
    created_bib = False
    if bib is None:
        bib = BibliographicRecord.objects.create(
            title=title,
            author=author,
            publisher=publisher,
            publication_year=year,
            language=language,
            isbn=isbn,
            subjects=subjects,
            ddc=ddc,
            summary=summary,
        )
        created_bib = True
    Item.objects.create(
        bib=bib,
        barcode=barcode,
        item_type=item_type,
        location_code=location,
        condition=condition,
        status=status,
        replacement_price_cents=rupiah * 100 if rupiah is not None else None,
    )
    return created_bib


def import_catalog_workbook(file) -> CatalogImportResult:
    result = CatalogImportResult()
    wb = load_workbook(file, data_only=True)
    ws = wb["Katalog"] if "Katalog" in wb.sheetnames else wb.active
    rows = list(ws.values)
    if not rows:
        raise ValueError("Berkas Excel kosong.")
    headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    missing = [name for name in ("judul", "barcode") if name not in headers]
    if missing:
        raise ValueError(f"Kolom wajib tidak ditemukan: {', '.join(missing)}.")
    col = {name: idx for idx, name in enumerate(headers)}

    def cell(row, name):
        idx = col.get(name)
        if idx is None or idx >= len(row):
            return None
        return row[idx]

    with transaction.atomic():
        for line_no, row in enumerate(rows[1:], start=2):
            if not any(v is not None and str(v).strip() != "" for v in row):
                continue
            try:
                with transaction.atomic():
                    created_bib = _import_catalog_row(row, cell)
            except (ValueError, TypeError) as exc:
                result.skipped += 1
                result.errors.append(f"Baris {line_no}: {exc}.")
            except (IntegrityError, DataError, ValidationError):
                result.skipped += 1
                result.errors.append(f"Baris {line_no}: data tidak valid.")
            else:
                if created_bib:
                    result.created_bib += 1
                result.created_items += 1
    return result
