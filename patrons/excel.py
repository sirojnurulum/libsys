from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO

from django.core.exceptions import ValidationError
from django.db import DataError, IntegrityError, transaction
from django.utils.translation import gettext as _
from openpyxl import Workbook, load_workbook

from core.excel import safe_excel_cell

from .models import Patron
from .services import PatronError, register_patron

# Urutan & nama kolom header yang dipakai untuk ekspor dan dikenali saat impor
PATRON_HEADERS = [
    "nomor_anggota",
    "nama",
    "email",
    "telepon",
    "kategori",
    "masa_berlaku",
    "password_awal",
    "simpan_riwayat",
]


@dataclass
class PatronImportResult:
    # Ringkasan hasil impor: jumlah berhasil, jumlah dilewati, dan daftar pesan error per baris
    created: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


def _text(value) -> str:
    # Normalisasi nilai sel Excel menjadi string bersih (None -> "", lalu trim spasi)
    if value is None:
        return ""
    return str(value).strip()


def _truthy(value) -> bool:
    # Interpretasi nilai "ya/true/1" (tidak case-sensitive) sebagai boolean True
    return _text(value).lower() in {"ya", "yes", "1", "true", "y"}


def _parse_date(value) -> date:
    # Konversi nilai sel tanggal: datetime -> date, date -> apa adanya, teks ISO -> date
    # (format tidak dikenal akan melempar ValueError yang ditangkap caller)
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(_text(value))


def export_patrons_workbook() -> BytesIO:
    # Buat workbook Excel berisi seluruh data anggota dan kembalikan sebagai BytesIO (posisi di awal).
    wb = Workbook()
    ws = wb.active
    # Workbook baru selalu punya sheet aktif; pastikan ke pemeriksa tipe.
    assert ws is not None
    ws.title = _("Anggota")  # nama sheet yang juga dicari saat impor
    # Baris header; safe_excel_cell mencegah formula injection pada nilai sel
    ws.append([safe_excel_cell(value) for value in PATRON_HEADERS])
    # Data anggota diurutkan berdasarkan nomor anggota
    for patron in Patron.objects.order_by("member_no"):
        values = [
            patron.member_no,
            patron.full_name,
            patron.email,
            patron.phone,
            patron.category,
            patron.membership_expires_at.isoformat(),  # tanggal ditulis format ISO YYYY-MM-DD
            "",  # kolom password_awal sengaja dikosongkan saat ekspor (tidak membocorkan password)
            "ya" if patron.history_retention_opt_in else "tidak",
        ]
        ws.append([safe_excel_cell(value) for value in values])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)  # posisikan cursor di awal agar bisa dibaca ulang
    return buf


def _validate_lengths(*, member_no: str, full_name: str, email: str, phone: str) -> None:
    # Validasi panjang maksimum tiap kolom sesuai batas field model/User
    if len(member_no) > 32:
        raise ValueError(_("nomor anggota maksimal 32 karakter"))
    if len(full_name) > 255:
        raise ValueError(_("nama maksimal 255 karakter"))
    if len(email) > 254:
        raise ValueError(_("email maksimal 254 karakter"))
    if len(phone) > 32:
        raise ValueError(_("telepon maksimal 32 karakter"))


def import_patrons_workbook(file, *, actor) -> PatronImportResult:
    # Impor anggota dari file Excel yang diunggah. Tiap baris diproses dalam transaksi sendiri
    # (savepoint), sehingga baris gagal tidak membatalkan baris lain.
    result = PatronImportResult()
    wb = load_workbook(file, data_only=True)  # data_only=True -> baca nilai hasil formula, bukan rumusnya
    # Pakai sheet "Anggota" bila ada, jika tidak pakai sheet aktif
    ws = wb[_("Anggota")] if _("Anggota") in wb.sheetnames else wb.active
    # Sheet hasil pilihan harus ada sebelum nilainya dibaca.
    assert ws is not None
    rows = list(ws.values)
    if not rows:
        raise ValueError(_("Berkas Excel kosong."))
    # Normalisasi header baris pertama (huruf kecil, trim) lalu petakan nama kolom -> indeksnya
    headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    # Kolom nomor_anggota wajib ada sebagai penanda format file yang benar
    if "nomor_anggota" not in headers:
        raise ValueError(_("Kolom 'nomor_anggota' tidak ditemukan pada baris pertama."))
    col = {name: idx for idx, name in enumerate(headers)}

    def cell(row, name):
        # Ambil nilai sel berdasarkan nama kolom; None jika kolom tidak ada atau di luar panjang baris
        idx = col.get(name)
        if idx is None or idx >= len(row):
            return None
        return row[idx]

    with transaction.atomic():
        # Iterasi mulai baris data (indeks baris Excel 2), lewati baris yang benar-benar kosong
        for line_no, row in enumerate(rows[1:], start=2):
            if not any(v is not None and str(v).strip() != "" for v in row):
                continue
            try:
                # Savepoint per baris: jika baris gagal, hanya perubahan baris itu yang dibatalkan
                with transaction.atomic():
                    # Ambil & normalisasi seluruh kolom data
                    member_no = _text(cell(row, "nomor_anggota"))
                    full_name = _text(cell(row, "nama"))
                    email = _text(cell(row, "email"))
                    phone = _text(cell(row, "telepon"))
                    password = _text(cell(row, "password_awal"))
                    # Kategori kosong -> default "general"
                    category = _text(cell(row, "kategori")) or Patron.Category.GENERAL
                    # Field wajib: nomor anggota, nama, email
                    if not member_no or not full_name or not email:
                        raise ValueError(_("nomor anggota, nama, dan email wajib diisi"))
                    # Batas panjang tiap field
                    _validate_lengths(
                        member_no=member_no, full_name=full_name, email=email, phone=phone
                    )
                    # Password awal minimal 8 karakter
                    if len(password) < 8:
                        raise ValueError(_("password awal minimal 8 karakter"))
                    # Kategori harus salah satu nilai valid (general/student/teacher)
                    if category not in Patron.Category.values:
                        raise ValueError(_("kategori anggota tidak dikenal"))
                    # Parse tanggal masa berlaku (bisa datetime/date/teks ISO)
                    expires_at = _parse_date(cell(row, "masa_berlaku"))
                    # Daftarkan anggota lewat service (cek duplikasi, buat User+Patron, audit log)
                    register_patron(
                        member_no=member_no,
                        full_name=full_name,
                        email=email,
                        phone=phone,
                        category=category,
                        membership_expires_at=expires_at,
                        actor=actor,
                        initial_password=password,
                        history_retention_opt_in=_truthy(cell(row, "simpan_riwayat")),
                    )
            except PatronError:
                # Nomor anggota / email sudah terdaftar -> lewati baris
                result.skipped += 1
                result.errors.append(
                    _("Baris %(line)s: nomor anggota atau email sudah dipakai.")
                    % {"line": line_no}
                )
            except ValueError as exc:
                # Validasi input baris (kosong/panjang/format tanggal/kategori/password) -> lewati baris
                result.skipped += 1
                result.errors.append(
                    _("Baris %(line)s: %(error)s.") % {"line": line_no, "error": exc}
                )
            except (TypeError, IntegrityError, DataError, ValidationError):
                # Data tidak valid dari sisi database/tipe -> lewati baris
                result.skipped += 1
                result.errors.append(
                    _("Baris %(line)s: data tidak valid.") % {"line": line_no}
                )
            else:
                # Baris berhasil didaftarkan
                result.created += 1
    return result
