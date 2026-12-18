"""Server TCP SIP2 self-check berbasis socketserver (stdlib).

Setiap koneksi TCP punya state autentikasi sendiri (hasil pesan Login 93). Pesan dipisah
dengan karakter CR (``\\r``). Server memakai thread per koneksi agar banyak terminal
self-check bisa terlayani bersamaan.
"""

from __future__ import annotations

import logging
import socketserver

from django.utils.translation import gettext as _

from .protocol import (
    MALFORMED_MESSAGE,
    MAX_MESSAGE_SIZE,
    MESSAGE_DELIMITER,
    build_error_response,
    handle_message,
)

logger = logging.getLogger(__name__)


class SIP2RequestHandler(socketserver.StreamRequestHandler):
    # Handler per koneksi: baca pesan hingga CR, proses, balas dengan CR, batasi ukuran buffer.
    timeout = 30  # Detik; batas waktu idle koneksi agar thread tidak menggantung selamanya.

    def _send(self, response: str) -> None:
        # Kirim satu respons SIP2; pastikan selalu diakhiri tepat satu karakter CR.
        body = response.rstrip(MESSAGE_DELIMITER) + MESSAGE_DELIMITER
        try:
            self.wfile.write(body.encode("utf-8"))
            self.wfile.flush()
        except OSError:
            # Koneksi klien putus saat menulis -> abaikan, loop baca akan berhenti.
            logger.debug("Gagal mengirim respons SIP2; koneksi kemungkinan sudah ditutup.")

    def handle(self) -> None:
        authenticated = False
        buffer = ""
        try:
            self.connection.settimeout(getattr(self.server, "timeout", self.timeout))
            while True:
                try:
                    chunk = self.connection.recv(1024)
                except (TimeoutError, OSError):
                    break
                if not chunk:
                    break
                buffer += chunk.decode("utf-8", errors="replace")
                # Proses semua pesan lengkap yang dipisahkan karakter CR.
                while MESSAGE_DELIMITER in buffer:
                    raw, buffer = buffer.split(MESSAGE_DELIMITER, 1)
                    if len(raw) > MAX_MESSAGE_SIZE:
                        self._send(build_error_response(_("Pesan terlalu panjang.")))
                        continue
                    response, authenticated = handle_message(
                        raw, authenticated=authenticated
                    )
                    self._send(response)
                # Buffer tanpa CR yang melebihi batas -> anggap pesan rusak, kosongkan buffer.
                if len(buffer) > MAX_MESSAGE_SIZE:
                    buffer = ""
                    self._send(build_error_response(MALFORMED_MESSAGE))
        finally:
            # Tutup koneksi database thread ini agar tidak bocor antar koneksi TCP.
            try:
                from django.db import connections

                connections.close_all()
            except Exception:  # pragma: no cover - penutupan koneksi bersifat best-effort
                logger.debug("Gagal menutup koneksi database thread SIP2.", exc_info=True)


class SIP2Server(socketserver.ThreadingTCPServer):
    # Server TCP multi-thread untuk protokol SIP2.
    allow_reuse_address = True  # Izinkan bind ulang port yang baru ditutup.
    daemon_threads = True  # Thread handler ikut berhenti saat proses selesai.
    timeout = 30  # Batas idle per koneksi (detik); dipakai handler untuk settimeout socket.


def serve(host: str = "127.0.0.1", port: int = 6001) -> None:
    # Jalankan server SIP2 (blocking hingga dihentikan Ctrl+C).
    with SIP2Server((host, port), SIP2RequestHandler) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            logger.info("Server SIP2 dihentikan.")
