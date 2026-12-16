from django.core.management.base import BaseCommand

from sip2.server import serve


class Command(BaseCommand):
    # Perintah manajemen untuk menjalankan server SIP2 self-check (TCP).
    help = "Jalankan server SIP2 self-check (TCP) untuk sirkulasi mandiri."

    def add_arguments(self, parser):
        # Alamat host untuk listen; default hanya localhost.
        parser.add_argument(
            "--host", default="127.0.0.1", help="Alamat host untuk listen (default 127.0.0.1)."
        )
        # Port TCP untuk listen; default 6001.
        parser.add_argument(
            "--port", type=int, default=6001, help="Port TCP untuk listen (default 6001)."
        )
        # Mode cek: hanya validasi argumen/konfigurasi lalu keluar tanpa menjalankan loop server.
        parser.add_argument(
            "--check",
            action="store_true",
            help="Hanya cek konfigurasi lalu keluar tanpa menjalankan server.",
        )

    def handle(self, *args, **options):
        host = options["host"]
        port = options["port"]
        if options["check"]:
            # Mode cek untuk verifikasi cepat tanpa memblokir proses.
            self.stdout.write(f"SIP2 server siap di {host}:{port}")
            return
        # Jalankan server blocking (berhenti dengan Ctrl+C).
        self.stdout.write(f"Menjalankan SIP2 server di {host}:{port} ...")
        serve(host=host, port=port)
