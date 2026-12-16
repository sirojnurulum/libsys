from datetime import date, timedelta

from .models import LoanPolicy


def calculate_due_date(checkout_date: date, loan_days: int, holidays: set[date]) -> date:
    # Hitung tanggal jatuh tempo (due date) mulai dari tanggal pinjam.
    # Aturan: hanya hari yang BUKAN hari libur (holidays) yang dihitung sebagai hari pinjam.
    if loan_days < 1:
        # Lama pinjam harus minimal 1 hari
        raise ValueError("loan_days must be at least 1")
    current = checkout_date  # posisi tanggal saat ini, mulai dari tanggal pinjam
    remaining = loan_days  # sisa hari pinjam yang harus dilewati
    while remaining > 0:
        current += timedelta(days=1)  # maju satu hari kalender
        if current not in holidays:
            # Hanya hari biasa yang mengurangi sisa hari; hari libur dilewati tanpa dihitung
            remaining -= 1
    return current


def compute_late_fine(due_date: date, returned_date: date, policy: LoanPolicy) -> int:
    # Hitung denda keterlambatan (dalam satuan sen) berdasarkan kebijakan pinjam.
    # 1) Jumlah hari terlambat = selisih hari kembali - jatuh tempo, minimal 0
    days = max(0, (returned_date - due_date).days)
    # 2) Kurangi masa tenggang (grace days); sisa hari yang benar-benar kena denda, minimal 0
    chargeable = max(0, days - policy.fine_grace_days)
    # 3) Rumus dasar: hari kena denda * denda/hari * pengali (multiplier)
    raw = chargeable * policy.fine_per_day_cents * policy.fine_multiplier
    # 4) Batas maksimal denda: bila cap > 0 maka denda dibatasi cap, jika cap 0 berarti tanpa batas
    cap = policy.fine_cap_cents
    return min(cap, raw) if cap > 0 else raw
