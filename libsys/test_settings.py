# Settings khusus testing: menimpa env agar aman/cepat sebelum memuat settings utama.
import os  # Untuk mengatur environment variable.

# Aktifkan DEBUG sebelum settings utama dibaca (hanya jika belum di-set).
os.environ.setdefault("DEBUG", "1")
# Set secret key dummy yang cukup panjang (64 karakter) untuk validasi saat DEBUG=0.
os.environ.setdefault("SECRET_KEY", "x" * 64)

# Impor semua pengaturan utama setelah env disiapkan; tanda * mewarisi seluruh konfigurasi.
from .settings import *
