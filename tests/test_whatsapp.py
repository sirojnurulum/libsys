import json
from urllib.error import HTTPError, URLError

import pytest
from django.test import override_settings

from notifications.whatsapp import (
    WhatsAppError,
    WhatsAppNotConfigured,
    normalize_phone,
    send_whatsapp_message,
)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("0812-3456 7890", "6281234567890"),
        ("+62 812 3456 7890", "6281234567890"),
        ("62812 3456", "628123456"),
        ("0812.3456.7890", "6281234567890"),
        ("", ""),
        ("   ", ""),
    ],
)
def test_normalize_phone_indonesian_variants(raw, expected):
    assert normalize_phone(raw) == expected


@override_settings(WHATSAPP_API_URL="https://wa.example.test/send", WHATSAPP_API_TOKEN="rahasia")
def test_send_whatsapp_message_posts_json_payload_with_bearer_token():
    captured = {}

    def fake_opener(req, timeout=None):
        captured["req"] = req
        captured["timeout"] = timeout
        return "ok"

    result = send_whatsapp_message(
        phone="0812-3456 7890", body="Halo anggota", opener=fake_opener
    )
    assert result == "ok"
    req = captured["req"]
    assert captured["timeout"] == 5
    assert req.get_method() == "POST"
    assert req.full_url == "https://wa.example.test/send"
    headers = {k.lower(): v for k, v in req.header_items()}
    assert headers["content-type"] == "application/json"
    assert headers["authorization"] == "Bearer rahasia"
    assert json.loads(req.data.decode()) == {"to": "6281234567890", "message": "Halo anggota"}


@override_settings(WHATSAPP_API_URL="https://wa.example.test/send", WHATSAPP_API_TOKEN="")
def test_send_whatsapp_message_without_token_omits_authorization(monkeypatch):
    monkeypatch.delenv("WHATSAPP_API_TOKEN", raising=False)
    captured = {}

    def fake_opener(req, timeout=None):
        captured["req"] = req
        return "ok"

    send_whatsapp_message(phone="0812", body="Halo", opener=fake_opener)
    headers = {k.lower(): v for k, v in captured["req"].header_items()}
    assert "authorization" not in headers


@override_settings(WHATSAPP_API_URL="", WHATSAPP_API_TOKEN="")
def test_send_whatsapp_message_not_configured_raises(monkeypatch):
    monkeypatch.delenv("WHATSAPP_API_URL", raising=False)
    called = []

    def fake_opener(req, timeout=None):
        called.append(req)
        return "ok"

    with pytest.raises(WhatsAppNotConfigured) as exc:
        send_whatsapp_message(phone="0812", body="Halo", opener=fake_opener)
    assert exc.value.args[0] == "not_configured"
    assert isinstance(exc.value, WhatsAppError)
    assert called == []


@override_settings(WHATSAPP_API_URL="https://wa.example.test/send", WHATSAPP_API_TOKEN="")
@pytest.mark.parametrize(
    "error",
    [
        HTTPError("https://wa.example.test/send", 500, "server error", {}, None),
        URLError("koneksi putus"),
        TimeoutError("timeout"),
        ValueError("url salah"),
    ],
)
def test_send_whatsapp_message_transport_errors_become_send_failed(error, monkeypatch):
    monkeypatch.delenv("WHATSAPP_API_TOKEN", raising=False)

    def fake_opener(req, timeout=None):
        raise error

    with pytest.raises(WhatsAppError) as exc:
        send_whatsapp_message(phone="0812", body="Halo", opener=fake_opener)
    assert exc.value.args[0] == "send_failed"
