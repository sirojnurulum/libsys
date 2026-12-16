import pytest
from django.core.exceptions import ValidationError
from django.test import RequestFactory

from digital.access import client_ip, is_in_library_network
from digital.models import AllowedNetwork


@pytest.mark.django_db
def test_allowed_network_validates_cidr():
    valid = AllowedNetwork(cidr="10.0.0.0/8", label="LAN")
    valid.full_clean()
    with pytest.raises(ValidationError):
        AllowedNetwork(cidr="not-a-cidr").full_clean()


@pytest.mark.django_db
def test_library_network_check_is_default_deny_and_matches_active_cidr():
    assert is_in_library_network("10.1.2.3") is False
    network = AllowedNetwork.objects.create(cidr="10.0.0.0/8", label="LAN")
    assert is_in_library_network("10.1.2.3") is True
    assert is_in_library_network("192.168.1.5") is False
    assert is_in_library_network("invalid") is False
    network.is_active = False
    network.save()
    assert is_in_library_network("10.1.2.3") is False


def test_client_ip_trusts_real_ip_only_from_trusted_proxy():
    rf = RequestFactory()
    direct = rf.get("/", REMOTE_ADDR="10.0.0.5")
    assert client_ip(direct) == "10.0.0.5"

    proxied = rf.get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="10.9.8.7")
    assert client_ip(proxied) == "10.9.8.7"

    spoofed = rf.get("/", REMOTE_ADDR="203.0.113.5", HTTP_X_REAL_IP="10.9.8.7")
    assert client_ip(spoofed) == "203.0.113.5"

    bad_header = rf.get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_REAL_IP="not-an-ip")
    assert client_ip(bad_header) == "127.0.0.1"
