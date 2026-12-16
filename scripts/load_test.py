#!/usr/bin/env python3
"""Alat load smoke test ringan (stdlib saja) untuk endpoint GET LibSys.

Mengirim sejumlah request GET secara paralel memakai ThreadPoolExecutor,
mencatat latensi per request (perf_counter), lalu mencetak ringkasan
Bahasa Indonesia atau JSON.
"""

import argparse
import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from http import client as http_client
from urllib import error, request

DEFAULT_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_PATH = "/katalog/"
DEFAULT_REQUESTS = 20
DEFAULT_CONCURRENCY = 4
DEFAULT_TIMEOUT = 10.0


def positive_int(raw):
    """Argparse type: pastikan nilai bilangan bulat positif."""
    try:
        value = int(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(f"nilai '{raw}' harus bilangan bulat positif") from None
    if value <= 0:
        raise argparse.ArgumentTypeError(f"nilai '{raw}' harus bilangan bulat positif")
    return value


def positive_float(raw):
    """Argparse type: pastikan nilai bilangan positif (finite)."""
    try:
        value = float(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(f"nilai '{raw}' harus bilangan positif") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"nilai '{raw}' harus bilangan positif")
    return value


def percentile(values, p):
    """Hitung persentil p (0-100) dengan interpolasi linear.

    Daftar kosong mengembalikan 0.0. Nilai p di luar 0-100 memicu ValueError.
    """
    if not values:
        return 0.0
    if not 0 <= p <= 100:
        raise ValueError("persentil harus di antara 0 dan 100")
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (p / 100.0) * (len(ordered) - 1)
    low = math.floor(pos)
    high = math.ceil(pos)
    if low == high:
        return ordered[low]
    weight = pos - low
    return ordered[low] + (ordered[high] - ordered[low]) * weight


def summarize(latencies, statuses):
    """Ringkas latensi (ms) dan status HTTP (None = error transport)."""
    total = len(statuses)
    success = sum(1 for status in statuses if status is not None and 200 <= status < 300)
    failed = total - success
    error_rate = round(failed / total * 100.0, 2) if total else 0.0
    return {
        "total": total,
        "success": success,
        "failed": failed,
        "error_rate": error_rate,
        "p50_ms": round(percentile(latencies, 50), 2),
        "p95_ms": round(percentile(latencies, 95), 2),
        "max_ms": round(max(latencies), 2) if latencies else 0.0,
    }


def _build_url(base_url, path):
    """Gabungkan base URL dan path tanpa memedulikan garis miring ganda."""
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


def _fetch_once(url, timeout):
    """Kirim satu GET; kembalikan (latensi_ms, status_http_atau_None)."""
    started = time.perf_counter()
    status = None
    try:
        with request.urlopen(url, timeout=timeout) as response:
            status = response.status
            response.read()
    except error.HTTPError as exc:
        # Kode 4xx/5xx tetap dicatat sebagai status gagal, bukan exception.
        status = exc.code
        exc.close()
    except (error.URLError, http_client.HTTPException, OSError, ValueError):
        status = None
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return elapsed_ms, status


def run_load(base_url, path, requests, concurrency, timeout):
    """Jalankan load GET paralel dan kembalikan dict ringkasan."""
    if requests <= 0:
        raise ValueError("requests harus positif")
    if concurrency <= 0:
        raise ValueError("concurrency harus positif")
    if timeout <= 0:
        raise ValueError("timeout harus positif")

    url = _build_url(base_url, path)
    latencies = []
    statuses = []
    with ThreadPoolExecutor(max_workers=concurrency) as executor:
        futures = [executor.submit(_fetch_once, url, timeout) for _ in range(requests)]
        for future in futures:
            elapsed_ms, status = future.result()
            latencies.append(elapsed_ms)
            statuses.append(status)
    return summarize(latencies, statuses)


def format_summary(summary):
    """Format ringkasan menjadi teks Bahasa Indonesia."""
    lines = [
        "Ringkasan load test:",
        f"  Total request : {summary['total']}",
        f"  Sukses (2xx)  : {summary['success']}",
        f"  Gagal         : {summary['failed']}",
        f"  Error rate    : {summary['error_rate']:.2f}%",
        f"  Latensi p50   : {summary['p50_ms']:.2f} ms",
        f"  Latensi p95   : {summary['p95_ms']:.2f} ms",
        f"  Latensi maks  : {summary['max_ms']:.2f} ms",
    ]
    return "\n".join(lines)


def build_parser():
    """Susun parser argumen CLI."""
    parser = argparse.ArgumentParser(
        prog="load_test.py",
        description="Load smoke test GET sederhana untuk LibSys (stdlib saja).",
        epilog=(
            "Kode keluar: 0 bila semua request berhasil (2xx); "
            "1 bila ada request gagal atau mengalami error transport."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help="URL dasar server yang diuji",
    )
    parser.add_argument(
        "--path",
        default=DEFAULT_PATH,
        help="Path endpoint GET yang diuji",
    )
    parser.add_argument(
        "--requests",
        type=positive_int,
        default=DEFAULT_REQUESTS,
        help="Jumlah total request",
    )
    parser.add_argument(
        "--concurrency",
        type=positive_int,
        default=DEFAULT_CONCURRENCY,
        help="Jumlah request paralel",
    )
    parser.add_argument(
        "--timeout",
        type=positive_float,
        default=DEFAULT_TIMEOUT,
        help="Timeout per request dalam detik",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Cetak ringkasan dalam format JSON",
    )
    return parser


def main(argv=None):
    """Titik masuk CLI; kembalikan kode keluar 0 (lulus) atau 1 (gagal)."""
    args = build_parser().parse_args(argv)
    summary = run_load(
        base_url=args.base_url,
        path=args.path,
        requests=args.requests,
        concurrency=args.concurrency,
        timeout=args.timeout,
    )
    if args.json:
        print(json.dumps(summary))
    else:
        print(format_summary(summary))
    return 0 if summary["total"] > 0 and summary["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
