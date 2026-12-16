import ipaddress

from django.conf import settings

from .models import AllowedNetwork


# Ubah kumpulan string CIDR menjadi objek network; entri invalid diabaikan.
def _parse_networks(values) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks = []
    for value in values:
        try:
            networks.append(ipaddress.ip_network(str(value).strip(), strict=False))
        except ValueError:
            # Lewati CIDR yang tidak valid agar tidak memblokir pengecekan lain.
            continue
    return networks


# Cek apakah sebuah IP (string) termasuk salah satu jaringan (IPv4/IPv6 sesuai versi).
def _ip_in_networks(ip: str, networks) -> bool:
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        # IP tidak valid dianggap bukan bagian jaringan.
        return False
    # Cocokkan versi alamat dulu agar tidak error membandingkan IPv4 dengan IPv6.
    return any(address.version == network.version and address in network for network in networks)


# Cek apakah IP klien berada pada jaringan perpustakaan yang diizinkan.
def is_in_library_network(ip: str) -> bool:
    # Ambil semua CIDR aktif dari database.
    cidrs = AllowedNetwork.objects.filter(is_active=True).values_list("cidr", flat=True)
    networks = _parse_networks(cidrs)
    # Tidak ada jaringan aktif -> akses ditolak (fail closed).
    if not networks:
        return False
    return _ip_in_networks(ip, networks)


# Tentukan IP klien sebenarnya; header proxy hanya dipercaya dari proxy terpercaya.
def client_ip(request) -> str:
    # IP koneksi langsung (REMOTE_ADDR).
    remote = (request.META.get("REMOTE_ADDR") or "").strip()
    # Daftar CIDR proxy terpercaya dari settings (dipisah koma).
    trusted_values = getattr(settings, "TRUSTED_PROXY_CIDRS", "")
    trusted = _parse_networks(str(trusted_values).split(","))
    # Hanya jika koneksi berasal dari proxy terpercaya, pakai header X-Real-IP.
    if remote and _ip_in_networks(remote, trusted):
        real = (request.META.get("HTTP_X_REAL_IP") or "").strip()
        try:
            ipaddress.ip_address(real)
        except ValueError:
            pass  # header tidak valid -> abaikan, pakai remote
        else:
            return real
    return remote


# Cek kelayakan anggota: aktif dan masa keanggotaan belum habis (hari ini).
def patron_is_eligible(patron, today=None) -> bool:
    from django.utils import timezone

    # Tidak ada patron atau status nonaktif -> tidak layak.
    if patron is None or not patron.is_active:
        return False
    # Pakai tanggal yang disuntikkan atau tanggal lokal hari ini.
    day = today or timezone.localdate()
    return patron.membership_expires_at >= day
