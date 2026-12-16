from types import SimpleNamespace

import pytest

from kiosk_agent.agent import KioskAgent, build_parser, execute_command


class Clock:
    def __init__(self, value=1000.0):
        self.value = value

    def __call__(self):
        return self.value


class FakeRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        return SimpleNamespace(returncode=0)


def test_execute_command_maps_platform_commands_and_unlock_is_local():
    runner = FakeRunner()
    execute_command("lock", runner=runner, system="Linux")
    assert runner.calls[-1] == ["loginctl", "lock-session"]
    execute_command("lock", runner=runner, system="Windows")
    assert runner.calls[-1] == ["rundll32.exe", "user32.dll,LockWorkStation"]
    execute_command("restart", runner=runner, system="Linux")
    assert runner.calls[-1] == ["systemctl", "reboot"]
    execute_command("shutdown", runner=runner, system="Linux")
    assert runner.calls[-1] == ["systemctl", "poweroff"]
    execute_command("logoff", runner=runner, system="Windows")
    assert runner.calls[-1] == ["shutdown", "/l"]
    count_before = len(runner.calls)
    result = execute_command("unlock", runner=runner, system="Linux")
    assert "manual" in result.lower()
    assert len(runner.calls) == count_before
    with pytest.raises(ValueError):
        execute_command("format_disk", runner=runner, system="Linux")


def test_tick_heartbeat_executes_command_acks_and_tracks_session():
    clock = Clock(1000.0)
    runner = FakeRunner()
    calls = []
    responses = [
        (
            200,
            {
                "ok": True,
                "session": {"id": 7, "remaining_seconds": 120, "label": "Siti"},
                "commands": [{"id": 11, "command": "lock", "payload": {}}],
            },
        ),
        (200, {"ok": True, "command": {"id": 11, "status": "completed"}}),
    ]

    def transport(method, path, body, headers):
        calls.append((method, path, body, headers))
        return responses.pop(0)

    agent = KioskAgent(
        "http://server.local",
        "token-abc",
        "PC-01",
        transport=transport,
        runner=runner,
        clock=clock,
        system_name="Linux",
    )
    state = agent.tick()
    assert state["online"] is True
    assert agent.session_id == 7
    assert agent.session_deadline == 1120.0
    assert runner.calls == [["loginctl", "lock-session"]]
    assert calls[0][1] == "/api/kiosk/heartbeat/"
    assert calls[0][3]["X-Agent-Token"] == "token-abc"
    assert calls[1][1] == "/api/kiosk/commands/11/ack/"
    assert calls[1][2]["status"] == "completed"
    assert agent.ack_pending == {}


def test_offline_timeout_executes_logoff_once_when_server_down():
    clock = Clock(1000.0)
    runner = FakeRunner()
    offline = {"down": False}

    def transport(method, path, body, headers):
        if offline["down"]:
            raise OSError("server mati")
        return (
            200,
            {
                "ok": True,
                "session": {"id": 9, "remaining_seconds": 60, "label": "Tamu"},
                "commands": [],
            },
        )

    agent = KioskAgent(
        "http://server.local", "tok", "PC-01", transport=transport, runner=runner,
        clock=clock, system_name="Linux",
    )
    first = agent.tick()
    assert first["online"] is True
    assert runner.calls == []
    offline["down"] = True
    clock.value = 1061.0
    expired = agent.tick()
    assert expired["online"] is False
    assert agent.offline_locked is True
    assert runner.calls == [["gnome-session-quit", "--logout", "--no-prompt"]]
    again = agent.tick()
    assert again["online"] is False
    assert len(runner.calls) == 1


def test_failed_ack_does_not_replay_command_and_retries_ack_only():
    runner = FakeRunner()
    calls = []
    state = {"ack_fail": True}
    heartbeat_payload = {
        "ok": True,
        "session": None,
        "commands": [{"id": 21, "command": "lock", "payload": {}}],
    }

    def transport(method, path, body, headers):
        calls.append(path)
        if path == "/api/kiosk/heartbeat/":
            return 200, heartbeat_payload
        if state["ack_fail"]:
            raise OSError("ack gagal")
        return 200, {"ok": True, "command": {"id": 21, "status": "completed"}}

    agent = KioskAgent(
        "http://server.local", "tok", "PC-01", transport=transport, runner=runner,
        clock=Clock(1000.0), system_name="Linux",
    )
    agent.tick()
    assert len(runner.calls) == 1
    assert 21 in agent.ack_pending
    state["ack_fail"] = False
    agent.tick()
    assert len(runner.calls) == 1
    assert agent.ack_pending == {}
    assert calls.count("/api/kiosk/commands/21/ack/") == 2


def test_cli_parser_requires_server_token_and_code():
    parser = build_parser()
    args = parser.parse_args(["--server", "http://x", "--token", "t", "--code", "PC-1"])
    assert args.server == "http://x"
    assert args.code == "PC-1"
    assert args.interval == 10
    with pytest.raises(SystemExit):
        parser.parse_args(["--server", "http://x"])


def test_agent_state_file_prevents_replay_after_restart(tmp_path):
    state_file = tmp_path / "state.json"
    runner = FakeRunner()
    heartbeat = {
        "ok": True,
        "workstation": {"code": "PC-01"},
        "session": None,
        "commands": [{"id": 31, "command": "lock", "payload": {}}],
    }

    def transport(method, path, body, headers):
        if path == "/api/kiosk/heartbeat/":
            return 200, heartbeat
        return 200, {"ok": True, "command": {"id": 31, "status": "completed"}}

    agent1 = KioskAgent(
        "http://server.local", "tok", "PC-01", transport=transport, runner=runner,
        clock=Clock(1000.0), system_name="Linux", state_file=str(state_file),
    )
    agent1.tick()
    assert len(runner.calls) == 1
    assert state_file.exists()

    agent2 = KioskAgent(
        "http://server.local", "tok", "PC-01", transport=transport, runner=runner,
        clock=Clock(1000.0), system_name="Linux", state_file=str(state_file),
    )
    agent2.tick()
    assert len(runner.calls) == 1
    assert agent2.ack_pending == {}


def test_offline_timeout_retries_failed_logoff_until_success():
    clock = Clock(1000.0)
    calls = {"count": 0}

    def runner(args):
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("logoff gagal")
        return SimpleNamespace(returncode=0)

    def transport(method, path, body, headers):
        if clock.value < 1000.5:
            return 200, {
                "ok": True,
                "workstation": {"code": "PC-01"},
                "session": {"id": 9, "remaining_seconds": 60, "label": "Tamu"},
                "commands": [],
            }
        raise OSError("server mati")

    agent = KioskAgent(
        "http://server.local", "tok", "PC-01", transport=transport, runner=runner,
        clock=clock, system_name="Linux",
    )
    agent.tick()
    clock.value = 1061.0
    first = agent.tick()
    assert first["online"] is False
    assert agent.offline_locked is False
    assert calls["count"] == 1
    second = agent.tick()
    assert second["offline_locked"] is True
    assert calls["count"] == 2
    agent.tick()
    assert calls["count"] == 2


def test_agent_refuses_mismatched_workstation_code():
    runner = FakeRunner()
    commands = []

    def transport(method, path, body, headers):
        commands.append(path)
        if path == "/api/kiosk/heartbeat/":
            return 200, {
                "ok": True,
                "workstation": {"code": "PC-02"},
                "session": None,
                "commands": [{"id": 1, "command": "restart", "payload": {}}],
            }
        return 200, {"ok": True}

    agent = KioskAgent(
        "http://server.local", "tok", "PC-01", transport=transport, runner=runner,
        clock=Clock(1000.0), system_name="Linux",
    )
    state = agent.tick()
    assert state["fatal"] is True
    assert "tidak cocok" in state["error"]
    assert runner.calls == []
    assert commands == ["/api/kiosk/heartbeat/"]


def test_agent_locks_idle_session_once_using_policy():
    runner = FakeRunner()
    idle = {"value": 120}

    def transport(method, path, body, headers):
        if path == "/api/kiosk/heartbeat/":
            return 200, {
                "ok": True,
                "workstation": {"code": "PC-01"},
                "session": {"id": 7, "remaining_seconds": 600, "label": "Siti"},
                "commands": [],
                "policy": {"idle_timeout_minutes": 1},
            }
        return 200, {"ok": True}

    agent = KioskAgent(
        "http://server.local", "tok", "PC-01", transport=transport, runner=runner,
        clock=Clock(1000.0), system_name="Linux", idle_seconds_provider=lambda: idle["value"],
    )
    agent.tick()
    assert runner.calls == [["loginctl", "lock-session"]]
    agent.tick()
    assert runner.calls == [["loginctl", "lock-session"]]


def test_unlock_command_resets_local_lock_state_and_is_honest():
    runner = FakeRunner()
    responses = []

    def transport(method, path, body, headers):
        if path == "/api/kiosk/heartbeat/":
            return 200, {
                "ok": True,
                "workstation": {"code": "PC-01"},
                "session": {"id": 7, "remaining_seconds": 600, "label": "Siti"},
                "commands": [{"id": 41, "command": "unlock", "payload": {}}],
            }
        responses.append(body)
        return 200, {"ok": True, "command": {"id": 41, "status": "completed"}}

    agent = KioskAgent(
        "http://server.local", "tok", "PC-01", transport=transport, runner=runner,
        clock=Clock(1000.0), system_name="Linux",
    )
    agent.session_id = 7
    agent.offline_locked = True
    agent.enforced_sessions.add(7)
    agent.idle_locked_session_id = 7
    agent.tick()
    assert agent.offline_locked is False
    assert 7 not in agent.enforced_sessions
    assert agent.idle_locked_session_id is None
    assert runner.calls == []
    assert "manual" in responses[-1]["result"].lower()


def test_agent_tracks_browsing_mode_from_heartbeat_policy():
    payload = {
        "ok": True,
        "workstation": {"code": "PC-01"},
        "session": None,
        "commands": [],
        "policy": {"idle_timeout_minutes": 15, "browsing_mode": "restricted"},
    }

    def transport(method, path, body, headers):
        return 200, payload

    agent = KioskAgent(
        "http://server.local", "tok", "PC-01", transport=transport,
        runner=FakeRunner(), clock=Clock(1000.0), system_name="Linux",
    )
    assert agent.browsing_mode == "general"
    agent.tick()
    assert agent.browsing_mode == "restricted"
    # Heartbeat tanpa field browsing_mode -> kembali ke default "general".
    payload["policy"] = {"idle_timeout_minutes": 15}
    agent.tick()
    assert agent.browsing_mode == "general"


def test_kiosk_agent_systemd_unit_and_readme_document_install():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    unit_path = root / "deploy" / "libsys-kiosk-agent.service"
    assert unit_path.exists()
    unit = unit_path.read_text()
    assert "Type=simple" in unit
    assert "WorkingDirectory=/opt/libsys" in unit
    assert "EnvironmentFile=" in unit
    assert "Restart=always" in unit
    exec_line = next(line for line in unit.splitlines() if line.startswith("ExecStart="))
    for flag in ("--server", "--token", "--code", "--state-file"):
        assert flag in exec_line

    readme = (root / "kiosk_agent" / "README.md").read_text()
    assert "libsys-kiosk-agent.service" in readme
    assert "systemctl enable" in readme
    assert "--state-file" in readme or "state-file" in readme
