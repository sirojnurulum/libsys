from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO

from django.core.exceptions import ValidationError
from django.db import DataError, IntegrityError, transaction
from openpyxl import Workbook, load_workbook

from core.excel import safe_excel_cell

from .models import Patron
from .services import PatronError, register_patron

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
    created: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)


def _text(value) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _truthy(value) -> bool:
    return _text(value).lower() in {"ya", "yes", "1", "true", "y"}


def _parse_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(_text(value))


def export_patrons_workbook() -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Anggota"
    ws.append([safe_excel_cell(value) for value in PATRON_HEADERS])
    for patron in Patron.objects.order_by("member_no"):
        values = [
            patron.member_no,
            patron.full_name,
            patron.email,
            patron.phone,
            patron.category,
            patron.membership_expires_at.isoformat(),
            "",
            "ya" if patron.history_retention_opt_in else "tidak",
        ]
        ws.append([safe_excel_cell(value) for value in values])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def _validate_lengths(*, member_no: str, full_name: str, email: str, phone: str) -> None:
    if len(member_no) > 32:
        raise ValueError("nomor anggota maksimal 32 karakter")
    if len(full_name) > 255:
        raise ValueError("nama maksimal 255 karakter")
    if len(email) > 254:
        raise ValueError("email maksimal 254 karakter")
    if len(phone) > 32:
        raise ValueError("telepon maksimal 32 karakter")


def import_patrons_workbook(file, *, actor) -> PatronImportResult:
    result = PatronImportResult()
    wb = load_workbook(file, data_only=True)
    ws = wb["Anggota"] if "Anggota" in wb.sheetnames else wb.active
    rows = list(ws.values)
    if not rows:
        raise ValueError("Berkas Excel kosong.")
    headers = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    if "nomor_anggota" not in headers:
        raise ValueError("Kolom 'nomor_anggota' tidak ditemukan pada baris pertama.")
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
                    member_no = _text(cell(row, "nomor_anggota"))
                    full_name = _text(cell(row, "nama"))
                    email = _text(cell(row, "email"))
                    phone = _text(cell(row, "telepon"))
                    password = _text(cell(row, "password_awal"))
                    category = _text(cell(row, "kategori")) or Patron.Category.GENERAL
                    if not member_no or not full_name or not email:
                        raise ValueError("nomor anggota, nama, dan email wajib diisi")
                    _validate_lengths(
                        member_no=member_no, full_name=full_name, email=email, phone=phone
                    )
                    if len(password) < 8:
                        raise ValueError("password awal minimal 8 karakter")
                    if category not in Patron.Category.values:
                        raise ValueError("kategori anggota tidak dikenal")
                    expires_at = _parse_date(cell(row, "masa_berlaku"))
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
                result.skipped += 1
                result.errors.append(f"Baris {line_no}: nomor anggota atau email sudah dipakai.")
            except ValueError as exc:
                result.skipped += 1
                result.errors.append(f"Baris {line_no}: {exc}.")
            except (TypeError, IntegrityError, DataError, ValidationError):
                result.skipped += 1
                result.errors.append(f"Baris {line_no}: data tidak valid.")
            else:
                result.created += 1
    return result
