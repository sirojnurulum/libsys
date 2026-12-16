# Gateway WhatsApp opsional berbasis stdlib (urllib) tanpa dependency tambahan.
# Konfigurasi diambil dari settings/env: WHATSAPP_API_URL dan WHATSAPP_API_TOKEN.
import json
import os
import re
from urllib import error, request

from django.conf import settings


# Error umum pengiriman WhatsApp (kode alasan ada di argumen pesan).
class WhatsAppError(Exception):
    pass


# Error khusus saat gateway belum dikonfigurasi (WHATSAPP_API_URL kosong).
class WhatsAppNotConfigured(WhatsAppError):
    pass


# Baca konfigurasi dari settings lebih dulu, lalu fallback ke environment variable.
def _config(name: str) -> str:
    value = getattr(settings, name, "") or ""
    if not value:
        value = os.environ.get(name, "")
    return str(value).strip()


# True bila URL gateway WhatsApp tersedia; dipakai untuk melewati fitur saat nonaktif.
def is_whatsapp_configured() -> bool:
    return bool(_config("WHATSAPP_API_URL"))


# Normalisasi nomor Indonesia: buang spasi/tanda hubung, ubah +62/62/0 menjadi 628...
def normalize_phone(phone: str) -> str:
    # Buang karakter pemisah umum (spasi, tanda hubung, titik, kurung).
    cleaned = re.sub(r"[\s\-.()]", "", phone or "").strip()
    # Buang tanda plus di awal.
    cleaned = cleaned.removeprefix("+")
    # Nomor lokal 0... -> 62...
    if cleaned.startswith("0"):
        cleaned = "62" + cleaned[1:]
    # Nomor 62... sudah dalam format internasional Indonesia; biarkan.
    return cleaned


# Kirim satu pesan WhatsApp lewat HTTP POST JSON ke gateway yang dikonfigurasi.
# `opener` dapat di-inject (mis. mock di test) agar tidak melakukan network nyata.
def send_whatsapp_message(
    *, phone: str, body: str, opener=request.urlopen, timeout: int = 5
):
    # URL gateway wajib ada; bila kosong, fitur dianggap nonaktif.
    url = _config("WHATSAPP_API_URL")
    if not url:
        raise WhatsAppNotConfigured("not_configured")
    # Token opsional; bila diisi dikirim sebagai Bearer token.
    token = _config("WHATSAPP_API_TOKEN")
    # Payload JSON standar gateway: nomor tujuan ternormalisasi + isi pesan.
    payload = json.dumps({"to": normalize_phone(phone), "message": body}).encode("utf-8")
    # Header dasar JSON, tambah Authorization bila token tersedia.
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    # Susun request POST.
    req = request.Request(url, data=payload, headers=headers, method="POST")
    try:
        # Eksekusi request; error transport/HTTP dibungkus jadi WhatsAppError.
        return opener(req, timeout=timeout)
    except (error.HTTPError, error.URLError, TimeoutError, ValueError, OSError) as exc:
        raise WhatsAppError("send_failed") from exc
