import os
import subprocess
from pathlib import Path

import pytest
from django.conf import settings

ROOT = Path(__file__).resolve().parent.parent


def read(path: str) -> str:
    return (ROOT / path).read_text()


def test_production_container_files_and_dependencies():
    dockerfile = read("Dockerfile")
    assert "python:3.13-slim" in dockerfile
    assert "gunicorn" in dockerfile
    assert "USER " in dockerfile
    assert "EXPOSE 8000" in dockerfile
    assert "gunicorn>=23.0" in read("requirements.txt")
    dockerignore = read(".dockerignore")
    for entry in [".git", ".venv", ".env", "private_media", "backups"]:
        assert entry in dockerignore


def test_production_compose_services_security_and_volumes():
    compose = read("docker-compose.prod.yml")
    assert "postgres:16" in compose
    assert "pg_isready" in compose
    assert "exec gunicorn" in compose
    assert "GUNICORN_WORKERS" in compose
    assert "GUNICORN_TIMEOUT" in compose
    assert "gthread" in compose
    assert "service_healthy" in compose
    assert "healthcheck:" in compose
    assert "subnet: 172.28.0.0/16" in compose
    assert "./deploy/proxy.inc:/etc/nginx/snippets/libsys-proxy.conf:ro" in compose
    assert "migrate --noinput" in compose
    assert "collectstatic --noinput" in compose
    assert "nginx:1.27-alpine" in compose
    assert "80:80" in compose
    assert "private_media:/app/private_media" in compose
    assert "static:/app/staticfiles" in compose
    assert "env_file" in compose
    assert ".env.prod" in compose


def test_nginx_proxies_application_and_denies_private_media():
    nginx = read("deploy/nginx.conf")
    assert "location /private-media/" in nginx
    deny_block = nginx.split("location /private-media/", 1)[1].split("}", 1)[0]
    assert "return 404" in deny_block or "deny all" in deny_block
    assert "resolver 127.0.0.11 valid=10s ipv6=off;" in nginx
    assert "set $libsys_upstream http://web:8000;" in nginx
    assert "proxy_pass $libsys_upstream;" in nginx
    assert "include /etc/nginx/snippets/libsys-proxy.conf;" in nginx
    proxy_inc = read("deploy/proxy.inc")
    assert "X-Real-IP $remote_addr" in proxy_inc
    assert "X-Forwarded-For $proxy_add_x_forwarded_for" in proxy_inc
    assert "X-Forwarded-Proto $libsys_forwarded_proto" in proxy_inc
    assert "client_max_body_size 25m" in nginx
    assert "real_ip_header X-Forwarded-For;" in nginx
    assert "set_real_ip_from 172.28.0.0/16;" in nginx
    assert "real_ip_recursive on;" in nginx
    assert "limit_req_zone" in nginx and "login_limit" in nginx
    for header in [
        "X-Content-Type-Options nosniff",
        "X-Frame-Options SAMEORIGIN",
        "Referrer-Policy strict-origin-when-cross-origin",
        "Strict-Transport-Security",
        "Content-Security-Policy",
    ]:
        assert header in nginx
    assert "libsys_deny_internal" in nginx


def test_production_env_example_is_safe_template():
    env_example = read(".env.prod.example")
    assert "DEBUG=0" in env_example
    assert "SECRET_KEY=" in env_example
    assert "ALLOWED_HOSTS=" in env_example
    assert "CSRF_TRUSTED_ORIGINS=" in env_example
    assert "POSTGRES_PASSWORD=" in env_example
    assert "TRUSTED_PROXY_CIDRS=172.28.0.0/16" in env_example
    assert "SESSION_COOKIE_SECURE=1" in env_example
    assert "CSRF_COOKIE_SECURE=1" in env_example
    assert "TRUST_PROXY_SSL=1" in env_example
    gitignore = read(".gitignore")
    assert ".env.prod" in gitignore
    assert "backups/" in gitignore


def test_settings_support_production_proxy_and_cookie_env():
    assert isinstance(settings.CSRF_TRUSTED_ORIGINS, list)
    assert settings.SESSION_COOKIE_SECURE in (True, False)
    assert settings.CSRF_COOKIE_SECURE in (True, False)
    source = read("libsys/settings.py")
    assert 'env("CSRF_TRUSTED_ORIGINS"' in source
    assert 'SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")' in source
    assert 'SESSION_COOKIE_SECURE = env("SESSION_COOKIE_SECURE", "0") == "1"' in source


def test_backup_script_has_valid_bash_syntax_and_retention():
    script = ROOT / "scripts" / "backup_db.sh"
    assert script.exists()
    assert os.access(script, os.X_OK)
    result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    content = script.read_text()
    assert "pg_dump" in content
    assert "gzip" in content
    assert "RETENTION_DAYS" in content
    assert "set -euo pipefail" in content


def test_ci_workflow_runs_lint_checks_migrations_and_tests():
    ci = read(".github/workflows/ci.yml")
    assert "postgres:16" in ci
    assert "3.13" in ci
    assert "ruff check ." in ci
    assert "manage.py check" in ci
    assert "makemigrations --check --dry-run" in ci
    assert "pytest" in ci
    assert "POSTGRES_DB" in ci


def test_makefile_has_production_targets():
    makefile = read("Makefile")
    for target in ["prod-up:", "prod-down:", "backup:"]:
        assert target in makefile
    assert "docker-compose.prod.yml" in makefile
    assert "scripts/backup_db.sh" in makefile


import sys


def run_settings_import(extra_env):
    env = {"PYTHONPATH": str(ROOT), "PATH": os.environ.get("PATH", "")}
    env.update(extra_env)
    return subprocess.run(
        [sys.executable, "-c", "import libsys.settings as s; print(s.DEBUG)"],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        check=False,
    )


def test_settings_secure_production_defaults():
    strong = "a" * 60
    default_run = run_settings_import({"SECRET_KEY": strong})
    assert default_run.returncode == 0, default_run.stderr
    assert default_run.stdout.strip() == "False"
    dev = run_settings_import({"DEBUG": "1"})
    assert dev.returncode == 0, dev.stderr
    assert dev.stdout.strip() == "True"
    for bad_env in [
        {"DEBUG": "0"},
        {"DEBUG": "0", "SECRET_KEY": ""},
        {"DEBUG": "0", "SECRET_KEY": "short"},
        {"DEBUG": "0", "SECRET_KEY": "ganti-dengan-kunci-acak-panjang-minimal-50-karakter"},
    ]:
        result = run_settings_import(bad_env)
        assert result.returncode != 0
        assert "SECRET_KEY" in result.stderr


@pytest.mark.django_db
def test_healthz_checks_database(client, monkeypatch):
    from django.db import OperationalError

    import core.views as core_views

    def broken_cursor(*args, **kwargs):
        raise OperationalError("db down")

    monkeypatch.setattr(core_views.connection, "cursor", broken_cursor)
    response = client.get("/healthz/")
    assert response.status_code == 503
    assert response.json() == {"status": "error"}


def test_smtp_settings_read_from_environment():
    env = {
        "PYTHONPATH": str(ROOT),
        "PATH": os.environ.get("PATH", ""),
        "SECRET_KEY": "b" * 60,
        "DEBUG": "0",
        "EMAIL_HOST": "smtp.example.id",
        "EMAIL_PORT": "587",
        "EMAIL_HOST_USER": "mailer",
        "EMAIL_HOST_PASSWORD": "secret",
        "EMAIL_USE_TLS": "1",
        "EMAIL_USE_SSL": "0",
    }
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import libsys.settings as s; print(s.EMAIL_HOST, s.EMAIL_PORT, s.EMAIL_HOST_USER, s.EMAIL_USE_TLS, s.EMAIL_USE_SSL)",
        ],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "smtp.example.id 587 mailer True False"
    env_example = read(".env.prod.example")
    for key in ["EMAIL_HOST=", "EMAIL_PORT=", "EMAIL_HOST_USER=", "EMAIL_HOST_PASSWORD=", "EMAIL_USE_TLS=", "EMAIL_USE_SSL="]:
        assert key in env_example


def test_env_example_documents_tls_requirement():
    env_example = read(".env.prod.example")
    assert "reverse proxy TLS" in env_example
    assert "SESSION_COOKIE_SECURE=1" in env_example
    assert "TRUSTED_PROXY_CIDRS=172.28.0.0/16" in env_example


def test_backup_and_restore_scripts_are_hardened():
    backup = (ROOT / "scripts" / "backup_db.sh").read_text()
    assert "source" not in backup
    assert "umask 077" in backup
    assert "chmod 700" in backup
    assert "chmod 600" in backup
    assert "trap" in backup
    assert "gzip -t" in backup
    assert 'sh -c' in backup and "pg_dump" in backup
    restore = ROOT / "scripts" / "restore_db.sh"
    assert restore.exists()
    assert os.access(restore, os.X_OK)
    result = subprocess.run(["bash", "-n", str(restore)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    content = restore.read_text()
    assert "gzip -t" in content
    assert "psql" in content
    assert "set -euo pipefail" in content


@pytest.mark.django_db
def test_client_ip_trusts_only_configured_proxy():
    from django.test import RequestFactory, override_settings

    from digital.access import client_ip

    rf = RequestFactory()
    with override_settings(TRUSTED_PROXY_CIDRS="172.28.0.0/16"):
        trusted = rf.get("/", REMOTE_ADDR="172.28.0.2", HTTP_X_REAL_IP="203.0.113.9")
        assert client_ip(trusted) == "203.0.113.9"
        untrusted = rf.get("/", REMOTE_ADDR="203.0.113.5", HTTP_X_REAL_IP="10.0.0.5")
        assert client_ip(untrusted) == "203.0.113.5"
