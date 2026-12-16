import ipaddress

from django.conf import settings

from .models import AllowedNetwork


def _parse_networks(values) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks = []
    for value in values:
        try:
            networks.append(ipaddress.ip_network(str(value).strip(), strict=False))
        except ValueError:
            continue
    return networks


def _ip_in_networks(ip: str, networks) -> bool:
    try:
        address = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(address.version == network.version and address in network for network in networks)


def is_in_library_network(ip: str) -> bool:
    cidrs = AllowedNetwork.objects.filter(is_active=True).values_list("cidr", flat=True)
    networks = _parse_networks(cidrs)
    if not networks:
        return False
    return _ip_in_networks(ip, networks)


def client_ip(request) -> str:
    remote = (request.META.get("REMOTE_ADDR") or "").strip()
    trusted_values = getattr(settings, "TRUSTED_PROXY_CIDRS", "")
    trusted = _parse_networks(str(trusted_values).split(","))
    if remote and _ip_in_networks(remote, trusted):
        real = (request.META.get("HTTP_X_REAL_IP") or "").strip()
        try:
            ipaddress.ip_address(real)
        except ValueError:
            pass
        else:
            return real
    return remote


def patron_is_eligible(patron, today=None) -> bool:
    from django.utils import timezone

    if patron is None or not patron.is_active:
        return False
    day = today or timezone.localdate()
    return patron.membership_expires_at >= day
