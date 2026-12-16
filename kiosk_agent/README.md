# LibSys Kiosk Agent

Agen Python standalone (tanpa dependensi pihak ketiga) untuk PC pengunjung perpustakaan.

## Menjalankan

```bash
python -m kiosk_agent.agent \
  --server http://server-libsys:8000 \
  --token TOKEN_DARI_STAF \
  --code PC-01
```

Token didapat sekali saat staf membuat workstation atau mereset token di `/staf/kiosk/`.

Opsi CLI penting:

- `--state-file PATH` — berkas state lokal (default `~/.libsys-kiosk-agent-state.json` atau env `LIBSYS_KIOSK_STATE_FILE`) untuk mencegah eksekusi ulang perintah setelah agen restart.
- `--interval DETIK` — interval heartbeat (default 10 detik).
- `--once` — jalankan satu tick lalu keluar (untuk pengujian).

## Perilaku

- Heartbeat berkala ke `/api/kiosk/heartbeat/` (default tiap 10 detik).
- Menjalankan perintah staf: `lock`, `unlock`, `restart`, `logoff`, `shutdown`, lalu ack ke server.
- Menyimpan batas waktu sesi secara lokal; jika server tidak terjangkau dan waktu habis, agen menjalankan `logoff` sekali dan mengunci mode kiosk lokal.
- Ack yang gagal diulang pada tick berikutnya tanpa mengeksekusi ulang perintah.
- Mengunci layar saat idle melewati `idle_timeout_minutes` dari policy server.
- Menyimpan `browsing_mode` dari heartbeat (`general`/`restricted`) sebagai informasi; **belum** ada penegakan pembatasan browser di level OS.

## Instalasi sebagai service (Linux/systemd)

1. Salin kode agen ke `/opt/libsys` (mis. `git clone` atau rsync) sehingga modul `kiosk_agent` ada di `/opt/libsys/kiosk_agent`.
2. Buat file environment `/etc/libsys/kiosk-agent.env` dengan izin ketat:

   ```bash
   sudo install -d -m 755 /etc/libsys
   sudo tee /etc/libsys/kiosk-agent.env > /dev/null <<'EOF'
   LIBSYS_KIOSK_SERVER=http://server-libsys:8000
   LIBSYS_KIOSK_TOKEN=GANTI_DENGAN_TOKEN_AGEN
   LIBSYS_KIOSK_CODE=PC-01
   LIBSYS_KIOSK_STATE_FILE=/var/lib/libsys-kiosk/state.json
   EOF
   sudo chmod 600 /etc/libsys/kiosk-agent.env
   ```

   Simpan token **hanya** di file env (jangan di argumen command line, unit file, atau repo). Batasi `chmod 600` dan milik root agar tidak terbaca user lain. Bila token bocor, reset token workstation di `/staf/kiosk/` lalu perbarui file env.

3. Pastikan direktori state file ada dan bisa ditulis proses agen:

   ```bash
   sudo install -d -m 700 /var/lib/libsys-kiosk
   ```

4. Salin unit service dan aktifkan:

   ```bash
   sudo cp deploy/libsys-kiosk-agent.service /etc/systemd/system/libsys-kiosk-agent.service
   sudo systemctl daemon-reload
   sudo systemctl enable --now libsys-kiosk-agent.service
   sudo journalctl -u libsys-kiosk-agent.service -f
   ```

Unit memakai `Type=simple`, `WorkingDirectory=/opt/libsys`, `EnvironmentFile=/etc/libsys/kiosk-agent.env`, `ExecStart` dengan `--server/--token/--code/--state-file`, dan `Restart=always`.

## Platform lain

- **Windows**: jalankan lewat Task Scheduler saat startup atau wrapper service (mis. NSSM) dengan argumen yang sama; gunakan path state file yang dapat ditulis (mis. `C:\ProgramData\libsys-kiosk\state.json`).
- **macOS**: daftarkan sebagai LaunchAgent/LaunchDaemon dengan `ProgramArguments` yang sama; state file di `~/Library/Application Support/libsys-kiosk/state.json`.

Catatan platform: perintah `lock` menyesuaikan desktop environment. Di Linux unit memakai `loginctl lock-session` (butuh sesi logind aktif), `restart`/`shutdown` memakai `systemctl` (butuh izin/hak akses yang sesuai), dan `logoff` memakai `gnome-session-quit`. Sesuaikan di `COMMANDS` (dan konfigurasi polkit/sudoers bila perlu) bila desktop environment berbeda; `unlock` hanya dicatat dan dibuka manual di OS. Idle detection memakai `xprintidle` (Linux, paket `xprintidle` harus terpasang), `ioreg` (macOS), atau `GetLastInputInfo` (Windows); bila tidak tersedia, deteksi idle dilewati tanpa error.
