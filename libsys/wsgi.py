# Titik masuk WSGI untuk menjalankan aplikasi Django di server WSGI (mis. gunicorn).
import os  # Untuk mengatur environment variable.

from django.core.wsgi import get_wsgi_application  # Factory aplikasi WSGI Django.

# Tentukan modul settings default bila belum di-set di environment.
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "libsys.settings")
# Buat objek aplikasi WSGI yang dipanggil server.
application = get_wsgi_application()
