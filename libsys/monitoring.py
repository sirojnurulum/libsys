# Integrasi monitoring error opsional (Sentry) untuk aplikasi libsys.
# Sifatnya opsional: bila SENTRY_DSN kosong atau sentry-sdk gagal dimuat,
# aplikasi tetap berjalan normal tanpa monitoring. Tidak ada PII yang dikirim.
import logging  # Untuk mencatat peringatan saat monitoring dinonaktifkan/gagal.
import math  # Untuk memvalidasi nilai sample rate (NaN/inf dianggap tidak valid).
import os  # Untuk membaca environment variable SENTRY_*.

# Logger khusus modul monitoring agar peringatan mudah difilter.
logger = logging.getLogger(__name__)


def _parse_sample_rate(value: float | str) -> float:
    """Ubah nilai sample rate menjadi float 0.0..1.0; nilai tidak valid -> 0.0."""
    try:
        rate = float(value)  # Terima float, int, atau string angka.
    except (TypeError, ValueError):
        return 0.0  # Nilai tidak bisa dikonversi dianggap 0.0 (tanpa tracing).
    if not math.isfinite(rate):
        return 0.0  # NaN/inf dianggap tidak valid.
    # Batasi ke rentang 0.0..1.0 agar aman dikirim ke SDK.
    return max(0.0, min(1.0, rate))


def _django_integrations() -> list:
    """Ambil integrasi Django Sentry bila tersedia; selain itu daftar kosong."""
    try:
        from sentry_sdk.integrations.django import DjangoIntegration

        return [DjangoIntegration()]
    except Exception:  # noqa: BLE001
        # sentry-sdk tidak ada atau tanpa modul integrasi Django -> tetap aman.
        return []


def configure_sentry(
    *,
    dsn: str = "",
    environment: str = "development",
    traces_sample_rate: float | str = 0.0,
    sdk_init=None,
) -> bool:
    """Konfigurasikan Sentry secara opsional; True bila SDK berhasil diinisialisasi."""
    # DSN kosong/blank berarti monitoring nonaktif: jangan panggil SDK sama sekali.
    if not isinstance(dsn, str) or not dsn.strip():
        return False
    dsn = dsn.strip()  # Rapikan spasi di tepi DSN sebelum dikirim ke SDK.
    rate = _parse_sample_rate(traces_sample_rate)  # Pastikan sample rate selalu aman.

    # Bila sdk_init tidak disuntik (produksi), muat sentry_sdk secara malas (lazy).
    if sdk_init is None:
        try:
            import sentry_sdk
        except Exception as exc:  # noqa: BLE001
            # SDK belum terpasang -> degradasi anggun, aplikasi tetap jalan.
            logger.warning(
                "sentry-sdk tidak tersedia (%s); monitoring error dinonaktifkan.", exc
            )
            return False
        sdk_init = sentry_sdk.init  # Gunakan fungsi init bawaan SDK.

    # Siapkan integrasi Django bila tersedia; injeksi sdk_init tetap bisa dipakai saat test.
    integrations = _django_integrations()
    try:
        sdk_init(
            dsn=dsn,
            environment=environment,
            traces_sample_rate=rate,
            # Jangan pernah mengirim data pribadi pengguna. Parameter ini masih diterima SDK 2.x;
            # stub sentry-sdk 3.x belum mendefinisikannya.
            send_default_pii=False,  # type: ignore[call-arg]
            integrations=integrations,
        )
    except Exception as exc:  # noqa: BLE001
        # Kegagalan inisialisasi tidak boleh menggagalkan startup aplikasi.
        logger.warning(
            "Gagal menginisialisasi Sentry (%s); aplikasi tetap berjalan tanpa monitoring.",
            exc,
        )
        return False
    return True


def init_sentry() -> bool:
    """Baca konfigurasi SENTRY_* dari environment lalu delegasikan ke configure_sentry."""
    return configure_sentry(
        dsn=os.environ.get("SENTRY_DSN", ""),  # Default kosong = monitoring nonaktif.
        environment=os.environ.get("SENTRY_ENVIRONMENT", "development"),
        traces_sample_rate=os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0.0"),
    )
