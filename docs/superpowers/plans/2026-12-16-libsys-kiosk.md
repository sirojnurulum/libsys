# LibSys Kiosk Workstation Plan (Plan 4)

> **For agentic workers:** Use superpowers:executing-plans and superpowers:test-driven-development. Steps are RED→GREEN.

**Goal:** Add staff-controlled public PC kiosk management: workstations with per-device agent tokens, time-limited visitor sessions, remote commands (lock/unlock/restart/logoff/shutdown), policy settings, and a standalone Python agent with offline session timeout enforcement.

**Architecture:** New `kiosk` Django app (modular monolith) with JSON agent API authenticated by hashed per-device tokens; staff dashboard/server-rendered templates; standalone stdlib-only `kiosk_agent/` package runnable as a service. Business rules live in `kiosk/services.py`.

**Tech Stack:** Django 5.2, PostgreSQL, Django Templates, stdlib agent (urllib/json/subprocess), pytest.

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md` (§4 alur 8, §5 Fase 1 Kiosk, §6 Workstation/KioskPolicy/KioskSession/AgentCommand)

## Global Constraints

- UI/pesan Bahasa Indonesia; kode/identifier English.
- Token agen tidak pernah disimpan plaintext; hanya hash SHA-256; tampilkan sekali saat dibuat/reset.
- Satu workstation hanya boleh punya satu sesi aktif (partial unique constraint).
- Sesi pengunjung wajib batas waktu (`ends_at`); agen menegakkan timeout lokal saat server tak terjangkau.
- Aksi staf kritis (buat workstation, reset token, ubah policy, mulai/akhiri/perpanjang sesi, kirim perintah, ack perintah) mencatat `AuditLog`.
- Semua elemen interaktif HTML memakai `data-testid`; CSRF pada form staf.
- Jangan commit/push kecuali diminta user. Test command `.venv/bin/pytest -q`; ruff bersih.

## Review Focus

1. Token agen tidak bocor di list/detail/API/log; autentikasi API menolak token salah/nonaktif.
2. Sesi hanya satu aktif per PC; anggota nonaktif/kedaluwarsa/terrestriksi atau kuota harian habis ditolak.
3. Perintah idempotent: ack berulang tidak menimpa hasil final; polling tidak mengembalikan perintah selesai.
4. Timeout lokal agen tetap berjalan saat server mati dan tidak mengeksekusi logoff berulang.
5. Permission RBAC: Petugas Kiosk boleh kelola, staf tanpa permission 403, anggota 403/redirect.

---

### Task 1: Kiosk Models, Token Auth, Agent API

**Files:**
- Create: `kiosk/__init__.py`, `kiosk/apps.py`, `kiosk/models.py`, `kiosk/services.py`, `kiosk/api.py`, `kiosk/migrations/0001_initial.py`
- Modify: `libsys/settings.py` (INSTALLED_APPS += `kiosk`), `libsys/urls.py` (3 API routes)
- Test: `tests/test_kiosk_api.py`

**Interfaces:**
- Produces:
  - `KioskPolicy(name unique default "default", default_session_minutes=60, idle_timeout_minutes=15, max_daily_minutes_per_patron=180, allow_guest=True, browsing_mode="general")`; `get_active_policy() -> KioskPolicy`.
  - `Workstation(name, code unique, location, agent_token_hash sha256, is_active, status online/offline/in_session/locked/error, last_seen_at, agent_version, timestamps)`.
  - `KioskSession(workstation FK, patron FK null SET_NULL, guest_name, started_at, ends_at, ended_at null, status active/ended/expired/cancelled, extended_minutes, timestamps)` + partial UniqueConstraint `one_active_session_per_workstation`; property `is_active`.
  - `AgentCommand(workstation FK related_name commands, command lock/unlock/restart/logoff/shutdown, payload JSON, status pending/delivered/completed/failed, result text, issued_by FK User null, created_at, delivered_at null, completed_at null)`.
  - `create_workstation(*, name, code, location, actor) -> tuple[Workstation, str]`; `reset_workstation_token(*, workstation_id, actor) -> str`; token plain returned once; audit `workstation.create`, `workstation.token_reset`.
  - `authenticate_agent(request) -> Workstation | None` using header `X-Agent-Token` (or `Authorization: Token <token>`), active only.
- Endpoints:
  - `POST /api/kiosk/heartbeat/` header token; body `{agent_version?, status?}`; updates last_seen_at/agent_version/status if provided valid status; returns `{ok, workstation:{id,code,status}, session:{id,ends_at,remaining_seconds,label}|null, commands:[{id,command,payload}], policy:{default_session_minutes,idle_timeout_minutes}, server_time}`. Marks returned pending commands as delivered? Keep status pending until poll? Simpler heartbeat returns pending/delivered commands not completed? Define: heartbeat returns commands with status pending (or delivered with delivered_at null?) and sets delivered_at now/status delivered when returned? For idempotence, return pending only; agent ack marks completed; if lost agent will re-poll pending because server only marks delivered in ack? We can include pending commands; ack endpoint handles delivered separately. Test expects pending returned; after ack, no longer returned. On heartbeat no status change for commands until ack. `AgentCommand.status` pending -> ack completed/failed; delivered_at set on ack? Better `POST /api/kiosk/commands/<id>/ack/` body `{status:"completed"|"failed", result}`; sets status, completed_at, result, delivered_at if null; idempotent if already completed/failed return 200 same. Heartbeat returns pending only.
  - `POST /api/kiosk/commands/<int:command_id>/ack/` token; only workstation owner; invalid status 400; returns `{ok, command:{id,status}}`; idempotent.
  - Unauthorized -> JSON 401.

Steps TDD:
- Test models/constraint/service token hashing/audit.
- Test API auth (missing/invalid/inactive 401), heartbeat updates fields/returns session/commands/policy, pending commands not repeated after ack, ack idempotent and ownership, invalid ack 400.
- Implement models/migration/services/api/urls; run tests.

### Task 2: Staff Kiosk Dashboard, Policy, Sessions, Commands

**Files:**
- Create: `kiosk/forms.py`, `kiosk/views.py`, templates `staff/kiosk_dashboard.html`, `staff/kiosk_workstation_form.html`, `staff/kiosk_policy_form.html`
- Modify: `libsys/urls.py`, `core/roles.py` (Petugas Kiosk all kiosk perms; Admin all; Pustakawan view only), `templates/staff/base.html` nav Kiosk gated `perms.kiosk.view_workstation`
- Test: `tests/test_kiosk_staff.py`

**Interfaces / URLs:**
- `/staf/kiosk/` dashboard (`staff_kiosk_dashboard`, perm `kiosk.view_workstation`): workstation cards grouped by location, online if `last_seen_at >= now-120s`, active session, forms to issue commands (POST to `/staf/kiosk/workstation/<pk>/perintah/` `staff_kiosk_command`, perm `kiosk.change_workstation`), buttons lock/unlock/restart/logoff/shutdown `data-testid="kiosk-cmd-<cmd>-<ws.pk>"`.
- `/staf/kiosk/workstation/baru/` create (`kiosk.add_workstation`): form name/code/location; on success render `staff/kiosk_workstation_form.html` with one-time token shown `data-testid="kiosk-new-token"` (never on GET).
- `/staf/kiosk/workstation/<pk>/token/` POST reset token (`kiosk.change_workstation`), show new token once on form page with `kiosk-new-token`.
- `/staf/kiosk/pengaturan/` policy edit (`kiosk.change_kioskpolicy`): default_session_minutes, idle_timeout_minutes, max_daily_minutes_per_patron, allow_guest; log `kioskpolicy.update`.
- `/staf/kiosk/workstation/<pk>/sesi/mulai/` POST start session (`kiosk.add_kiosksession`): fields member_no optional, guest_name optional, duration_minutes optional; `start_session(*, workstation_id, member_no="", guest_name="", duration_minutes=None, actor, now=None)` validates workstation active, no active session (`session_active`), patron lookup/active/expiry/restriction (`patron_not_found`, `patron_inactive`, `patron_expired`, `patron_restricted`), guest allowed (`guest_not_allowed`), duration default policy default_session_minutes or provided 1..240; daily quota for patron: total minutes of sessions today (ended: actual from started_at to min(ended_at, ends_at)? simpler sum `min(ended_at, ends_at)-started_at` for sessions started today; active excluded? Since only one active per PC; across PC sum) if max_daily >0 and used + duration > max -> clamp? Reject `daily_quota_exceeded`; create active session ends_at=now+duration; workstation status in_session; audit `session.start`.
- `/staf/kiosk/sesi/<pk>/akhiri/` POST end (`kiosk.change_kiosksession`): set ended_at=now, status ended, workstation status online (if matches), audit `session.end`; already ended -> `session_already_ended`.
- `/staf/kiosk/sesi/<pk>/perpanjang/` POST extend (`kiosk.change_kiosksession`): minutes positive default 15; active & not ended; ends_at += minutes; extended_minutes += minutes; audit `session.extend`.
- `issue_command(*, workstation_id, command, actor, payload=None) -> AgentCommand` validates command enum/active workstation; audit `command.issue`.
- `ack_command(*, workstation_id, command_id, status, result="", now=None)` idempotent; audit `command.ack`.
- Tests: permissions (Petugas Kiosk OK, staff no perm 403, member 403/redirect), create workstation token shown once/hash, reset, policy save audit, start patron/guest session/ends_at/quota/restrictions/duplicate, extend/end, dashboard displays & command issue audit, ack behavior via API already tested.

### Task 3: Standalone Python Kiosk Agent

**Files:**
- Create: `kiosk_agent/__init__.py`, `kiosk_agent/agent.py`, `kiosk_agent/README.md`
- Test: `tests/test_kiosk_agent.py`

**Interfaces:**
- `KioskAgent(server_url, token, workstation_code, *, transport=None, runner=None, clock=time.time, interval=10)`:
  - `heartbeat_payload(agent_version, status)`; `default_transport(method, path, body, headers) -> (status, dict)` using urllib.
  - `tick() -> dict` does heartbeat; on success updates local session expiry (`remaining_seconds`), executes pending commands via `execute_command(command, payload, runner)`, acks via POST, returns state; on network failure keeps local deadline and if session expired executes local `logoff` once (offline timeout) and marks locked; no repeated logoff.
  - `execute_command(command, payload, runner)` pure dispatch: lock -> platform lock command; unlock -> allowed callback/no-op? define command runner receives `(command, payload)` maybe simpler: default `default_runner(command)` maps:
    - `lock`: Windows `rundll32.exe user32.dll,LockWorkStation`; macOS `pmset displaysleepnow`; Linux `loginctl lock-session`.
    - `unlock`: no OS command; returns "unlock tercatat" (agent kiosk lock state reset)
    - `logoff`: Windows `shutdown /l`; macOS `osascript -e 'tell application "System Events" to log out'`; Linux `loginctl terminate-user`? Use `gnome-session-quit --logout --no-prompt`; command may vary; document.
    - `restart`: Windows `shutdown /r /t 0`; macOS `osascript -e 'tell application "System Events" to restart'`; Linux `systemctl reboot`.
    - `shutdown`: Windows `shutdown /s /t 0`; macOS `osascript ... shut down`; Linux `systemctl poweroff`.
    - For test inject `runner(command_tuple)` mapping? Better `execute_command(command, payload, runner, system=platform.system())` and runner receives list args; test capture.
  - CLI main `python -m kiosk_agent.agent --server URL --token TOKEN --code PC-01 [--interval 10] [--agent-version 0.1.0]`; logging to stderr; loop tick forever with KeyboardInterrupt handling. No third-party deps.
- Tests: tick success with fake transport: returns session remaining 120 sets deadline, pending command lock executed and ack sent; second tick server returns command still? fake server handles ack; verify. Offline timeout: first tick gets session remaining 1, then transport raises for next ticks with fake clock advanced; executes logoff once; locked stays. Ack failure doesn't crash. execute_command mapping per OS. CLI help? maybe unit test argparse/build_parser.

### Task 4: Verification & Review
- `pytest -q`, `ruff check .`, `manage.py check`, `makemigrations --check --dry-run`, fresh Code Reviewer subagent; fix Critical/Important with TDD; report in Bahasa Indonesia.
