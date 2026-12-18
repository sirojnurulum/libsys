"""Protokol SIP2 (Standard Interchange Protocol v2) — bagian parsing/pembangunan pesan.

Modul ini hanya memakai pustaka standar Python untuk parsing, pembangunan pesan, dan
checksum. Akses ke database (Django ORM + layanan sirkulasi) dilakukan secara lazy di
dalam ``handle_message`` agar modul protokol tetap bisa diuji tanpa database.

Format pesan SIP2:
- Kode pesan 2 karakter (mis. ``93`` login, ``11`` checkout, ``12`` respons checkout).
- Field fixed sesuai kode pesan (dipad spasi hingga panjang standar).
- Field variabel berformat ``XX<nilai>|`` (XX = kode field 2 huruf).
- Checksum opsional ``AZ<4 digit hex>|`` = jumlah nilai ASCII seluruh byte sebelum ``AZ``
  modulo 65535.
- Pemisah pesan pada socket TCP = karakter CR (``\\r``).
"""
from __future__ import annotations

import hmac
import os
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime

from django.utils.translation import gettext as _

MESSAGE_DELIMITER = "\r"  # Pemisah pesan SIP2 pada koneksi TCP.
FIELD_TERMINATOR = "|"  # Penutup setiap field variabel.
CHECKSUM_MODULUS = 65535  # Modulus checksum SIP2.
MAX_MESSAGE_SIZE = 4096  # Batas aman panjang satu pesan (byte/karakter).

# Spesifikasi field fixed per kode pesan: pasangan (nama field, panjang karakter).
REQUEST_FIXED: dict[str, tuple[tuple[str, int], ...]] = {
    "93": (("sequence", 1), ("login_user", 10), ("login_password", 10)),
    "11": (("language", 3), ("transaction_date", 18)),
    "09": (),
    "29": (),
    "63": (("language", 3), ("transaction_date", 18)),
    "17": (("transaction_date", 18),),
}

RESPONSE_FIXED: dict[str, tuple[tuple[str, int], ...]] = {
    "94": (("ok", 1), ("sequence", 1)),
    "12": (("ok", 1), ("resensitize", 1), ("transaction_date", 18)),
    "10": (("ok", 1), ("resensitize", 1), ("transaction_date", 18)),
    "30": (("ok", 1), ("renewal_ok", 1), ("transaction_date", 18)),
    "64": (("patron_status", 14), ("language", 3), ("transaction_date", 18)),
    "18": (("ok", 1), ("transaction_date", 18)),
}

FIXED_FIELDS: dict[str, tuple[tuple[str, int], ...]] = {**REQUEST_FIXED, **RESPONSE_FIXED}

# Pemetaan kode request -> kode respons yang sesuai.
RESPONSE_FOR: dict[str, str] = {
    "11": "12",  # checkout -> checkout response
    "09": "10",  # checkin -> checkin response
    "29": "30",  # renew -> renew response
    "63": "64",  # patron status -> patron status response
    "17": "18",  # item status -> item status response
    "93": "94",  # login -> login response
}

# Pesan kesalahan berbahasa Indonesia untuk kode error domain sirkulasi.
ERROR_MESSAGES: dict[str, str] = {
    "item_not_found": "Koleksi tidak ditemukan.",
    "patron_not_found": "Anggota tidak ditemukan.",
    "patron_inactive": "Keanggotaan anggota tidak aktif.",
    "patron_expired": "Masa berlaku keanggotaan sudah habis.",
    "patron_restricted": "Anggota sedang direstriksi.",
    "policy_missing": "Kebijakan pinjam belum diatur untuk kategori anggota dan jenis koleksi ini.",
    "fines_blocked": "Peminjaman diblokir karena tunggakan denda.",
    "overdue_blocked": "Peminjaman diblokir karena terlalu banyak pinjaman terlambat.",
    "max_items": "Batas maksimal jumlah pinjaman aktif telah tercapai.",
    "item_on_hold": "Koleksi sedang ditahan untuk anggota lain.",
    "item_unavailable": "Koleksi sedang tidak tersedia untuk dipinjam.",
    "loan_not_found": "Pinjaman tidak ditemukan.",
    "loan_returned": "Pinjaman sudah dikembalikan.",
    "patron_missing": "Data anggota pada pinjaman tidak ditemukan.",
    "loan_overdue": "Pinjaman sudah lewat jatuh tempo sehingga tidak dapat diperpanjang.",
    "renewal_limit": "Batas maksimal perpanjangan telah tercapai.",
    "renew_blocked_hold": "Perpanjangan diblokir karena koleksi direservasi anggota lain.",
    "no_open_loan": "Tidak ada pinjaman aktif untuk koleksi ini.",
    "invalid_condition": "Kondisi koleksi tidak valid.",
    "idempotency_key_required": "Kunci idempotensi wajib diisi.",
    "idempotency_conflict": "Terjadi konflik kunci idempotensi.",
}
DEFAULT_ERROR_MESSAGE = "Terjadi kesalahan sirkulasi."

UNAUTHENTICATED_MESSAGE = "Autentikasi diperlukan. Silakan login terlebih dahulu."
MALFORMED_MESSAGE = "Pesan tidak valid."
UNSUPPORTED_MESSAGE = "Jenis pesan tidak didukung."

_CHECKSUM_RE = re.compile(r"AZ([0-9A-Fa-f]{4})\|$")


class SIP2ProtocolError(Exception):
    """Kesalahan format pesan SIP2."""


@dataclass
class SIP2Message:
    # Representasi pesan SIP2 yang sudah di-parse.
    code: str
    fixed: dict[str, str] = field(default_factory=dict)
    fields: dict[str, str] = field(default_factory=dict)
    raw: str = ""

    def field(self, key: str, default: str = "") -> str:
        # Ambil nilai field variabel (mis. "AA" nomor anggota, "AB" barcode koleksi).
        return self.fields.get(key, default)


def _clean_value(value) -> str:
    # Normalisasi nilai field: buang karakter yang merusak framing pesan (| dan CR/LF).
    if value is True:
        return "1"
    if value is False:
        return "0"
    return str(value).replace("|", " ").replace("\r", " ").replace("\n", " ")


def transaction_date(moment: datetime | None = None) -> str:
    # Tanggal transaksi SIP2: 14 digit YYYYMMDDHHMMSS + 4 spasi = 18 karakter.
    current = moment or datetime.now()
    return current.strftime("%Y%m%d%H%M%S").ljust(18)


def build_message(
    code: str,
    fixed: dict[str, str] | None = None,
    fields: dict[str, str] | None = None,
    *,
    checksum: bool = False,
    terminator: bool = True,
) -> str:
    # Bangun pesan SIP2: kode + field fixed (dipad/ dipotong sesuai panjang standar) + field variabel.
    if code not in FIXED_FIELDS:
        raise SIP2ProtocolError(f"Kode pesan tidak dikenal: {code}")
    fixed = fixed or {}
    parts = [code]
    for name, length in FIXED_FIELDS[code]:
        text = _clean_value(fixed.get(name, ""))[:length]
        parts.append(text.ljust(length))
    for key, value in (fields or {}).items():
        if not isinstance(key, str) or len(key) != 2:
            raise SIP2ProtocolError(
                f"Kode field variabel harus 2 karakter: {key}"
            )
        parts.append(f"{key}{_clean_value(value)}{FIELD_TERMINATOR}")
    body = "".join(parts)
    if checksum:
        body = append_checksum(body)
    if terminator:
        body += MESSAGE_DELIMITER
    return body


def parse_message(raw: str) -> SIP2Message:
    # Parse pesan SIP2 mentah menjadi SIP2Message; melempar SIP2ProtocolError bila rusak.
    if not isinstance(raw, str):
        raise SIP2ProtocolError("Pesan harus berupa teks.")
    body = raw[:-1] if raw.endswith(MESSAGE_DELIMITER) else raw
    if len(body) < 2:
        raise SIP2ProtocolError("Pesan terlalu pendek.")
    code = body[:2]
    spec = FIXED_FIELDS.get(code)
    if spec is None:
        raise SIP2ProtocolError(f"Kode pesan tidak dikenal: {code}")
    fixed_length = sum(length for _, length in spec)
    fixed_end = 2 + fixed_length
    if len(body) < fixed_end:
        raise SIP2ProtocolError("Field fixed pesan tidak lengkap.")
    fixed: dict[str, str] = {}
    pos = 2
    for name, length in spec:
        fixed[name] = body[pos : pos + length].strip()
        pos += length
    fields: dict[str, str] = {}
    rest = body[fixed_end:]
    while rest:
        separator = rest.find(FIELD_TERMINATOR)
        if separator < 2:
            raise SIP2ProtocolError("Field variabel tidak valid.")
        key = rest[:2]
        fields[key] = rest[2:separator]
        rest = rest[separator + 1 :]
    # Validasi checksum bila field AZ ada (harus menjadi field terakhir berformat AZxxxx|).
    if "AZ" in fields and (not _CHECKSUM_RE.search(body) or not verify_checksum(body)):
        raise SIP2ProtocolError("Checksum tidak valid.")
    return SIP2Message(code=code, fixed=fixed, fields=fields, raw=body)


def append_checksum(message: str) -> str:
    # Tambahkan checksum SIP2 (AZ + 4 digit hex mod 65535) sebelum terminator opsional.
    terminator = ""
    body = message
    if body.endswith(MESSAGE_DELIMITER):
        terminator = MESSAGE_DELIMITER
        body = body[: -len(MESSAGE_DELIMITER)]
    value = sum(ord(char) for char in body) % CHECKSUM_MODULUS
    return f"{body}AZ{value:04X}|{terminator}"


def verify_checksum(message: str) -> bool:
    # Verifikasi checksum AZ di akhir pesan; False bila tidak ada atau nilainya tidak cocok.
    body = message[:-1] if message.endswith(MESSAGE_DELIMITER) else message
    match = _CHECKSUM_RE.search(body)
    if match is None:
        return False
    payload = body[: match.start()]
    expected = sum(ord(char) for char in payload) % CHECKSUM_MODULUS
    try:
        return int(match.group(1), 16) == expected
    except ValueError:
        return False


def error_message(code: str) -> str:
    # Terjemahkan kode CirculationError ke pesan Indonesia untuk field AF.
    return _(ERROR_MESSAGES.get(code, DEFAULT_ERROR_MESSAGE))


def build_error_response(message: str = MALFORMED_MESSAGE, *, sequence: str = "0") -> str:
    # Respons galat generik (login response 94 dengan ok=0) untuk pesan rusak/tidak didukung.
    return build_message(
        "94",
        {"ok": "0", "sequence": sequence or "0"},
        {"AF": message},
    )


def get_credentials() -> tuple[str, str]:
    # Kredensial login SIP2: baca dari settings (bila ada), lalu env, lalu default pengembangan.
    from django.conf import settings

    user = getattr(settings, "SIP2_LOGIN_USER", None) or os.environ.get(
        "SIP2_LOGIN_USER", "sip2"
    )
    password = getattr(settings, "SIP2_LOGIN_PASSWORD", None) or os.environ.get(
        "SIP2_LOGIN_PASSWORD", "sip2pass"
    )
    return user, password


def _with_sequence(msg: SIP2Message, fields: dict[str, str]) -> dict[str, str]:
    # Salin field respons dan sertakan kembali AY (sequence) bila request membawanya.
    result = dict(fields)
    sequence = msg.fields.get("AY")
    if sequence:
        result["AY"] = sequence
    return result


def _circulation_response(
    code: str, msg: SIP2Message, ok: bool, fields: dict[str, str]
) -> str:
    # Bangun respons transaksi sirkulasi (12/10/30/18) dengan fixed field standar.
    fixed: dict[str, str] = {"ok": "1" if ok else "0"}
    if code in ("12", "10"):
        fixed["resensitize"] = "Y" if ok else "N"
    if code == "30":
        fixed["renewal_ok"] = "1" if ok else "0"
    fixed["transaction_date"] = transaction_date()
    return build_message(code, fixed, _with_sequence(msg, fields))


def _format_rupiah(cents: int) -> str:
    # Format nominal sen menjadi teks rupiah sederhana, mis. 150000 -> Rp1.500.
    rupiah, sen = divmod(int(cents), 100)
    text = f"{rupiah:,}".replace(",", ".")
    return f"Rp{text}" if sen == 0 else f"Rp{text},{sen:02d}"


def _login_response(ok: bool, sequence: str, message: str) -> str:
    # Respons login 94: ok flag + sequence + pesan AF.
    return build_message(
        "94",
        {"ok": "1" if ok else "0", "sequence": sequence or "1"},
        {"AF": message},
    )


def _handle_login(msg: SIP2Message) -> tuple[str, bool]:
    # Validasi kredensial self-check (field fixed login_user / login_password).
    sequence = msg.fixed.get("sequence", "1")
    expected_user, expected_password = get_credentials()
    user_ok = hmac.compare_digest(msg.fixed.get("login_user", ""), expected_user)
    password_ok = hmac.compare_digest(msg.fixed.get("login_password", ""), expected_password)
    if user_ok and password_ok:
        return _login_response(True, sequence, _("Login berhasil.")), True
    return _login_response(False, sequence, _("Login gagal: kredensial tidak valid.")), False


def _handle_checkout(msg: SIP2Message, actor) -> str:
    # Checkout (11 -> 12): cari item & anggota, lalu panggil layanan checkout_item.
    from catalog.models import Item
    from circulation.services import CirculationError, checkout_item
    from patrons.models import Patron

    member_no = msg.field("AA").strip()
    barcode = msg.field("AB").strip()
    if not member_no or not barcode:
        return _circulation_response(
            "12", msg, False, {"AF": _("Nomor anggota dan barcode koleksi wajib diisi.")}
        )
    item = Item.objects.select_related("bib").filter(barcode=barcode).first()
    if item is None:
        return _circulation_response(
            "12",
            msg,
            False,
            {"AA": member_no, "AB": barcode, "AF": _("Koleksi tidak ditemukan: %(barcode)s.") % {"barcode": barcode}},
        )
    if not Patron.objects.filter(member_no=member_no).exists():
        return _circulation_response(
            "12",
            msg,
            False,
            {"AA": member_no, "AB": barcode, "AF": _("Anggota tidak ditemukan: %(member_no)s.") % {"member_no": member_no}},
        )
    try:
        loan = checkout_item(
            item_id=item.pk,
            member_no=member_no,
            actor=actor,
            idempotency_key=str(uuid.uuid4()),
        )
    except CirculationError as exc:
        return _circulation_response(
            "12",
            msg,
            False,
            {"AA": member_no, "AB": barcode, "AF": error_message(exc.code)},
        )
    fields = {
        "AA": member_no,
        "AB": barcode,
        "AJ": item.bib.title,
        "AH": loan.due_at.strftime("%Y%m%d"),
        "AF": _("Peminjaman berhasil. Jatuh tempo: %(due)s.") % {"due": loan.due_at.isoformat()},
    }
    return _circulation_response("12", msg, True, fields)


def _handle_checkin(msg: SIP2Message, actor) -> str:
    # Checkin (09 -> 10): cari item berdasarkan barcode lalu panggil layanan checkin_item.
    from catalog.models import Item
    from circulation.services import CirculationError, checkin_item

    barcode = msg.field("AB").strip()
    member_no = msg.field("AA").strip()
    if not barcode:
        return _circulation_response("10", msg, False, {"AF": _("Barcode koleksi wajib diisi.")})
    item = Item.objects.select_related("bib").filter(barcode=barcode).first()
    if item is None:
        return _circulation_response(
            "10",
            msg,
            False,
            {"AB": barcode, "AF": _("Koleksi tidak ditemukan: %(barcode)s.") % {"barcode": barcode}},
        )
    try:
        result = checkin_item(
            item_id=item.pk, actor=actor, idempotency_key=str(uuid.uuid4())
        )
    except CirculationError as exc:
        return _circulation_response(
            "10", msg, False, {"AB": barcode, "AF": error_message(exc.code)}
        )
    fields = {"AB": barcode, "AJ": item.bib.title}
    if member_no:
        fields["AA"] = member_no
    message = _("Pengembalian berhasil.")
    if result.fine is not None:
        message += _(" Denda: %(amount)s.") % {
            "amount": _format_rupiah(result.fine.amount_cents)
        }
    fields["AF"] = message
    return _circulation_response("10", msg, True, fields)


def _handle_renew(msg: SIP2Message, actor) -> str:
    # Renew (29 -> 30): cari pinjaman terbuka item+anggota lalu panggil layanan renew_loan.
    from catalog.models import Item
    from circulation.models import Loan
    from circulation.services import CirculationError, renew_loan
    from patrons.models import Patron

    member_no = msg.field("AA").strip()
    barcode = msg.field("AB").strip()
    if not member_no or not barcode:
        return _circulation_response(
            "30", msg, False, {"AF": _("Nomor anggota dan barcode koleksi wajib diisi.")}
        )
    item = Item.objects.select_related("bib").filter(barcode=barcode).first()
    if item is None:
        return _circulation_response(
            "30",
            msg,
            False,
            {"AA": member_no, "AB": barcode, "AF": _("Koleksi tidak ditemukan: %(barcode)s.") % {"barcode": barcode}},
        )
    if not Patron.objects.filter(member_no=member_no).exists():
        return _circulation_response(
            "30",
            msg,
            False,
            {"AA": member_no, "AB": barcode, "AF": _("Anggota tidak ditemukan: %(member_no)s.") % {"member_no": member_no}},
        )
    loan = (
        Loan.objects.filter(
            item=item, patron__member_no=member_no, returned_at__isnull=True
        )
        .order_by("-id")
        .first()
    )
    if loan is None:
        return _circulation_response(
            "30",
            msg,
            False,
            {
                "AA": member_no,
                "AB": barcode,
                "AF": _("Tidak ada pinjaman aktif untuk anggota dan koleksi ini."),
            },
        )
    try:
        loan = renew_loan(loan_id=loan.pk, actor=actor)
    except CirculationError as exc:
        return _circulation_response(
            "30",
            msg,
            False,
            {"AA": member_no, "AB": barcode, "AF": error_message(exc.code)},
        )
    fields = {
        "AA": member_no,
        "AB": barcode,
        "AJ": item.bib.title,
        "AH": loan.due_at.strftime("%Y%m%d"),
        "AF": _("Perpanjangan berhasil. Jatuh tempo: %(due)s.") % {"due": loan.due_at.isoformat()},
    }
    return _circulation_response("30", msg, True, fields)


def _handle_patron_status(msg: SIP2Message) -> str:
    # Patron status (63 -> 64): status keanggotaan + nama (AE) + ringkasan (AF).
    from django.utils import timezone

    from patrons.models import Patron

    member_no = msg.field("AA").strip()
    txn = transaction_date()
    if not member_no:
        return build_message(
            "64",
            {"patron_status": "N" * 14, "language": "ind", "transaction_date": txn},
            _with_sequence(msg, {"AF": _("Nomor anggota wajib diisi.")}),
        )
    patron = Patron.objects.filter(member_no=member_no).first()
    if patron is None:
        return build_message(
            "64",
            {"patron_status": "N" * 14, "language": "ind", "transaction_date": txn},
            _with_sequence(
                msg, {"AA": member_no, "AF": _("Anggota tidak ditemukan: %(member_no)s.") % {"member_no": member_no}}
            ),
        )
    today = timezone.localdate()
    expired = patron.membership_expires_at < today
    restricted = patron.has_active_restriction(today)
    valid = patron.is_active and not expired and not restricted
    # 14 flag status: 13 flag larangan (Y = ditolak) + flag terakhir valid patron (Y = valid).
    flags = ("N" if valid else "Y") + "N" * 12 + ("Y" if valid else "N")
    if valid:
        summary = _("Anggota aktif. Nama: %(name)s. Tidak ada restriksi.") % {
            "name": patron.full_name
        }
    else:
        reasons = []
        if not patron.is_active:
            reasons.append(_("tidak aktif"))
        if expired:
            reasons.append(_("masa berlaku habis"))
        if restricted:
            reasons.append(_("direstriksi"))
        summary = _("Anggota bermasalah: %(reasons)s. Nama: %(name)s.") % {
            "reasons": ", ".join(str(r) for r in reasons),
            "name": patron.full_name,
        }
    fields = {"AA": member_no, "AE": patron.full_name, "AF": summary}
    return build_message(
        "64",
        {"patron_status": flags, "language": "ind", "transaction_date": txn},
        _with_sequence(msg, fields),
    )


def _handle_item_status(msg: SIP2Message) -> str:
    # Item status (17 -> 18): status eksemplar berdasarkan barcode.
    from catalog.models import Item

    barcode = msg.field("AB").strip()
    if not barcode:
        return _circulation_response("18", msg, False, {"AF": _("Barcode koleksi wajib diisi.")})
    item = Item.objects.select_related("bib").filter(barcode=barcode).first()
    if item is None:
        return _circulation_response(
            "18", msg, False, {"AB": barcode, "AF": _("Koleksi tidak ditemukan: %(barcode)s.") % {"barcode": barcode}}
        )
    fields = {
        "AB": barcode,
        "AJ": item.bib.title,
        "AF": _("Status koleksi: %(status)s (%(label)s).")
        % {"status": item.status, "label": item.get_status_display()},
    }
    return _circulation_response("18", msg, True, fields)


def handle_message(
    raw: str, *, authenticated: bool = False, actor=None
) -> tuple[str, bool]:
    """Tangani satu pesan SIP2 mentah; kembalikan (respons, status_autentikasi_berikutnya).

    - Pesan rusak/tidak dikenal -> respons galat 94 ok=0 (tanpa crash).
    - Pesan 93 -> validasi kredensial dan perbarui status autentikasi koneksi.
    - Pesan lain sebelum login -> ditolak dengan respons sesuai kode + AF.
    - Pesan terautentikasi -> delegasi ke Django ORM & layanan sirkulasi.
    """
    try:
        msg = parse_message(raw)
    except SIP2ProtocolError:
        return build_error_response(MALFORMED_MESSAGE), authenticated

    if msg.code == "93":
        return _handle_login(msg)

    if not authenticated:
        if msg.code == "63":
            response = build_message(
                "64",
                {
                    "patron_status": "N" * 14,
                    "language": "ind",
                    "transaction_date": transaction_date(),
                },
                _with_sequence(msg, {"AF": _(UNAUTHENTICATED_MESSAGE)}),
            )
        else:
            response = _circulation_response(
                RESPONSE_FOR[msg.code], msg, False, {"AF": _(UNAUTHENTICATED_MESSAGE)}
            )
        return response, False

    if msg.code == "11":
        return _handle_checkout(msg, actor), True
    if msg.code == "09":
        return _handle_checkin(msg, actor), True
    if msg.code == "29":
        return _handle_renew(msg, actor), True
    if msg.code == "63":
        return _handle_patron_status(msg), True
    if msg.code == "17":
        return _handle_item_status(msg), True
    # Kode respons yang dikirim sebagai request (mis. 94) -> tolak dengan pesan tidak didukung.
    return build_error_response(UNSUPPORTED_MESSAGE, sequence=msg.fixed.get("sequence", "0")), True
