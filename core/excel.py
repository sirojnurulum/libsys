FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_excel_cell(value):
    """Prevent spreadsheet formula injection for user-controlled strings."""
    if isinstance(value, str) and value.startswith(FORMULA_PREFIXES):
        return "'" + value
    return value
