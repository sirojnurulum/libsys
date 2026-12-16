import socket
import threading
from datetime import date, timedelta
from io import StringIO

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.models import Loan, LoanPolicy
from circulation.services import checkout_item
from patrons.models import Patron, PatronRestriction
from sip2.protocol import (
    SIP2ProtocolError,
    append_checksum,
    build_message,
    handle_message,
    parse_message,
    verify_checksum,
)
from sip2.server import SIP2RequestHandler, SIP2Server


def make_env():
    # Siapkan data uji: staf, anggota M001, satu judul, satu eksemplar, dan kebijakan pinjam.
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    user = User.objects.create_user("M001", email="m1@example.id", password="x")
    patron = Patron.objects.create(
        user=user,
        member_no="M001",
        full_name="Siti",
        email="m1@example.id",
        category="general",
        membership_expires_at=date(2027, 12, 31),
    )
    bib = BibliographicRecord.objects.create(title="Buku Uji")
    item = Item.objects.create(bib=bib, barcode="BC-001")
    policy = LoanPolicy.objects.create(
        patron_category="general",
        item_type="book",
        loan_days=7,
        renewal_days=3,
        max_items=3,
        max_renewals=1,
        block_renew_on_hold=True,
    )
    return staff, patron, bib, item, policy


def login_raw(user="sip2", password="sip2pass", seq="1"):
    # Bangun pesan Login (93) dengan field fixed standar.
    return build_message(
        "93", {"sequence": seq, "login_user": user, "login_password": password}
    )


def request_raw(code, fields=None, fixed=None):
    # Bangun pesan request dengan fixed kosong secara default.
    return build_message(code, fixed or {}, fields or {})


def response_ok(raw):
    # Ambil flag ok dari respons (kode 94/12/10/30/18 punya fixed "ok").
    return parse_message(raw).fixed["ok"]


# --- Pengujian protokol murni (parse/build/checksum) ---


def test_build_and_parse_roundtrip():
    raw = build_message(
        "11",
        {"language": "ind", "transaction_date": "20261217120000"},
        {"AO": "Perpustakaan", "AA": "M001", "AB": "BC-001", "AY": "7"},
    )
    assert raw.endswith("\r")
    msg = parse_message(raw)
    assert msg.code == "11"
    assert msg.fixed["language"] == "ind"
    assert msg.fixed["transaction_date"] == "20261217120000"
    assert msg.fields == {"AO": "Perpustakaan", "AA": "M001", "AB": "BC-001", "AY": "7"}


def test_build_fixed_fields_padded_to_standard_lengths():
    raw = build_message(
        "93", {"sequence": "1", "login_user": "sip2", "login_password": "pass"}
    )
    body = raw.rstrip("\r")
    assert body == "93" + "1" + "sip2".ljust(10) + "pass".ljust(10)
    assert len(body) == 23

    resp = build_message(
        "12",
        {"ok": "1", "resensitize": "Y", "transaction_date": "20261217120000"},
        {"AB": "BC-001"},
    )
    resp_body = resp.rstrip("\r")
    assert resp_body.startswith("121Y")
    assert len(resp_body.split("AB")[0]) == 2 + 1 + 1 + 18


def test_parse_rejects_short_malformed_and_unknown():
    with pytest.raises(SIP2ProtocolError):
        parse_message("9")
    with pytest.raises(SIP2ProtocolError):
        parse_message("93")  # fixed fields kurang
    with pytest.raises(SIP2ProtocolError):
        parse_message("9301" + " " * 20 + "AA")  # field variabel tanpa terminator |
    with pytest.raises(SIP2ProtocolError):
        parse_message("99abc")  # kode pesan tidak dikenal
    with pytest.raises(SIP2ProtocolError):
        parse_message("9301" + " " * 19 + "A|")  # kode field variabel terlalu pendek


def test_checksum_append_verify_and_parse_validation():
    body = build_message(
        "63",
        {"language": "ind", "transaction_date": "20261217120000"},
        {"AA": "M001"},
        terminator=False,
    )
    signed = append_checksum(body)
    assert "AZ" in signed and signed.endswith("|")
    assert verify_checksum(signed)
    assert verify_checksum(signed + "\r")
    assert not verify_checksum(body)  # tanpa AZ -> tidak valid
    # Ubah satu digit checksum -> harus gagal
    tampered = signed[:-2] + ("0" if signed[-2] != "0" else "1") + "|"
    assert not verify_checksum(tampered)
    # parse_message menerima checksum valid dan menolak checksum yang dirusak
    msg = parse_message(build_message("93", {"sequence": "0", "login_user": "sip2", "login_password": "sip2pass"}, checksum=True))
    assert msg.code == "93"
    with pytest.raises(SIP2ProtocolError):
        parse_message(tampered + "\r")


# --- Login & autentikasi ---


@pytest.mark.django_db
def test_login_success_and_failure():
    resp, authed = handle_message(login_raw())
    assert authed is True
    msg = parse_message(resp)
    assert msg.code == "94"
    assert msg.fixed["ok"] == "1"
    assert msg.fixed["sequence"] == "1"

    resp, authed = handle_message(login_raw(password="salah", seq="2"))
    assert authed is False
    msg = parse_message(resp)
    assert msg.code == "94"
    assert msg.fixed["ok"] == "0"
    assert msg.fields.get("AF")


@pytest.mark.django_db
def test_login_credentials_from_env(monkeypatch):
    monkeypatch.setenv("SIP2_LOGIN_USER", "selfcheck")
    monkeypatch.setenv("SIP2_LOGIN_PASSWORD", "rahasia")
    resp, authed = handle_message(login_raw(user="selfcheck", password="rahasia"))
    assert authed is True
    assert response_ok(resp) == "1"
    resp, authed = handle_message(login_raw())  # kredensial default ditolak
    assert authed is False
    assert response_ok(resp) == "0"


@pytest.mark.django_db
def test_unauthenticated_request_rejected_until_login():
    staff, patron, bib, item, policy = make_env()
    raw = request_raw("11", {"AA": "M001", "AB": "BC-001", "AY": "3"})
    resp, authed = handle_message(raw, authenticated=False)
    msg = parse_message(resp)
    assert msg.code == "12"
    assert msg.fixed["ok"] == "0"
    assert msg.fields["AY"] == "3"
    assert "AF" in msg.fields
    assert authed is False
    assert Loan.objects.count() == 0
    item.refresh_from_db()
    assert item.status == "available"

    # Setelah login, request yang sama berhasil
    login_resp, authed = handle_message(login_raw())
    assert authed is True
    resp, authed = handle_message(raw, authenticated=authed)
    assert response_ok(resp) == "1"
    assert authed is True
    assert Loan.objects.filter(item=item, returned_at__isnull=True).count() == 1


# --- Checkout / Checkin / Renew / Status ---


@pytest.mark.django_db
def test_checkout_success_creates_loan_and_marks_item_on_loan():
    staff, patron, bib, item, policy = make_env()
    resp, _ = handle_message(
        request_raw("11", {"AA": "M001", "AB": "BC-001", "AY": "5"}),
        authenticated=True,
    )
    msg = parse_message(resp)
    assert msg.code == "12"
    assert msg.fixed["ok"] == "1"
    assert msg.fixed["resensitize"] == "Y"
    assert msg.fields["AA"] == "M001"
    assert msg.fields["AB"] == "BC-001"
    assert msg.fields["AJ"] == "Buku Uji"
    assert msg.fields["AY"] == "5"

    loan = Loan.objects.get(item=item, returned_at__isnull=True)
    assert loan.patron == patron
    item.refresh_from_db()
    assert item.status == "on_loan"


@pytest.mark.django_db
def test_checkout_failures_map_to_ok_zero_and_indonesian_message():
    staff, patron, bib, item, policy = make_env()

    # Anggota tidak ditemukan
    resp, _ = handle_message(
        request_raw("11", {"AA": "X999", "AB": "BC-001"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "12" and msg.fixed["ok"] == "0"
    assert "Anggota" in msg.fields["AF"]

    # Koleksi tidak ditemukan
    resp, _ = handle_message(
        request_raw("11", {"AA": "M001", "AB": "TIDAK-ADA"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "12" and msg.fixed["ok"] == "0"
    assert "Koleksi" in msg.fields["AF"]

    # Koleksi tidak tersedia (rusak)
    item.status = Item.Status.DAMAGED
    item.save(update_fields=["status"])
    resp, _ = handle_message(
        request_raw("11", {"AA": "M001", "AB": "BC-001"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "12" and msg.fixed["ok"] == "0"
    assert "tidak tersedia" in msg.fields["AF"].lower()

    # Anggota direstriksi
    item.status = Item.Status.AVAILABLE
    item.save(update_fields=["status"])
    PatronRestriction.objects.create(patron=patron, reason="uji")
    resp, _ = handle_message(
        request_raw("11", {"AA": "M001", "AB": "BC-001"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "12" and msg.fixed["ok"] == "0"
    assert "restriksi" in msg.fields["AF"].lower()

    # Field wajib kosong
    resp, _ = handle_message(request_raw("11", {"AA": "M001"}), authenticated=True)
    msg = parse_message(resp)
    assert msg.code == "12" and msg.fixed["ok"] == "0"
    assert "AF" in msg.fields

    assert Loan.objects.count() == 0


@pytest.mark.django_db
def test_checkin_success_and_failure():
    staff, patron, bib, item, policy = make_env()
    # Checkin tanpa pinjaman aktif -> gagal
    resp, _ = handle_message(
        request_raw("09", {"AB": "BC-001"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "10" and msg.fixed["ok"] == "0"
    assert "AF" in msg.fields

    # Buat pinjaman lewat layanan sirkulasi, lalu checkin via SIP2
    checkout_item(
        item_id=item.id,
        member_no="M001",
        actor=staff,
        idempotency_key="k-sip2-1",
    )
    resp, _ = handle_message(
        request_raw("09", {"AB": "BC-001", "AA": "M001", "AY": "8"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "10"
    assert msg.fixed["ok"] == "1"
    assert msg.fields["AB"] == "BC-001"
    assert msg.fields["AY"] == "8"
    item.refresh_from_db()
    assert item.status == "available"
    assert Loan.objects.filter(item=item, returned_at__isnull=True).count() == 0

    # Koleksi tidak ditemukan
    resp, _ = handle_message(request_raw("09", {"AB": "NOPE"}), authenticated=True)
    msg = parse_message(resp)
    assert msg.code == "10" and msg.fixed["ok"] == "0"
    assert "Koleksi" in msg.fields["AF"]


@pytest.mark.django_db
def test_renew_success_and_failure():
    staff, patron, bib, item, policy = make_env()
    # Belum ada pinjaman -> gagal
    resp, _ = handle_message(
        request_raw("29", {"AA": "M001", "AB": "BC-001"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "30" and msg.fixed["ok"] == "0"
    assert msg.fixed["renewal_ok"] == "0"
    assert "AF" in msg.fields

    # Buat pinjaman yang jatuh tempo besok (agar perpanjangan 3 hari memperpanjang due date)
    loan = Loan.objects.create(
        item=item,
        patron=patron,
        checked_out_at=timezone.now(),
        due_at=timezone.localdate() + timedelta(days=1),
    )
    item.status = Item.Status.ON_LOAN
    item.save(update_fields=["status"])
    old_due = loan.due_at
    resp, _ = handle_message(
        request_raw("29", {"AA": "M001", "AB": "BC-001", "AY": "9"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "30"
    assert msg.fixed["ok"] == "1"
    assert msg.fixed["renewal_ok"] == "1"
    assert msg.fields["AA"] == "M001"
    assert msg.fields["AB"] == "BC-001"
    assert msg.fields["AY"] == "9"
    loan.refresh_from_db()
    assert loan.renewal_count == 1
    assert loan.due_at > old_due

    # Perpanjangan kedua melewati batas max_renewals=1 -> gagal
    resp, _ = handle_message(
        request_raw("29", {"AA": "M001", "AB": "BC-001"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "30" and msg.fixed["ok"] == "0"
    assert msg.fixed["renewal_ok"] == "0"
    assert "perpanjangan" in msg.fields["AF"].lower()


@pytest.mark.django_db
def test_patron_status_success_and_not_found():
    staff, patron, bib, item, policy = make_env()
    resp, _ = handle_message(
        request_raw("63", {"AA": "M001", "AY": "4"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "64"
    assert len(msg.fixed["patron_status"]) == 14
    assert msg.fixed["patron_status"][-1] == "Y"
    # Transaction date 18 karakter (14 digit + 4 spasi) sebelum field variabel.
    fixed_section = msg.raw[2 : 2 + 14 + 3 + 18]
    assert len(fixed_section) == 14 + 3 + 18
    assert fixed_section.endswith("    ")
    assert msg.fields["AA"] == "M001"
    assert msg.fields["AE"] == "Siti"
    assert msg.fields.get("AF")

    resp, _ = handle_message(
        request_raw("63", {"AA": "X999"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "64"
    assert msg.fixed["patron_status"] == "N" * 14
    assert "Anggota" in msg.fields["AF"]


@pytest.mark.django_db
def test_item_status_success_and_not_found():
    staff, patron, bib, item, policy = make_env()
    resp, _ = handle_message(
        request_raw("17", {"AB": "BC-001", "AY": "6"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "18"
    assert msg.fixed["ok"] == "1"
    assert msg.fields["AB"] == "BC-001"
    assert msg.fields["AJ"] == "Buku Uji"
    assert "tersedia" in msg.fields["AF"].lower()
    assert msg.fields["AY"] == "6"

    resp, _ = handle_message(
        request_raw("17", {"AB": "NOPE"}), authenticated=True
    )
    msg = parse_message(resp)
    assert msg.code == "18" and msg.fixed["ok"] == "0"
    assert "Koleksi" in msg.fields["AF"]


@pytest.mark.django_db
def test_malformed_oversized_and_unsupported_message_no_crash():
    # Kode tidak dikenal
    resp, authed = handle_message("99abc", authenticated=True)
    assert authed is True
    msg = parse_message(resp)
    assert msg.fixed["ok"] == "0"
    assert "AF" in msg.fields

    # Pesan terlalu pendek / rusak
    resp, _ = handle_message("11", authenticated=True)
    msg = parse_message(resp)
    assert msg.fixed["ok"] == "0"

    # Pesan sangat panjang tetap dibalas error tanpa crash
    long_resp, _ = handle_message("11" + "A" * 5000, authenticated=True)
    msg = parse_message(long_resp)
    assert msg.fixed["ok"] == "0"

    # Field variabel tidak valid
    resp, _ = handle_message("11" + " " * 3 + "rusak-tanpa-terminator", authenticated=True)
    msg = parse_message(resp)
    assert msg.fixed["ok"] == "0"


# --- Server TCP nyata ---


@pytest.mark.django_db(transaction=True)
def test_tcp_server_login_then_checkout_over_socket():
    staff, patron, bib, item, policy = make_env()
    server = SIP2Server(("127.0.0.1", 0), SIP2RequestHandler)
    server.timeout = 5
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    client = None
    try:
        client = socket.create_connection(("127.0.0.1", port), timeout=5)
        client.settimeout(5)

        # Login pada koneksi yang sama
        client.sendall(login_raw(seq="1").encode("utf-8"))
        data = client.recv(4096).decode("utf-8")
        assert data.endswith("\r")
        login_resp = parse_message(data)
        assert login_resp.code == "94" and login_resp.fixed["ok"] == "1"

        # Checkout setelah login (state autentikasi bertahan per koneksi)
        client.sendall(
            request_raw("11", {"AA": "M001", "AB": "BC-001", "AY": "2"}).encode("utf-8")
        )
        data = client.recv(4096).decode("utf-8")
        checkout_resp = parse_message(data)
        assert checkout_resp.code == "12" and checkout_resp.fixed["ok"] == "1"
        assert checkout_resp.fields["AB"] == "BC-001"

        # Dua pesan sekaligus dalam satu paket tetap diproses berurutan
        client.sendall(
            (request_raw("17", {"AB": "BC-001"}) + request_raw("63", {"AA": "M001"})).encode(
                "utf-8"
            )
        )
        chunks = ""
        while chunks.count("\r") < 2:
            chunks += client.recv(4096).decode("utf-8")
        assert chunks.count("\r") == 2
    finally:
        if client is not None:
            client.close()
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert Loan.objects.filter(item=item, returned_at__isnull=True).count() == 1
    item.refresh_from_db()
    assert item.status == "on_loan"


# --- Management command ---


@pytest.mark.django_db
def test_command_check_mode_parses_args_without_serving():
    out = StringIO()
    call_command("sip2_server", "--check", "--host", "127.0.0.1", "--port", "7001", stdout=out)
    text = out.getvalue()
    assert "127.0.0.1" in text and "7001" in text
