from dataclasses import dataclass, field
from io import BytesIO

from django.core.exceptions import ValidationError
from django.db import DataError, IntegrityError, transaction
from django.utils.translation import gettext as _
from openpyxl import Workbook, load_workbook

from core.excel import safe_excel_cell

from .models import BibliographicRecord, Item

# Urutan nama kolom header pada file Excel ekspor/impor katalog.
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


# Ringkasan hasil impor katalog Excel.
@dataclass
class CatalogImportResult:
    created_bib: int = 0      # jumlah bibliografi baru yang dibuat
    created_items: int = 0    # jumlah item baru yang dibuat
    skipped: int = 0          # jumlah baris yang dilewati karena error
    errors: list[str] = field(default_factory=list)  # pesan error per baris


def _text(value) -> str:
    # Nilai None menjadi string kosong; nilai lain diubah ke string dan di-trim.
    if value is None:
        return ""
    return str(value).strip()


def _optional_int(value) -> int | None:
    # Sel kosong menghasilkan None (field opsional).
    if value is None or str(value).strip() == "":
        return None
    # Boolean ditolak karena Python menganggap bool sebagai int.
    if isinstance(value, bool):
        raise TypeError(_("format angka tidak valid"))
    # Float hanya diterima jika bernilai bulat sempurna.
    if isinstance(value, float):
        if not value.is_integer():
            raise ValueError(_("format angka tidak valid"))
        return int(value)
    # Selain itu coba konversi string ke int (melempar ValueError jika gagal).
    return int(str(value).strip())


def _optional_text(row, cell, name: str, max_length: int) -> str:
    # Ambil teks sel lalu validasi panjang maksimum sesuai batas model.
    value = _text(cell(row, name))
    if len(value) > max_length:
        raise ValueError(
            _("kolom %(name)s maksimal %(max_length)s karakter")
            % {"name": name, "max_length": max_length}
        )
    return value


def _required_text(row, cell, name: str, max_length: int) -> str:
    # Ambil teks sel, wajib tidak kosong, dan tidak melebihi panjang maksimum.
    value = _text(cell(row, name))
    if not value:
        raise ValueError(_("%(name)s wajib diisi") % {"name": name})
    if len(value) > max_length:
        raise ValueError(
            _("kolom %(name)s maksimal %(max_length)s karakter")
            % {"name": name, "max_length": max_length}
        )
    return value


def _enum_value(row, cell, name: str, allowed, default: str) -> str:
    # Ambil nilai enum dari sel; kosong memakai nilai default.
    value = _text(cell(row, name)) or default
    # Tolak nilai yang tidak terdaftar pada pilihan model.
    if value not in allowed:
        raise ValueError(
            _("nilai %(name)s tidak dikenal: %(value)s") % {"name": name, "value": value}
        )
    return value


def export_catalog_workbook() -> BytesIO:
    # Buat workbook Excel baru dengan satu sheet "Katalog".
    wb = Workbook()
    ws = wb.active
    # Workbook baru selalu punya sheet aktif; pastikan ke pemeriksa tipe.
    assert ws is not None
    ws.title = "Katalog"
    # Tulis baris header (setiap sel melalui safe_excel_cell untuk cegah formula injection).
    ws.append([safe_excel_cell(value) for value in CATALOG_HEADERS])
    # Ambil semua bibliografi beserta item-nya dalam urutan id (hindari N+1 query).
    for bib in BibliographicRecord.objects.prefetch_related("items").order_by("id"):
        # Satu baris per item; jika bib belum punya item, tetap tulis satu baris dengan kolom item kosong.
        items = list(bib.items.all()) or [None]
        for item in items:
            # Susun nilai sesuai urutan CATALOG_HEADERS.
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
                # Harga (sen) dikonversi ke rupiah bulat; kosong jika item/tidak ada harga.
                (
                    (item.replacement_price_cents or 0) // 100
                    if item and item.replacement_price_cents is not None
                    else ""
                ),
            ]
            ws.append([safe_excel_cell(value) for value in values])
    # Simpan workbook ke memori lalu kembalikan pointer ke awal agar bisa dibaca pemanggil.
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _import_catalog_row(row, cell) -> bool:
    # Baca & validasi judul dan barcode (wajib).
    title = _required_text(row, cell, "judul", 255)
    barcode = _required_text(row, cell, "barcode", 64)
    # Barcode harus unik; tolak jika sudah terdaftar.
    if Item.objects.filter(barcode=barcode).exists():
        raise ValueError(_("barcode %(barcode)s sudah ada") % {"barcode": barcode})

    # Baca field teks opsional dengan batas panjang sesuai model.
    author = _optional_text(row, cell, "pengarang", 255)
    publisher = _optional_text(row, cell, "penerbit", 255)
    language = _optional_text(row, cell, "bahasa", 32)
    isbn = _optional_text(row, cell, "isbn", 32)
    subjects = _text(cell(row, "subjek"))
    ddc = _optional_text(row, cell, "ddc", 32)
    summary = _text(cell(row, "ringkasan"))
    location = _optional_text(row, cell, "lokasi", 64)

    # Tahun publikasi harus dalam rentang wajar 1..9999.
    year = _optional_int(cell(row, "tahun"))
    if year is not None and not (1 <= year <= 9999):
        raise ValueError(_("tahun tidak valid"))
    # Harga pengganti (rupiah) dibatasi 0..20 juta.
    rupiah = _optional_int(cell(row, "harga_pengganti"))
    if rupiah is not None and not (0 <= rupiah <= 20_000_000):
        raise ValueError(_("harga pengganti tidak valid"))

    # Validasi nilai enum jenis/status/kondisi dengan default bila kosong.
    item_type = _enum_value(row, cell, "jenis", Item.Type.values, Item.Type.BOOK)
    status = _enum_value(row, cell, "status", Item.Status.values, Item.Status.AVAILABLE)
    condition = _enum_value(row, cell, "kondisi", Item.Condition.values, Item.Condition.GOOD)

    # Cari bibliografi yang sudah ada: berdasarkan ISBN jika ada, selain itu judul+pengarang.
    bib = None
    if isbn:
        bib = BibliographicRecord.objects.filter(isbn=isbn).first()
    else:
        bib = BibliographicRecord.objects.filter(title=title, author=author).first()
    # Tandai apakah bibliografi baru dibuat (untuk statistik hasil impor).
    created_bib = False
    # Buat bibliografi baru bila belum ditemukan.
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
    # Buat item baru yang menunjuk ke bibliografi tsb; harga dikonversi rupiah -> sen.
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
    # Siapkan penampung hasil impor.
    result = CatalogImportResult()
    # Buka workbook Excel (hanya nilai, bukan formula).
    wb = load_workbook(file, data_only=True)
    # Gunakan sheet "Katalog" bila ada; jika tidak, sheet aktif.
    ws = wb["Katalog"] if "Katalog" in wb.sheetnames else wb.active
    # Sheet hasil pilihan harus ada sebelum nilainya dibaca.
    assert ws is not None
    # Baca seluruh nilai sel menjadi list of rows.
    rows = list(ws.values)
    # File tanpa baris sama sekali dianggap error.
    if not rows:
        raise ValueError("Berkas Excel kosong.")
    # Normalisasi header: trim, lowercase, sel kosong jadi "".
    headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    # Kolom wajib harus ada pada header.
    missing = [name for name in ("judul", "barcode") if name not in headers]
    if missing:
        raise ValueError(f"Kolom wajib tidak ditemukan: {', '.join(missing)}.")
    # Map nama kolom -> index untuk lookup cepat.
    col = {name: idx for idx, name in enumerate(headers)}

    # Helper pengambil nilai sel berdasarkan nama kolom; None bila kolom/baris tak punya nilai.
    def cell(row, name):
        idx = col.get(name)
        if idx is None or idx >= len(row):
            return None
        return row[idx]

    # Transaksi luar: semua baris diproses sebagai satu operasi besar.
    with transaction.atomic():
        # Iterasi data mulai baris ke-2 (line_no diskalai 1-based termasuk header).
        for line_no, row in enumerate(rows[1:], start=2):
            # Lewati baris yang seluruh selnya kosong.
            if not any(v is not None and str(v).strip() != "" for v in row):
                continue
            try:
                # Savepoint per baris agar error satu baris tidak membatalkan baris lain.
                with transaction.atomic():
                    created_bib = _import_catalog_row(row, cell)
            except (ValueError, TypeError) as exc:
                # Error validasi data: catat baris dilewati beserta pesannya.
                result.skipped += 1
                result.errors.append(f"Baris {line_no}: {exc}.")
            except (IntegrityError, DataError, ValidationError):
                # Error integritas/format database: catat tanpa detail internal.
                result.skipped += 1
                result.errors.append(f"Baris {line_no}: data tidak valid.")
            else:
                # Baris sukses: perbarui statistik.
                if created_bib:
                    result.created_bib += 1
                result.created_items += 1
    return result
