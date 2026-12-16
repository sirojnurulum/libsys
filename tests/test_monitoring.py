# Test untuk integrasi monitoring error opsional (Sentry).
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sentry_sdk.integrations.django import DjangoIntegration

from libsys import monitoring
from libsys.monitoring import configure_sentry, init_sentry

ROOT = Path(__file__).resolve().parent.parent


class _Recorder:
    """Penyimpan panggilan sdk_init palsu untuk memeriksa argumen yang dikirim."""

    def __init__(self):
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)


def test_configure_sentry_empty_dsn_does_not_init_sdk():
    recorder = _Recorder()

    assert configure_sentry(dsn="", sdk_init=recorder) is False
    assert configure_sentry(dsn="   ", sdk_init=recorder) is False
    assert recorder.calls == []


def test_configure_sentry_valid_dsn_calls_sdk_init_with_expected_options():
    recorder = _Recorder()

    result = configure_sentry(
        dsn="https://public@example.ingest.sentry.io/1",
        environment="production",
        traces_sample_rate=0.25,
        sdk_init=recorder,
    )

    assert result is True
    assert len(recorder.calls) == 1
    kwargs = recorder.calls[0]
    assert kwargs["dsn"] == "https://public@example.ingest.sentry.io/1"
    assert kwargs["environment"] == "production"
    assert kwargs["traces_sample_rate"] == 0.25
    assert kwargs["send_default_pii"] is False
    assert len(kwargs["integrations"]) == 1
    assert isinstance(kwargs["integrations"][0], DjangoIntegration)


@pytest.mark.parametrize(
    ("raw_rate", "expected"),
    [
        (0.5, 0.5),
        ("0.5", 0.5),
        (" 0.25 ", 0.25),
        (2, 1.0),
        (5.5, 1.0),
        (-1, 0.0),
        ("-0.2", 0.0),
        ("abc", 0.0),
        (None, 0.0),
        (float("nan"), 0.0),
        (float("inf"), 0.0),
    ],
)
def test_configure_sentry_parses_and_clamps_sample_rate(raw_rate, expected):
    recorder = _Recorder()

    result = configure_sentry(
        dsn="https://public@example.ingest.sentry.io/1",
        traces_sample_rate=raw_rate,
        sdk_init=recorder,
    )

    assert result is True
    assert recorder.calls[0]["traces_sample_rate"] == expected


def test_configure_sentry_handles_sdk_init_failure_gracefully(caplog):
    def failing_init(**_kwargs):
        raise RuntimeError("sentry down")

    with caplog.at_level(logging.WARNING, logger="libsys.monitoring"):
        result = configure_sentry(
            dsn="https://public@example.ingest.sentry.io/1",
            sdk_init=failing_init,
        )

    assert result is False
    assert any(record.levelno == logging.WARNING for record in caplog.records)


def test_configure_sentry_warns_when_sentry_sdk_missing(monkeypatch, caplog):
    monkeypatch.setitem(sys.modules, "sentry_sdk", None)

    with caplog.at_level(logging.WARNING, logger="libsys.monitoring"):
        result = configure_sentry(dsn="https://public@example.ingest.sentry.io/1")

    assert result is False
    assert any(record.levelno == logging.WARNING for record in caplog.records)


def test_init_sentry_reads_env_and_delegates(monkeypatch):
    captured = {}

    def fake_configure_sentry(**kwargs):
        captured.update(kwargs)
        return True

    monkeypatch.setenv("SENTRY_DSN", "https://public@example.ingest.sentry.io/1")
    monkeypatch.setenv("SENTRY_ENVIRONMENT", "staging")
    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "0.4")
    monkeypatch.setattr(monitoring, "configure_sentry", fake_configure_sentry)

    assert init_sentry() is True
    assert captured == {
        "dsn": "https://public@example.ingest.sentry.io/1",
        "environment": "staging",
        "traces_sample_rate": "0.4",
    }


def test_init_sentry_uses_defaults_when_env_absent(monkeypatch):
    captured = {}

    def fake_configure_sentry(**kwargs):
        captured.update(kwargs)
        return False

    monkeypatch.delenv("SENTRY_DSN", raising=False)
    monkeypatch.delenv("SENTRY_ENVIRONMENT", raising=False)
    monkeypatch.delenv("SENTRY_TRACES_SAMPLE_RATE", raising=False)
    monkeypatch.setattr(monitoring, "configure_sentry", fake_configure_sentry)

    assert init_sentry() is False
    assert captured == {
        "dsn": "",
        "environment": "development",
        "traces_sample_rate": "0.0",
    }


def _subprocess_env():
    env = os.environ.copy()
    for key in ("SENTRY_DSN", "SENTRY_ENVIRONMENT", "SENTRY_TRACES_SAMPLE_RATE"):
        env.pop(key, None)
    env.pop("DJANGO_SETTINGS_MODULE", None)
    env.update(
        {
            "DEBUG": "0",
            "SECRET_KEY": "s" * 64,
            "POSTGRES_DB": "libsys_mon",
        }
    )
    return env


@pytest.mark.parametrize(
    ("extra_env", "expected"),
    [
        ({}, {"dsn": "", "environment": "development", "rate": "0.0"}),
        (
            {"SENTRY_ENVIRONMENT": "staging", "SENTRY_TRACES_SAMPLE_RATE": "0.25"},
            {"dsn": "", "environment": "staging", "rate": "0.25"},
        ),
    ],
)
def test_settings_import_with_empty_dsn_exposes_settings(extra_env, expected):
    env = _subprocess_env()
    env.update(extra_env)
    code = (
        "import json\n"
        "from libsys import settings\n"
        "print('RESULT=' + json.dumps({"
        "'dsn': settings.SENTRY_DSN, "
        "'environment': settings.SENTRY_ENVIRONMENT, "
        "'rate': settings.SENTRY_TRACES_SAMPLE_RATE}))\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    line = next(row for row in result.stdout.splitlines() if row.startswith("RESULT="))
    payload = json.loads(line.split("RESULT=", 1)[1])
    assert payload == expected


def test_settings_import_survives_sentry_init_failure():
    env = _subprocess_env()
    env["SENTRY_DSN"] = "https://public@example.invalid/1"
    code = (
        "import sentry_sdk\n"
        "def _boom(**_kwargs):\n"
        "    raise RuntimeError('unit test boom')\n"
        "sentry_sdk.init = _boom\n"
        "from libsys import settings\n"
        "print(settings.SENTRY_DSN)\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert "https://public@example.invalid/1" in result.stdout


def test_env_example_documents_sentry_settings():
    content = (ROOT / ".env.example").read_text(encoding="utf-8")

    assert "SENTRY_DSN" in content
    assert "SENTRY_ENVIRONMENT" in content
    assert "SENTRY_TRACES_SAMPLE_RATE" in content


def test_requirements_include_sentry_sdk():
    content = (ROOT / "requirements.txt").read_text(encoding="utf-8")

    assert "sentry-sdk>=2.0" in content
