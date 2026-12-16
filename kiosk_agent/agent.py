"""Standalone LibSys kiosk agent (stdlib only).

Run on each public PC: python -m kiosk_agent.agent --server URL --token TOKEN --code PC-01
"""
import argparse
import json
import logging
import os
import platform
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_AGENT_VERSION = "0.1.0"
logger = logging.getLogger("kiosk_agent")
COMMANDS = {
    "Windows": {
        "lock": ["rundll32.exe", "user32.dll,LockWorkStation"],
        "logoff": ["shutdown", "/l"],
        "restart": ["shutdown", "/r", "/t", "0"],
        "shutdown": ["shutdown", "/s", "/t", "0"],
    },
    "Darwin": {
        "lock": ["pmset", "displaysleepnow"],
        "logoff": ["osascript", "-e", 'tell application "System Events" to log out'],
        "restart": ["osascript", "-e", 'tell application "System Events" to restart'],
        "shutdown": ["osascript", "-e", 'tell application "System Events" to shut down'],
    },
    "Linux": {
        "lock": ["loginctl", "lock-session"],
        "logoff": ["gnome-session-quit", "--logout", "--no-prompt"],
        "restart": ["systemctl", "reboot"],
        "shutdown": ["systemctl", "poweroff"],
    },
}


def _default_runner(args):
    return subprocess.run(args, check=False)


def _default_idle_seconds(system_name):
    try:
        if system_name == "Linux":
            result = subprocess.run(
                ["xprintidle"], check=False, capture_output=True, text=True, timeout=5
            )
            if result.returncode != 0:
                return None
            return int(result.stdout.strip()) / 1000.0
        if system_name == "Darwin":
            result = subprocess.run(
                ["ioreg", "-c", "IOHIDSystem"],
                check=False,
                capture_output=True,
                text=True,
                timeout=5,
            )
            match = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', result.stdout)
            if not match:
                return None
            return int(match.group(1)) / 1_000_000_000
        if system_name == "Windows":
            import ctypes

            class LASTINPUTINFO(ctypes.Structure):
                _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

            info = LASTINPUTINFO()
            info.cbSize = ctypes.sizeof(LASTINPUTINFO)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
                return None
            elapsed_ms = ctypes.windll.kernel32.GetTickCount() - info.dwTime
            return max(0, elapsed_ms) / 1000.0
    except Exception:  # noqa: BLE001 - idle detection is best-effort
        return None
    return None


def execute_command(command, payload=None, runner=None, system=None):
    if command == "unlock":
        return "Unlock dicatat; buka kunci secara manual di OS."
    system_name = system or platform.system()
    platform_commands = COMMANDS.get(system_name)
    if platform_commands is None or command not in platform_commands:
        raise ValueError(f"Perintah tidak didukung: {command}")
    args = platform_commands[command]
    run = runner or _default_runner
    result = run(args)
    returncode = getattr(result, "returncode", 0)
    if returncode not in (0, None):
        raise RuntimeError(f"Perintah {command} gagal dengan kode {returncode}")
    return f"{command} dijalankan."


class KioskAgent:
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
        self.server_url = server_url.rstrip("/")
        self.token = token
        self.workstation_code = workstation_code
        self.transport = transport or self._default_transport
        self.runner = runner
        self.clock = clock
        self.interval = interval
        self.agent_version = agent_version
        self.system_name = system_name or platform.system()
        self.state_file = str(state_file) if state_file else None
        self.executed_ids = self._load_executed()
        self.idle_seconds_provider = idle_seconds_provider or (
            lambda: _default_idle_seconds(self.system_name)
        )
        self.session_id = None
        self.session_deadline = None
        self.offline_locked = False
        self.enforced_sessions = set()
        self.ack_pending = {}
        self.last_local_action = ""
        self.idle_timeout_minutes = 0
        self.idle_locked_session_id = None
        self.fatal_error = None

    def _headers(self):
        return {
            "X-Agent-Token": self.token,
            "Content-Type": "application/json",
        }

    def _default_transport(self, method, path, body, headers):
        request = urllib.request.Request(
            self.server_url + path,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                raw = response.read().decode("utf-8")
                return response.status, json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            try:
                data = json.loads(exc.read().decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                data = {}
            return exc.code, data

    def _load_executed(self):
        if not self.state_file:
            return set()
        try:
            payload = json.loads(Path(self.state_file).read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return set()
        raw = payload.get("executed", []) if isinstance(payload, dict) else []
        if not isinstance(raw, list):
            return set()
        ids = set()
        for value in raw:
            try:
                ids.add(int(value))
            except (TypeError, ValueError):
                continue
        return ids

    def _persist_executed(self):
        if not self.state_file:
            return
        path = Path(self.state_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        with open(tmp_path, "w", encoding="utf-8") as handle:
            json.dump({"executed": sorted(self.executed_ids)}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)

    def _record_executed(self, command_id):
        if command_id in self.executed_ids:
            return
        self.executed_ids.add(command_id)
        self._persist_executed()

    def _enforce_local_deadline(self):
        if self.session_id is None or self.session_deadline is None:
            return
        if self.session_id in self.enforced_sessions:
            return
        if self.clock() < self.session_deadline:
            return
        try:
            result = execute_command(
                "logoff", runner=self.runner, system=self.system_name
            )
        except Exception as exc:  # noqa: BLE001 - offline timeout must not crash agent
            self.last_local_action = f"Gagal logoff lokal: {exc}"
            self.offline_locked = False
            return
        self.last_local_action = result
        self.enforced_sessions.add(self.session_id)
        self.offline_locked = True

    def _enforce_idle_lock(self):
        if (
            self.session_id is None
            or self.idle_timeout_minutes <= 0
            or self.idle_locked_session_id == self.session_id
        ):
            return
        try:
            idle_seconds = self.idle_seconds_provider()
        except Exception:  # noqa: BLE001 - idle detection is best-effort
            return
        if idle_seconds is None or idle_seconds < self.idle_timeout_minutes * 60:
            return
        try:
            result = execute_command("lock", runner=self.runner, system=self.system_name)
        except Exception as exc:  # noqa: BLE001 - retry idle lock on next tick
            self.last_local_action = f"Gagal kunci idle: {exc}"
            return
        self.last_local_action = result
        self.idle_locked_session_id = self.session_id

    def _flush_ack(self, command_id):
        status, result = self.ack_pending[command_id]
        try:
            response_status, _ = self.transport(
                "POST",
                f"/api/kiosk/commands/{command_id}/ack/",
                {"status": status, "result": result},
                self._headers(),
            )
        except Exception:  # noqa: BLE001 - retry ack on next tick
            return False
        if response_status == 200:
            self.ack_pending.pop(command_id, None)
            return True
        if 400 <= response_status < 500 and response_status not in (401, 429):
            self.ack_pending.pop(command_id, None)
            return False
        return False

    def _handle_command(self, entry):
        command_id = entry.get("id")
        if command_id is None:
            return
        if command_id in self.ack_pending:
            return
        command = entry.get("command", "")
        if command_id in self.executed_ids:
            status = "completed"
            result = "Perintah sudah pernah dijalankan."
        else:
            try:
                self._record_executed(command_id)
                result = execute_command(
                    command,
                    entry.get("payload") or {},
                    runner=self.runner,
                    system=self.system_name,
                )
                status = "completed"
            except Exception as exc:  # noqa: BLE001 - report command failure to server
                result = str(exc)[:500]
                status = "failed"
        if command == "unlock" and status == "completed":
            self.offline_locked = False
            if self.session_id is not None:
                self.enforced_sessions.discard(self.session_id)
            self.idle_locked_session_id = None
        self.ack_pending[command_id] = (status, result)

    def _offline_result(self, error):
        self._enforce_local_deadline()
        return {
            "online": False,
            "error": str(error),
            "session_id": self.session_id,
            "offline_locked": self.offline_locked,
        }

    def tick(self):
        heartbeat = {
            "agent_version": self.agent_version,
            "status": "in_session" if self.session_id else "online",
        }
        try:
            status, data = self.transport(
                "POST", "/api/kiosk/heartbeat/", heartbeat, self._headers()
            )
        except Exception as exc:  # noqa: BLE001 - offline mode must keep local timer
            return self._offline_result(exc)
        if status != 200 or not isinstance(data, dict) or not data.get("ok"):
            return self._offline_result(f"HTTP {status}")
        workstation_info = data.get("workstation")
        if isinstance(workstation_info, dict):
            server_code = workstation_info.get("code")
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
        session = data.get("session")
        if session:
            session_id = session.get("id")
            if session_id != self.session_id:
                self.offline_locked = False
                self.idle_locked_session_id = None
            self.session_id = session_id
            try:
                remaining = max(0, int(session.get("remaining_seconds", 0)))
            except (TypeError, ValueError):
                remaining = 0
            self.session_deadline = self.clock() + remaining
        else:
            self.session_id = None
            self.session_deadline = None
            self.offline_locked = False
            self.idle_locked_session_id = None
        policy = data.get("policy")
        if isinstance(policy, dict):
            try:
                idle_value = int(policy.get("idle_timeout_minutes") or 0)
            except (TypeError, ValueError):
                idle_value = 0
            self.idle_timeout_minutes = max(0, idle_value)
        commands = data.get("commands") or []
        if not isinstance(commands, list):
            commands = []
        for entry in commands:
            if isinstance(entry, dict):
                self._handle_command(entry)
        for command_id in list(self.ack_pending):
            self._flush_ack(command_id)
        self._enforce_idle_lock()
        self._enforce_local_deadline()
        return {
            "online": True,
            "session_id": self.session_id,
            "commands": len(commands),
            "offline_locked": self.offline_locked,
        }


def build_parser():
    parser = argparse.ArgumentParser(description="LibSys kiosk agent")
    parser.add_argument("--server", required=True, help="URL server LibSys, mis. http://server:8000")
    parser.add_argument("--token", required=True, help="Token agen workstation")
    parser.add_argument("--code", required=True, help="Kode workstation, mis. PC-01")
    parser.add_argument("--interval", type=float, default=10, help="Interval heartbeat (detik)")
    parser.add_argument("--agent-version", default=DEFAULT_AGENT_VERSION)
    parser.add_argument(
        "--state-file",
        default=os.environ.get(
            "LIBSYS_KIOSK_STATE_FILE", str(Path.home() / ".libsys-kiosk-agent-state.json")
        ),
        help="Berkas state lokal untuk mencegah eksekusi ulang perintah",
    )
    parser.add_argument("--once", action="store_true", help="Jalankan satu tick lalu keluar")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    agent = KioskAgent(
        args.server,
        args.token,
        args.code,
        interval=args.interval,
        agent_version=args.agent_version,
        state_file=args.state_file,
    )
    try:
        while True:
            state = agent.tick()
            logger.info("tick: %s", state)
            if state.get("fatal"):
                break
            if args.once:
                break
            time.sleep(args.interval)
    except KeyboardInterrupt:
        logger.info("agent dihentikan")


if __name__ == "__main__":
    main()
