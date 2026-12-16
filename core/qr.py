# Helper pembuat QR code dalam format SVG.
import qrcode
from qrcode.image.svg import SvgPathImage


def svg_for(value: str) -> bytes:
    """Buat gambar QR code SVG (format bytes) dari sebuah string nilai."""
    # Konfigurasi QR: border 2 modul dan koreksi error level M.
    qr = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    # Masukkan data yang akan di-encode ke QR.
    qr.add_data(value)
    # Hitung ukuran/susun matriks QR secara otomatis mengikuti panjang data.
    qr.make(fit=True)
    # Render QR menjadi gambar SVG berbasis path.
    image = qr.make_image(image_factory=SvgPathImage)
    # Kembalikan isi SVG dalam bentuk bytes.
    return image.to_string()
