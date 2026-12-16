# Helper keamanan sel Excel: mencegah formula injection dari string user.
# Karakter awal yang oleh Excel/LibreOffice dianggap sebagai awal formula.
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_excel_cell(value):
    """Prevent spreadsheet formula injection for user-controlled strings."""
    # Hanya string yang berawalan karakter formula yang perlu dinetralkan.
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        # Awali tanda kutip tunggal agar Excel memperlakukannya sebagai teks biasa.
        return "'" + value
    # Nilai lain dikembalikan apa adanya.
    return value
