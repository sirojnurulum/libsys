import os
import subprocess
import sys
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.test import RequestFactory, override_settings

ROOT = Path(__file__).resolve().parent.parent


def read(path: str) -> str:
    return (ROOT / path).read_text()


def run_settings(code: str, extra_env: dict[str, str] | None = None):
    """Import settings di subprocess dengan environment terkontrol."""
    env = {
        "PYTHONPATH": str(ROOT),
        "PATH": os.environ.get("PATH", ""),
        "DEBUG": "1",
        "SECRET_KEY": "x" * 64,
    }
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        check=False,
    )


def test_password_validators_are_configured():
    classes = {v["NAME"]: v for v in settings.AUTH_PASSWORD_VALIDATORS}
    minimum = "django.contrib.auth.password_validation.MinimumLengthValidator"
    assert minimum in classes
    assert classes[minimum].get("OPTIONS", {}).get("min_length") == 8
    assert "django.contrib.auth.password_validation.CommonPasswordValidator" in classes
    assert "django.contrib.auth.password_validation.NumericPasswordValidator" in classes
    for weak in ["pendek", "password", "12345678"]:
        with pytest.raises(ValidationError):
            validate_password(weak)


def test_structured_logging_configuration():
    logging_config = settings.LOGGING
    assert logging_config["version"] == 1
    handler = next(iter(logging_config["handlers"].values()))
    assert handler["class"] == "logging.StreamHandler"
    formatter = logging_config["formatters"][handler["formatter"]]
    for field in ("%(asctime)s", "%(levelname)s", "%(name)s", "%(message)s"):
        assert field in formatter["format"]
    assert logging_config["root"]["handlers"]
    assert logging_config["root"]["level"] == settings.LOG_LEVEL
    assert settings.LOG_LEVEL in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


def test_log_level_env_override_and_validation():
    ok = run_settings(
        "import libsys.settings as s; print(s.LOG_LEVEL, s.LOGGING['root']['level'])",
        {"LOG_LEVEL": "debug"},
    )
    assert ok.returncode == 0, ok.stderr
    assert ok.stdout.strip() == "DEBUG DEBUG"
    bad = run_settings("import libsys.settings", {"LOG_LEVEL": "TIDAK-VALID"})
    assert bad.returncode != 0
    assert "LOG_LEVEL" in bad.stderr


def test_rate_limit_and_notification_settings_defaults():
    assert settings.LOGIN_RATE_LIMIT_ATTEMPTS >= 20
    assert settings.LOGIN_RATE_LIMIT_WINDOW == 300
    assert hasattr(settings, "NOTIFICATION_DAILY_LIMIT")


@pytest.mark.django_db
def test_security_headers_added_to_public_response(client):
    response = client.get("/katalog/")
    assert response.status_code == 200
    csp = response["Content-Security-Policy"]
    for directive in [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "frame-src 'self'",
        "frame-ancestors 'self'",
        "object-src 'none'",
        "base-uri 'self'",
    ]:
        assert directive in csp
    assert response["X-Content-Type-Options"] == "nosniff"
    assert response["Referrer-Policy"] == "strict-origin-when-cross-origin"


def test_security_headers_middleware_preserves_existing_headers():
    from core.middleware import SecurityHeadersMiddleware

    rf = RequestFactory()

    def get_response(request):
        response = HttpResponse("stream")
        response["Content-Security-Policy"] = "frame-ancestors 'self'"
        response["X-Content-Type-Options"] = "custom"
        return response

    response = SecurityHeadersMiddleware(get_response)(rf.get("/ebook/1/stream/"))
    assert response["Content-Security-Policy"] == "frame-ancestors 'self'"
    assert response["X-Content-Type-Options"] == "custom"
    assert response["Referrer-Policy"] == "strict-origin-when-cross-origin"


@pytest.mark.django_db
def test_login_rate_limit_blocks_and_resets_after_success(client):
    cache.clear()
    User.objects.create_user("M001", email="siti@example.id", password="rahasia123")
    with override_settings(LOGIN_RATE_LIMIT_ATTEMPTS=2):
        assert client.post("/masuk/", {"username": "M001", "password": "salah"}).status_code == 200
        # Login berhasil menghapus hitungan percobaan gagal.
        ok = client.post("/masuk/", {"username": "M001", "password": "rahasia123"})
        assert ok.status_code == 302
        client.logout()
        # Reset terbukti karena dua percobaan gagal berikutnya masih 200.
        for _ in range(2):
            response = client.post("/masuk/", {"username": "M001", "password": "salah"})
            assert response.status_code == 200
        # Percobaan ketiga dibalas 429 sebelum view memproses login.
        blocked = client.post("/masuk/", {"username": "M001", "password": "rahasia123"})
        assert blocked.status_code == 429
        assert "Terlalu banyak" in blocked.content.decode()
        assert blocked["Retry-After"] == "300"
    cache.clear()


def test_login_rate_limit_middleware_keys_by_ip_and_path():
    from core.middleware import LoginRateLimitMiddleware

    rf = RequestFactory()
    calls: list[str] = []

    def get_response(request):
        calls.append(request.path)
        return HttpResponse("form", status=200)

    middleware = LoginRateLimitMiddleware(get_response)
    cache.clear()
    with override_settings(LOGIN_RATE_LIMIT_ATTEMPTS=1):
        staff = rf.post("/staf/login/", REMOTE_ADDR="203.0.113.7")
        assert middleware(staff).status_code == 200
        assert middleware(staff).status_code == 429
        # Path berbeda dari IP yang sama tetap boleh.
        admin = rf.post("/admin/login/", REMOTE_ADDR="203.0.113.7")
        assert middleware(admin).status_code == 200
        # IP berbeda pada path yang sama tetap boleh.
        other_ip = rf.post("/staf/login/", REMOTE_ADDR="203.0.113.8")
        assert middleware(other_ip).status_code == 200
        # GET tidak dihitung sebagai percobaan login.
        get_req = rf.get("/staf/login/", REMOTE_ADDR="203.0.113.7")
        assert middleware(get_req).status_code == 200
        assert len(calls) == 4
    cache.clear()


def test_env_example_documents_nfr_settings():
    content = read(".env.example")
    for key in [
        "OAI_REPOSITORY_NAME",
        "OAI_ADMIN_EMAIL",
        "OAI_PAGE_SIZE",
        "NOTIFICATION_DAILY_LIMIT",
        "LOG_LEVEL",
        "LOGIN_RATE_LIMIT_ATTEMPTS",
    ]:
        assert key in content


def test_readme_documents_security_and_operations():
    readme = read("README.md").lower()
    for token in [
        "content-security-policy",
        "rate limit",
        "password validator",
        "log_level",
        "oai_repository_name",
        "systemd",
    ]:
        assert token in readme


def test_playwright_debug_artifacts_ignored():
    ignore = Path(".gitignore").read_text()
    assert "playwright/*.yml" in ignore
    assert "playwright/*.log" in ignore
