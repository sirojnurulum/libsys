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

## Perilaku

- Heartbeat berkala ke `/api/kiosk/heartbeat/` (default tiap 10 detik).
- Menjalankan perintah staf: `lock`, `unlock`, `restart`, `logoff`, `shutdown`, lalu ack ke server.
- Menyimpan batas waktu sesi secara lokal; jika server tidak terjangkau dan waktu habis, agen menjalankan `logoff` sekali dan mengunci mode kiosk lokal.
- Ack yang gagal diulang pada tick berikutnya tanpa mengeksekusi ulang perintah.

## Service

- **Linux (systemd)**: buat unit `libsys-kiosk.service` dengan `ExecStart=/usr/bin/python3 -m kiosk_agent.agent ...`, `Restart=always`.
- **Windows**: jalankan lewat Task Scheduler saat startup atau wrapper service (mis. NSSM) dengan argumen yang sama.

Catatan: perintah `lock`/`logoff` memakai perintah bawaan OS; sesuaikan di `COMMANDS` bila desktop environment berbeda.
