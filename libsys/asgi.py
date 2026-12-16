# Titik masuk ASGI untuk menjalankan aplikasi Django di server ASGI (async, mis. uvicorn/daphne).
import os  # Untuk mengatur environment variable.

from django.core.asgi import get_asgi_application  # Factory aplikasi ASGI Django.

# Tentukan modul settings default bila belum di-set di environment.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "libsys.settings")
# Buat objek aplikasi ASGI yang dipanggil server.
application = get_asgi_application()
