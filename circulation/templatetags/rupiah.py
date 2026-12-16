from django import template

register = template.Library()


@register.filter
def rupiah(cents) -> str:
    try:
        amount = int(cents) // 100
    except (TypeError, ValueError):
        amount = 0
    return f"Rp {amount:,}".replace(",", ".")
