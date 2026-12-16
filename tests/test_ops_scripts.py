"""Test untuk alat load test dan runbook restore drill (Workstream W19)."""

import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LOAD_SCRIPT = ROOT / "scripts" / "load_test.py"
DRILL_RUNBOOK = ROOT / "scripts" / "restore_drill.md"


@pytest.fixture(scope="module")
def load_test_module():
    """Muat scripts/load_test.py sebagai modul agar fungsinya bisa diuji langsung."""
    spec = importlib.util.spec_from_file_location("load_test_script", LOAD_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _TestHandler(BaseHTTPRequestHandler):
    """Handler HTTP lokal: /katalog/* -> 200, path lain -> 404."""

    counts = {"total": 0}

    def do_GET(self):
        self.counts["total"] += 1
        if self.path.startswith("/katalog/"):
            body = b"ok"
            self.send_response(200)
        else:
            body = b"tidak ditemukan"
            self.send_response(404)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


@pytest.fixture(scope="module")
def local_http_target():
    """Jalankan server HTTP stdlib di thread lokal (tanpa jaringan eksternal)."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TestHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        yield base_url
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_percentile_edge_cases(load_test_module):
    percentile = load_test_module.percentile
    assert percentile([], 95) == 0.0
    assert percentile([42.0], 50) == 42.0
    assert percentile([30, 10, 40, 20], 0) == 10.0
    assert percentile([30, 10, 40, 20], 100) == 40.0
    assert percentile([10, 20, 30, 40], 50) == 25.0
    assert percentile([10, 20, 30, 40], 95) == pytest.approx(38.5)
    with pytest.raises(ValueError):
        percentile([1.0], -1)
    with pytest.raises(ValueError):
        percentile([1.0], 101)


def test_summarize_counts_and_latency_stats(load_test_module):
    summary = load_test_module.summarize(
        [10.0, 20.0, 30.0, 40.0], [200, 200, 500, None]
    )
    assert summary == {
        "total": 4,
        "success": 2,
        "failed": 2,
        "error_rate": 50.0,
        "p50_ms": 25.0,
        "p95_ms": 38.5,
        "max_ms": 40.0,
    }
    empty = load_test_module.summarize([], [])
    assert empty == {
        "total": 0,
        "success": 0,
        "failed": 0,
        "error_rate": 0.0,
        "p50_ms": 0.0,
        "p95_ms": 0.0,
        "max_ms": 0.0,
    }


def test_load_test_script_is_executable():
    assert LOAD_SCRIPT.is_file()
    assert os.access(LOAD_SCRIPT, os.X_OK)
    first_line = LOAD_SCRIPT.read_text().splitlines()[0]
    assert first_line.startswith("#!/usr/bin/env python3")


def test_cli_help_lists_options_and_exit_code_policy():
    proc = subprocess.run(
        [sys.executable, str(LOAD_SCRIPT), "--help"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0
    out = proc.stdout
    for flag in [
        "--base-url",
        "--path",
        "--requests",
        "--concurrency",
        "--timeout",
        "--json",
    ]:
        assert flag in out
    assert "http://127.0.0.1:8000" in out
    assert "/katalog/" in out
    assert "Kode keluar" in out


@pytest.mark.parametrize(
    "args",
    [
        ["--requests", "0"],
        ["--requests", "-1"],
        ["--requests", "abc"],
        ["--concurrency", "0"],
        ["--concurrency", "-2"],
        ["--timeout", "0"],
        ["--timeout", "-5"],
        ["--timeout", "abc"],
    ],
)
def test_cli_rejects_invalid_positive_arguments(args):
    proc = subprocess.run(
        [sys.executable, str(LOAD_SCRIPT), *args],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode != 0
    assert proc.stderr.strip() != ""


def test_run_load_function_against_local_server(load_test_module, local_http_target):
    summary = load_test_module.run_load(
        base_url=local_http_target,
        path="/katalog/",
        requests=6,
        concurrency=2,
        timeout=5.0,
    )
    assert summary["total"] == 6
    assert summary["success"] == 6
    assert summary["failed"] == 0
    assert summary["error_rate"] == 0.0
    assert summary["p50_ms"] >= 0
    assert summary["p95_ms"] >= summary["p50_ms"]
    assert summary["max_ms"] >= summary["p95_ms"]


def test_cli_json_output_hits_local_server(local_http_target):
    _TestHandler.counts["total"] = 0
    proc = subprocess.run(
        [
            sys.executable,
            str(LOAD_SCRIPT),
            "--base-url",
            local_http_target,
            "--path",
            "/katalog/",
            "--requests",
            "10",
            "--concurrency",
            "2",
            "--timeout",
            "5",
            "--json",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert set(data) == {
        "total",
        "success",
        "failed",
        "error_rate",
        "p50_ms",
        "p95_ms",
        "max_ms",
    }
    assert data["total"] == 10
    assert data["success"] == 10
    assert data["failed"] == 0
    assert data["error_rate"] == 0.0
    assert data["p95_ms"] >= 0
    assert data["max_ms"] >= data["p95_ms"]
    assert _TestHandler.counts["total"] == 10


def test_cli_text_output_is_indonesian(local_http_target):
    proc = subprocess.run(
        [
            sys.executable,
            str(LOAD_SCRIPT),
            "--base-url",
            local_http_target,
            "--path",
            "/katalog/",
            "--requests",
            "2",
            "--concurrency",
            "1",
            "--timeout",
            "5",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    for label in ["Total", "Sukses", "Gagal", "Error rate", "p50", "p95", "maks"]:
        assert label in out


def test_cli_failure_exit_code_nonzero_for_404(local_http_target):
    proc = subprocess.run(
        [
            sys.executable,
            str(LOAD_SCRIPT),
            "--base-url",
            local_http_target,
            "--path",
            "/tidak-ada/",
            "--requests",
            "4",
            "--concurrency",
            "2",
            "--timeout",
            "5",
            "--json",
        ],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 1
    data = json.loads(proc.stdout)
    assert data["total"] == 4
    assert data["success"] == 0
    assert data["failed"] == 4
    assert data["error_rate"] == 100.0


def test_restore_drill_runbook_has_required_sections_and_commands():
    assert DRILL_RUNBOOK.is_file()
    text = DRILL_RUNBOOK.read_text()
    for needle in [
        "scripts/backup_db.sh",
        "scripts/restore_db.sh",
        ".env.prod",
        "libsys_restore_drill",
        "COMPOSE_PROJECT_NAME",
        "YA",
        "migrate --check",
        "healthz/",
        "/katalog/",
        "/staf/login/",
        "bulanan",
        "JANGAN",
        "produksi",
        "- [ ]",
    ]:
        assert needle in text, f"runbook tidak memuat: {needle}"
    for heading in ["Prasyarat", "Membuat Backup", "Verifikasi", "Rollback", "Jadwal"]:
        assert heading in text, f"runbook tidak memuat bagian: {heading}"
    lower = text.lower()
    assert "destruktif" in lower
    assert "konfirmasi" in lower


def test_makefile_has_load_test_target_and_help():
    makefile = (ROOT / "Makefile").read_text()
    assert "BASE_URL ?= http://127.0.0.1:8000" in makefile
    assert "LOAD_REQUESTS ?= 20" in makefile
    assert "LOAD_CONCURRENCY ?= 4" in makefile
    assert re.search(r"^\.PHONY:.*\bload-test\b", makefile, re.MULTILINE)
    assert re.search(r"^load-test:", makefile, re.MULTILINE)
    help_proc = subprocess.run(
        ["make", "help"], cwd=ROOT, check=False, capture_output=True, text=True, timeout=30
    )
    assert help_proc.returncode == 0
    assert "load-test" in help_proc.stdout
    dry = subprocess.run(
        ["make", "-n", "load-test"], cwd=ROOT, check=False, capture_output=True, text=True, timeout=30
    )
    assert dry.returncode == 0
    assert "scripts/load_test.py" in dry.stdout
    assert "--base-url http://127.0.0.1:8000" in dry.stdout
    assert "--requests 20" in dry.stdout
    assert "--concurrency 4" in dry.stdout
