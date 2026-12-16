from django import template

# Registrasi library template tag agar bisa dipakai di template via {% load rupiah %}
register = template.Library()


@register.filter
def rupiah(cents) -> str:
    # Filter template: ubah nilai dalam satuan sen (cents) menjadi teks rupiah, mis. 150000 -> "Rp 1.500".
    try:
        amount = int(cents) // 100  # bagi 100 untuk mengubah sen menjadi rupiah bulat
    except (TypeError, ValueError):
        # Nilai tidak bisa dikonversi (None/teks) -> fallback ke 0 agar template tidak error
        amount = 0
    # Format ribuan dengan koma lalu ganti koma menjadi titik (format Indonesia)
    return f"Rp {amount:,}".replace(",", ".")
