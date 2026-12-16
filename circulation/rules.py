from datetime import date, timedelta

from .models import LoanPolicy


def calculate_due_date(checkout_date: date, loan_days: int, holidays: set[date]) -> date:
    if loan_days < 1:
        raise ValueError("loan_days must be at least 1")
    current = checkout_date
    remaining = loan_days
    while remaining > 0:
        current += timedelta(days=1)
        if current not in holidays:
            remaining -= 1
    return current


def compute_late_fine(due_date: date, returned_date: date, policy: LoanPolicy) -> int:
    days = max(0, (returned_date - due_date).days)
    chargeable = max(0, days - policy.fine_grace_days)
    raw = chargeable * policy.fine_per_day_cents * policy.fine_multiplier
    cap = policy.fine_cap_cents
    return min(cap, raw) if cap > 0 else raw
