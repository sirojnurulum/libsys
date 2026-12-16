"""Standalone LibSys kiosk agent (stdlib only).

Run on each public PC: python -m kiosk_agent.agent --server URL --token TOKEN --code PC-01
"""
# Import argparse untuk parsing argumen CLI.
import argparse

# Import json untuk encode/decode payload HTTP dan state file.
import json

# Import logging untuk log aktivitas agen.
import logging

# Import os untuk os.getpid dan os.replace (atomic write state file).
import os

# Import platform untuk mendeteksi OS (Windows/Darwin/Linux).
import platform

# Import re untuk parsing output ioreg (idle macOS).
import re

# Import subprocess untuk menjalankan perintah OS.
import subprocess

# Import time untuk clock dan sleep interval.
import time

# Import urllib.error/request untuk transport HTTP stdlib.
import urllib.error
import urllib.request

# Import Path untuk operasi path state file.
from pathlib import Path

# Versi default agen yang dilaporkan saat heartbeat.
DEFAULT_AGENT_VERSION = "0.1.0"
# Logger untuk modul agen kiosk.
logger = logging.getLogger("kiosk_agent")
# Peta perintah OS per platform (lock/logoff/restart/shutdown).
COMMANDS = {
    # Perintah Windows.
    "Windows": {
        "lock": ["rundll32.exe", "user32.dll,LockWorkStation"],
        "logoff": ["shutdown", "/l"],
        "restart": ["shutdown", "/r", "/t", "0"],
        "shutdown": ["shutdown", "/s", "/t", "0"],
    },
    # Perintah macOS.
    "Darwin": {
        "lock": ["pmset", "displaysleepnow"],
        "logoff": ["osascript", "-e", 'tell application "System Events" to log out'],
        "restart": ["osascript", "-e", 'tell application "System Events" to restart'],
        "shutdown": ["osascript", "-e", 'tell application "System Events" to shut down'],
    },
    # Perintah Linux.
    "Linux": {
        "lock": ["loginctl", "lock-session"],
        "logoff": ["gnome-session-quit", "--logout", "--no-prompt"],
        "restart": ["systemctl", "reboot"],
        "shutdown": ["systemctl", "poweroff"],
    },
}


# Runner default: jalankan subprocess tanpa raise error (cek returncode manual).
def _default_runner(args):
    return subprocess.run(args, check=False)


# Deteksi idle time (detik) OS secara best-effort; None bila gagal/tidak didukung.
def _default_idle_seconds(system_name):
    try:
        # Linux: pakai xprintidle (milidetik -> detik).
        if system_name == "Linux":
            result = subprocess.run(
                ["xprintidle"], check=False, capture_output=True, text=True, timeout=5
            )
            # Returncode non-zero -> idle tidak diketahui.
            if result.returncode != 0:
                return None
            return int(result.stdout.strip()) / 1000.0
        # macOS: baca HIDIdleTime dari ioreg.
        if system_name == "Darwin":
            result = subprocess.run(
                ["ioreg", "-c", "IOHIDSystem"],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
            # Cari angka HIDIdleTime (nanodetik).
            match = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', result.stdout)
            # Tidak ditemukan -> None.
            if not match:
                return None
            # Konversi nanodetik -> detik.
            return int(match.group(1)) / 1_000_000_000
        # Windows: pakai GetLastInputInfo via ctypes.
        if system_name == "Windows":
            import ctypes

            # Struktur LASTINPUTINFO untuk API Windows.
            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            info = LASTINPUTINFO()
            info.cbSize = ctypes.sizeof(LASTINPUTINFO)
            # Gagal ambil info -> None.
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
                return None
            # Selisih tick sekarang dengan waktu input terakhir (ms -> detik).
            elapsed_ms = ctypes.windll.kernel32.GetTickCount() - info.dwTime
            return max(0, elapsed_ms) / 1000.0
    # Idle detection best-effort: semua error dianggap None.
    except Exception:  # noqa: BLE001 - idle detection is best-effort
        return None
    # Platform tidak dikenal -> None.
    return None


# Eksekusi satu perintah OS (lock/unlock/logoff/restart/shutdown) untuk platform tertentu.
def execute_command(command, payload=None, runner=None, system=None):
    # "unlock" hanya dicatat; buka kunci dilakukan manual oleh OS/user.
    if command == "unlock":
        return "Unlock dicatat; buka kunci secara manual di OS."
    # Tentukan sistem operasi (argumen test atau platform asli).
    system_name = system or platform.system()
    # Ambil peta perintah untuk OS ini.
    platform_commands = COMMANDS.get(system_name)
    # Perintah tidak didukung -> ValueError.
    if platform_commands is None or command not in platform_commands:
        raise ValueError(f"Perintah tidak didukung: {command}")
    # Argumen perintah OS.
    args = platform_commands[command]
    # Pakai runner custom (test) atau default subprocess.
    run = runner or _default_runner
    # Jalankan perintah.
    result = run(args)
    # Ambil returncode (None dianggap sukses).
    returncode = getattr(result, "returncode", 0)
    # Returncode non-zero -> RuntimeError.
    if returncode not in (0, None):
        raise RuntimeError(f"Perintah {command} gagal dengan kode {returncode}")
    # Sukses -> pesan status.
    return f"{command} dijalankan."


# Agen kiosk: loop heartbeat, eksekusi perintah, timer lokal, idle lock, state file.
class KioskAgent:
    # Inisialisasi konfigurasi agen dan state runtime.
    def __init__(
        self,
        server_url,
        token,
        workstation_code,
        *,
        transport=None,
        runner=None,
        clock=time.time,
        interval=10,
        agent_version=DEFAULT_AGENT_VERSION,
        system_name=None,
        state_file=None,
        idle_seconds_provider=None,
    ):
        # Normalisasi URL server (tanpa trailing slash).
        self.server_url = server_url.rstrip("/")
        # Token agen untuk header X-Agent-Token.
        self.token = token
        # Kode workstation yang harus cocok dengan server.
        self.workstation_code = workstation_code
        # Fungsi transport HTTP (bisa di-inject saat test).
        self.transport = transport or self._default_transport
        # Runner subprocess custom (bisa di-inject saat test).
        self.runner = runner
        # Fungsi clock (default time.time) untuk deadline lokal.
        self.clock = clock
        # Interval heartbeat (detik).
        self.interval = interval
        # Versi agen yang dikirim di heartbeat.
        self.agent_version = agent_version
        # Nama sistem operasi.
        self.system_name = system_name or platform.system()
        # Path state file (disimpan sebagai string atau None).
        self.state_file = str(state_file) if state_file else None
        # Set id perintah yang sudah pernah dieksekusi (dibaca dari state file).
        self.executed_ids = self._load_executed()
        # Provider idle seconds (bisa di-inject saat test).
        self.idle_seconds_provider = idle_seconds_provider or (
            lambda: _default_idle_seconds(self.system_name)
        )
        # ID sesi aktif saat ini (dari heartbeat terakhir).
        self.session_id = None
        # Deadline lokal sesi (clock + remaining_seconds) untuk logoff offline.
        self.session_deadline = None
        # Apakah agen sudah mengunci/melakukan logoff lokal karena offline timeout.
        self.offline_locked = False
        # Set session_id yang sudah di-enforce (logoff lokal sekali per sesi).
        self.enforced_sessions = set()
        # Ack yang belum terkirim: command_id -> (status, result).
        self.ack_pending = {}
        # Pesan aksi lokal terakhir (untuk logging/observasi).
        self.last_local_action = ""
        # Timeout idle (menit) dari policy server; 0 = nonaktif.
        self.idle_timeout_minutes = 0
        # Mode browsing dari policy server (hanya informasi; belum ditegakkan di OS).
        self.browsing_mode = "general"
        # session_id yang sudah dikunci karena idle (sekali per sesi).
        self.idle_locked_session_id = None
        # Error fatal (mis. kode workstation tidak cocok) -> hentikan loop.
        self.fatal_error = None

    # Header HTTP standar untuk semua request ke server.
    def _headers(self):
        return {
            "X-Agent-Token": self.token,
            "Content-Type": "application/json",
        }

    # Transport HTTP default memakai urllib (POST JSON + timeout 10 detik).
    def _default_transport(self, method, path, body, headers):
        # Bangun request HTTP.
        request = urllib.request.Request(
            self.server_url + path,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method=method,
        )
        try:
            # Kirim request dan baca respons.
            with urllib.request.urlopen(request, timeout=10) as response:
                raw = response.read().decode("utf-8")
                # Kembalikan status dan JSON (atau {} bila body kosong).
                return response.status, json.loads(raw) if raw else {}
        # Error HTTP (4xx/5xx) -> coba parse body JSON sebagai data respons.
        except urllib.error.HTTPError as exc:
            try:
                data = json.loads(exc.read().decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                data = {}
            return exc.code, data

    # Baca state file lokal berisi daftar id perintah yang sudah dieksekusi.
    def _load_executed(self):
        # Tanpa state file -> set kosong.
        if not self.state_file:
            return set()
        try:
            payload = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        # File tidak ada / JSON rusak -> anggap kosong.
        except (OSError, ValueError, TypeError):
            return set()
        # Ambil field "executed" bila payload dict.
        raw = payload.get("executed", []) if isinstance(payload, dict) else []
        # Harus berupa list; selain itu kosong.
        if not isinstance(raw, list):
            return set()
        # Konversi tiap nilai ke int; abaikan yang tidak valid.
        ids = set()
        for value in raw:
            try:
                ids.add(int(value))
            except (TypeError, ValueError):
                continue
        return ids

    # Tulis state file secara atomik (tmp file + fsync + os.replace).
    def _persist_executed(self):
        # Tanpa state file -> tidak ada yang ditulis.
        if not self.state_file:
            return
        path = Path(self.state_file)
        # Pastikan direktori induk ada.
        path.parent.mkdir(parents=True, exist_ok=True)
        # Path sementara unik per PID.
        tmp_path = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        # Tulis JSON daftar id terurut ke file sementara.
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump({"executed": sorted(self.executed_ids)}, handle)
            handle.flush()
            # Paksa flush ke disk sebelum replace.
            os.fsync(handle.fileno())
        # Replace atomik agar state file tidak pernah setengah tertulis.
        os.replace(tmp_path, path)

    # Catat satu command_id sebagai sudah dieksekusi lalu persist ke state file.
    def _record_executed(self, command_id):
        # Sudah tercatat -> tidak perlu tulis ulang.
        if command_id in self.executed_ids:
            return
        self.executed_ids.add(command_id)
        self._persist_executed()

    # Enforce deadline sesi secara lokal saat offline: logoff sekali per sesi.
    def _enforce_local_deadline(self):
        # Tidak ada sesi / deadline -> tidak ada yang di-enforce.
        if self.session_id is None or self.session_deadline is None:
            return
        # Sesi ini sudah pernah di-enforce -> jangan ulangi.
        if self.session_id in self.enforced_sessions:
            return
        # Belum melewati deadline -> belum waktunya.
        if self.clock() < self.session_deadline:
            return
        try:
            # Jalankan logoff OS untuk mengakhiri sesi lokal.
            result = execute_command(
                "logoff", runner=self.runner, system=self.system_name
            )
        # Gagal logoff tidak boleh crash agen; reset flag offline_locked.
        except Exception as exc:  # noqa: BLE001 - offline timeout must not crash agent
            self.last_local_action = f"Gagal logoff lokal: {exc}"
            self.offline_locked = False
            return
        # Simpan hasil, tandai sesi sudah di-enforce, dan set offline_locked.
        self.last_local_action = result
        self.enforced_sessions.add(self.session_id)
        self.offline_locked = True

    # Kunci layar saat idle melewati idle_timeout_minutes (sekali per sesi).
    def _enforce_idle_lock(self):
        # Lewati bila: tidak ada sesi, timeout <= 0, atau sesi sudah dikunci.
        if (
            self.session_id is None
            or self.idle_timeout_minutes <= 0
            or self.idle_locked_session_id == self.session_id
        ):
            return
        try:
            # Ambil durasi idle OS (detik).
            idle_seconds = self.idle_seconds_provider()
        # Deteksi idle gagal -> abaikan tick ini.
        except Exception:  # noqa: BLE001 - idle detection is best-effort
            return
        # Idle tidak diketahui atau belum melewati batas -> belum kunci.
        if idle_seconds is None or idle_seconds < self.idle_timeout_minutes * 60:
            return
        try:
            # Jalankan perintah lock OS.
            result = execute_command("lock", runner=self.runner, system=self.system_name)
        # Gagal lock -> coba lagi pada tick berikutnya.
        except Exception as exc:  # noqa: BLE001 - retry idle lock on next tick
            self.last_local_action = f"Gagal kunci idle: {exc}"
            return
        # Simpan hasil dan tandai sesi ini sudah dikunci idle.
        self.last_local_action = result
        self.idle_locked_session_id = self.session_id

    # Kirim ack tertunda untuk satu command_id; hapus dari antrean bila selesai/permanen gagal.
    def _flush_ack(self, command_id):
        # Ambil status & result yang menunggu dikirim.
        status, result = self.ack_pending[command_id]
        try:
            # POST ack ke endpoint server.
            response_status, _ = self.transport(
                "POST",
                f"/api/kiosk/commands/{command_id}/ack/",
                {"status": status, "result": result},
                self._headers(),
            )
        # Error jaringan -> biarkan di antrean untuk dicoba lagi tick berikutnya.
        except Exception:  # noqa: BLE001 - retry ack on next tick
            return False
        # 200 -> ack diterima, hapus dari antrean.
        if response_status == 200:
            self.ack_pending.pop(command_id, None)
            return True
        # 4xx selain 401/429 dianggap permanen -> hapus tanpa retry.
        if 400 <= response_status < 500 and response_status not in (401, 429):
            self.ack_pending.pop(command_id, None)
            return False
        # 5xx/401/429 -> tetap di antrean untuk retry.
        return False

    # Proses satu perintah dari server: cegah duplikat, eksekusi, siapkan ack.
    def _handle_command(self, entry):
        # Ambil id perintah; tanpa id -> abaikan.
        command_id = entry.get("id")
        if command_id is None:
            return
        # Sudah ada ack pending untuk id ini -> jangan proses ulang.
        if command_id in self.ack_pending:
            return
        # Ambil jenis perintah.
        command = entry.get("command", "")
        # Bila id sudah pernah dieksekusi (dari state file) -> laporkan completed tanpa eksekusi ulang.
        if command_id in self.executed_ids:
            status = "completed"
            result = "Perintah sudah pernah dijalankan."
        else:
            try:
                # Catat id dulu (sebelum eksekusi) agar idempoten walau crash setelah ini.
                self._record_executed(command_id)
                # Eksekusi perintah OS.
                result = execute_command(
                    command,
                    entry.get("payload") or {},
                    runner=self.runner,
                    system=self.system_name,
                )
                status = "completed"
            # Kegagalan eksekusi dilaporkan ke server sebagai failed.
            except Exception as exc:  # noqa: BLE001 - report command failure to server
                result = str(exc)[:500]
                status = "failed"
        # Perintah unlock sukses -> reset flag kunci offline/idle agar sesi baru bisa terkunci lagi.
        if command == "unlock" and status == "completed":
            self.offline_locked = False
            if self.session_id is not None:
                self.enforced_sessions.discard(self.session_id)
            self.idle_locked_session_id = None
        # Masukkan ack ke antrean untuk dikirim setelah loop perintah.
        self.ack_pending[command_id] = (status, result)

    # Hasil tick saat server tidak bisa dihubungi: enforce deadline lokal dulu.
    def _offline_result(self, error):
        # Tetap jaga timer sesi secara lokal meski offline.
        self._enforce_local_deadline()
        # Kembalikan status offline.
        return {
            "online": False,
            "error": str(error),
            "session_id": self.session_id,
            "offline_locked": self.offline_locked,
        }

    # Satu siklus agen: heartbeat -> sinkron sesi/policy -> eksekusi perintah -> ack -> timer lokal.
    def tick(self):
        # Susun payload heartbeat (versi agen + status berdasarkan ada/tidaknya sesi).
        heartbeat = {
            "agent_version": self.agent_version,
            "status": "in_session" if self.session_id else "online",
        }
        try:
            # Kirim heartbeat ke server.
            status, data = self.transport(
                "POST", "/api/kiosk/heartbeat/", heartbeat, self._headers()
            )
        # Gagal jaringan -> mode offline, timer lokal tetap jalan.
        except Exception as exc:  # noqa: BLE001 - offline mode must keep local timer
            return self._offline_result(exc)
        # Respons tidak sukses -> perlakukan sebagai offline.
        if status != 200 or not isinstance(data, dict) or not data.get("ok"):
            return self._offline_result(f"HTTP {status}")
        # Validasi kode workstation dari server agar agen tidak salah pasang.
        workstation_info = data.get("workstation")
        if isinstance(workstation_info, dict):
            server_code = workstation_info.get("code")
            # Kode berbeda -> error fatal dan hentikan loop.
            if server_code and server_code != self.workstation_code:
                self.fatal_error = (
                    f"Kode workstation tidak cocok: agen {self.workstation_code}, server {server_code}."
                )
                logger.error(self.fatal_error)
                return {
                    "online": False,
                    "fatal": True,
                    "error": self.fatal_error,
                    "session_id": self.session_id,
                    "offline_locked": self.offline_locked,
                }
        # Ambil data sesi aktif dari server.
        session = data.get("session")
        if session:
            session_id = session.get("id")
            # Sesi berganti -> reset status kunci offline/idle.
            if session_id != self.session_id:
                self.offline_locked = False
                self.idle_locked_session_id = None
            # Simpan id sesi dan hitung deadline lokal dari remaining_seconds.
            self.session_id = session_id
            try:
                remaining = max(0, int(session.get("remaining_seconds", 0)))
            except (TypeError, ValueError):
                remaining = 0
            self.session_deadline = self.clock() + remaining
        # Tidak ada sesi aktif -> reset semua state sesi lokal.
        else:
            self.session_id = None
            self.session_deadline = None
            self.offline_locked = False
            self.idle_locked_session_id = None
        # Ambil policy idle dari server.
        policy = data.get("policy")
        if isinstance(policy, dict):
            try:
                idle_value = int(policy.get("idle_timeout_minutes") or 0)
            except (TypeError, ValueError):
                idle_value = 0
            # Simpan timeout idle (minimal 0).
            self.idle_timeout_minutes = max(0, idle_value)
            # Simpan mode browsing dari policy; default "general" bila kosong/tidak valid.
            browsing = policy.get("browsing_mode")
            if isinstance(browsing, str) and browsing.strip():
                self.browsing_mode = browsing.strip()[:20]
            else:
                self.browsing_mode = "general"
        # Ambil daftar perintah hasil klaim heartbeat.
        commands = data.get("commands") or []
        # Pastikan berupa list; selain itu kosong.
        if not isinstance(commands, list):
            commands = []
        # Proses tiap perintah yang diklaim.
        for entry in commands:
            if isinstance(entry, dict):
                self._handle_command(entry)
        # Coba kirim semua ack yang tertunda (iterasi salinan list keys).
        for command_id in list(self.ack_pending):
            self._flush_ack(command_id)
        # Enforce idle lock dan deadline sesi lokal.
        self._enforce_idle_lock()
        self._enforce_local_deadline()
        # Kembalikan ringkasan status tick.
        return {
            "online": True,
            "session_id": self.session_id,
            "commands": len(commands),
            "offline_locked": self.offline_locked,
        }


# Bangun parser argumen CLI agen.
def build_parser():
    parser = argparse.ArgumentParser(description="LibSys kiosk agent")
    # Argumen wajib: URL server, token agen, kode workstation.
    parser.add_argument("--server", required=True, help="URL server LibSys, mis. http://server:8000")
    parser.add_argument("--token", required=True, help="Token agen workstation")
    parser.add_argument("--code", required=True, help="Kode workstation, mis. PC-01")
    # Interval heartbeat (detik), default 10.
    parser.add_argument("--interval", type=float, default=10, help="Interval heartbeat (detik)")
    # Versi agen yang dilaporkan.
    parser.add_argument("--agent-version", default=DEFAULT_AGENT_VERSION)
    # Path state file lokal (default ~/.libsys-kiosk-agent-state.json atau env LIBSYS_KIOSK_STATE_FILE).
    parser.add_argument(
        "--state-file",
        default=os.environ.get(
            "LIBSYS_KIOSK_STATE_FILE", str(Path.home() / ".libsys-kiosk-agent-state.json")
        ),
        help="Berkas state lokal untuk mencegah eksekusi ulang perintah",
    )
    # Mode sekali jalan (satu tick lalu keluar).
    parser.add_argument("--once", action="store_true", help="Jalankan satu tick lalu keluar")
    return parser


# Entry point CLI: parse argumen, buat agen, loop tick sampai fatal/KeyboardInterrupt.
def main(argv=None):
    # Parse argumen CLI.
    args = build_parser().parse_args(argv)
    # Konfigurasi logging dasar ke stderr/stdout.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # Inisialisasi instance agen.
    agent = KioskAgent(
        args.server,
        args.token,
        args.code,
        interval=args.interval,
        agent_version=args.agent_version,
        state_file=args.state_file,
    )
    try:
        # Loop utama tanpa henti.
        while True:
            # Jalankan satu tick dan log hasilnya.
            state = agent.tick()
            logger.info("tick: %s", state)
            # Error fatal -> hentikan loop.
            if state.get("fatal"):
                break
            # Mode --once -> hentikan setelah satu tick.
            if args.once:
                break
            # Tunggu interval sebelum tick berikutnya.
            time.sleep(args.interval)
    # Ctrl+C -> log berhenti dengan bersih.
    except KeyboardInterrupt:
        logger.info("agent dihentikan")


# Jalankan main() bila modul dieksekusi langsung (python -m kiosk_agent.agent).
if __name__ == "__main__":
    main()
