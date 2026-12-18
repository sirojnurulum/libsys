from typing import TYPE_CHECKING

from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import RelatedManager

from catalog.models import BibliographicRecord, Item
from patrons.models import Patron


class LoanPolicy(models.Model):
    # Aturan pinjam per kombinasi kategori anggota (patron_category) dan jenis koleksi (item_type).
    # Menentukan lama pinjam, perpanjangan, batas jumlah pinjam, serta pengaturan denda & blokir.
    patron_category = models.CharField(max_length=20, choices=Patron.Category.choices)
    item_type = models.CharField(max_length=20, choices=Item.Type.choices)
    loan_days = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])  # lama pinjam (hari kerja, libur dilewati)
    renewal_days = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])  # lama perpanjangan (hari)
    max_items = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])  # batas maksimal pinjaman aktif per anggota
    max_renewals = models.PositiveSmallIntegerField(default=0)  # batas maksimal perpanjangan per pinjaman
    fine_per_day_cents = models.PositiveIntegerField(default=0)  # denda per hari (satuan sen)
    fine_multiplier = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])  # pengali denda
    fine_grace_days = models.PositiveSmallIntegerField(default=0)  # masa tenggang (hari) sebelum denda dihitung
    fine_cap_cents = models.PositiveIntegerField(default=0)  # batas maksimal denda (sen); 0 = tanpa batas
    block_fine_threshold_cents = models.PositiveIntegerField(default=0)  # ambang total tunggakan denda yang memblokir pinjam (sen); 0 = nonaktif
    block_overdue_count = models.PositiveSmallIntegerField(default=0)  # ambang jumlah pinjaman terlambat yang memblokir; 0 = nonaktif
    replacement_price_cents = models.PositiveIntegerField(default=0)  # biaya pengganti default koleksi hilang (sen)
    block_renew_on_hold = models.BooleanField(default=True)  # apakah perpanjangan diblokir saat ada reservasi anggota lain
    created_at = models.DateTimeField(auto_now_add=True)  # waktu data dibuat (otomatis)
    updated_at = models.DateTimeField(auto_now=True)  # waktu data terakhir diubah (otomatis)

    class Meta:
        constraints = [
            # Satu kebijakan hanya untuk satu pasangan (kategori anggota, jenis koleksi)
            models.UniqueConstraint(
                fields=["patron_category", "item_type"],
                name="unique_policy_by_category_and_type",
            )
        ]
        # Permission khusus untuk mengubah pengaturan denda
        permissions = [("can_adjust_fines", "Can adjust fine settings")]

    if TYPE_CHECKING:
        def get_patron_category_display(self) -> str: ...
        def get_item_type_display(self) -> str: ...

    def __str__(self):
        return f"{self.get_patron_category_display()} / {self.get_item_type_display()}"


class Holiday(models.Model):
    date = models.DateField(unique=True)  # tanggal libur (unik) yang dilewati saat menghitung jatuh tempo
    name = models.CharField(max_length=120)  # nama hari libur

    def __str__(self):
        return f"{self.date} — {self.name}"


class Loan(models.Model):
    # Kolom FK yang dibuat Django untuk relasi item dan patron.
    item_id: int
    patron_id: int | None
    # Relasi balik dari model Fine (related_name="fines").
    fines: "RelatedManager[Fine]"

    # Transaksi peminjaman satu eksemplar oleh satu anggota.
    item = models.ForeignKey(Item, related_name="loans", on_delete=models.PROTECT)  # eksemplar yang dipinjam; tidak boleh dihapus jika ada riwayat pinjam
    patron = models.ForeignKey(
        Patron, null=True, blank=True, related_name="loans", on_delete=models.SET_NULL
    )  # anggota peminjam; bisa NULL setelah anonimisasi privasi; jika anggota dihapus -> NULL
    checked_out_at = models.DateTimeField()  # waktu pinjam
    due_at = models.DateField()  # tanggal jatuh tempo (hanya tanggal)
    returned_at = models.DateTimeField(null=True, blank=True)  # waktu kembali; NULL berarti pinjaman masih terbuka
    renewal_count = models.PositiveSmallIntegerField(default=0)  # jumlah perpanjangan yang sudah dilakukan
    checkout_idempotency_key = models.CharField(max_length=64, unique=True, null=True, blank=True)  # kunci idempotensi transaksi pinjam (unik untuk mencegah dobel input)
    return_idempotency_key = models.CharField(max_length=64, unique=True, null=True, blank=True)  # kunci idempotensi transaksi kembali (unik, sama perannya)
    created_at = models.DateTimeField(auto_now_add=True)  # waktu data dibuat
    updated_at = models.DateTimeField(auto_now=True)  # waktu data terakhir diubah

    class Meta:
        constraints = [
            # Satu eksemplar hanya boleh punya satu pinjaman terbuka (returned_at IS NULL)
            models.UniqueConstraint(
                fields=["item"],
                condition=Q(returned_at__isnull=True),
                name="one_open_loan_per_item",
            )
        ]

    @property
    def is_open(self) -> bool:
        # Pinjaman dianggap terbuka bila belum dikembalikan
        return self.returned_at is None

    def __str__(self):
        return f"Loan {self.pk} ({self.item_id})"


class Hold(models.Model):
    # Kolom FK yang dibuat Django untuk relasi bib, patron, dan pickup_item.
    bib_id: int
    patron_id: int
    pickup_item_id: int | None

    # Reservasi (hold) anggota atas sebuah judul (bib) agar mendapat giliran saat eksemplar tersedia.
    class Status(models.TextChoices):
        PENDING = "pending", _("Menunggu")  # menunggu eksemplar tersedia
        READY = "ready", _("Siap diambil")  # eksemplar sudah dititipkan di rak hold untuk anggota ini
        FULFILLED = "fulfilled", _("Terpenuhi")  # sudah diambil/dipinjam (terhubung ke loan)
        CANCELLED = "cancelled", _("Dibatalkan")  # dibatalkan
        EXPIRED = "expired", _("Kedaluwarsa")  # hangus karena tidak diambil hingga expires_at

    bib = models.ForeignKey(BibliographicRecord, related_name="holds", on_delete=models.CASCADE)  # judul yang direservasi; ikut terhapus bila judul dihapus
    patron = models.ForeignKey(Patron, related_name="holds", on_delete=models.CASCADE)  # anggota yang mereservasi
    pickup_item = models.ForeignKey(
        Item, null=True, blank=True, related_name="pickup_holds", on_delete=models.SET_NULL
    )  # eksemplar yang disiapkan untuk diambil; NULL jika belum/tidak ada
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)  # status reservasi
    position = models.PositiveIntegerField()  # urutan antrean reservasi pada judul tersebut
    expires_at = models.DateField(null=True, blank=True)  # batas tanggal pengambilan saat status READY
    fulfilled_loan = models.OneToOneField(
        Loan, null=True, blank=True, on_delete=models.SET_NULL, related_name="fulfilled_hold"
    )  # pinjaman hasil pemenuhan reservasi ini; NULL jika belum terpenuhi
    created_at = models.DateTimeField(auto_now_add=True)  # waktu reservasi dibuat
    updated_at = models.DateTimeField(auto_now=True)  # waktu terakhir diubah

    def __str__(self):
        return f"Hold {self.pk} {self.bib_id} {self.patron_id}"


class Fine(models.Model):
    # Kolom FK yang dibuat Django untuk relasi patron dan loan.
    patron_id: int
    loan_id: int | None

    # Denda yang dibebankan ke anggota (bisa terkait pinjaman tertentu atau manual).
    class Reason(models.TextChoices):
        LATE = "late", _("Terlambat")  # denda keterlambatan pengembalian
        LOST = "lost", _("Hilang")  # denda koleksi hilang
        DAMAGED = "damaged", _("Rusak")  # denda koleksi rusak
        MANUAL = "manual", "Manual"  # denda yang dibebankan manual

    patron = models.ForeignKey(Patron, related_name="fines", on_delete=models.CASCADE)  # anggota yang didenda
    loan = models.ForeignKey(Loan, null=True, blank=True, related_name="fines", on_delete=models.SET_NULL)  # pinjaman terkait (opsional)
    reason = models.CharField(max_length=20, choices=Reason.choices)  # alasan denda
    amount_cents = models.PositiveIntegerField()  # nominal denda (satuan sen)
    assessed_at = models.DateTimeField()  # waktu denda ditetapkan
    paid_at = models.DateTimeField(null=True, blank=True)  # waktu pelunasan; NULL berarti belum lunas
    created_at = models.DateTimeField(auto_now_add=True)  # waktu data dibuat
    updated_at = models.DateTimeField(auto_now=True)  # waktu terakhir diubah

    @property
    def outstanding_cents(self) -> int:
        # Sisa denda yang belum dibayar: 0 jika sudah lunas, selain itu sebesar nominal denda
        return 0 if self.paid_at else self.amount_cents

    if TYPE_CHECKING:
        def get_reason_display(self) -> str: ...

    def __str__(self):
        return f"Fine {self.pk} {self.amount_cents}"


class Payment(models.Model):
    # Catatan pembayaran pelunasan sebuah denda (relasi satu-ke-satu dengan Fine).
    fine = models.OneToOneField(Fine, related_name="payment", on_delete=models.PROTECT)  # denda yang dibayar; satu denda satu pembayaran
    amount_cents = models.PositiveIntegerField()  # nominal yang dibayarkan (sen)
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )  # petugas yang menerima pembayaran; NULL jika user dihapus
    created_at = models.DateTimeField(auto_now_add=True)  # waktu pembayaran dicatat
