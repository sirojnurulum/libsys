from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from catalog.models import BibliographicRecord, Item
from patrons.models import Patron


class LoanPolicy(models.Model):
    patron_category = models.CharField(max_length=20, choices=Patron.Category.choices)
    item_type = models.CharField(max_length=20, choices=Item.Type.choices)
    loan_days = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    renewal_days = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    max_items = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    max_renewals = models.PositiveSmallIntegerField(default=0)
    fine_per_day_cents = models.PositiveIntegerField(default=0)
    fine_multiplier = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1)])
    fine_grace_days = models.PositiveSmallIntegerField(default=0)
    fine_cap_cents = models.PositiveIntegerField(default=0)
    block_fine_threshold_cents = models.PositiveIntegerField(default=0)
    block_overdue_count = models.PositiveSmallIntegerField(default=0)
    replacement_price_cents = models.PositiveIntegerField(default=0)
    block_renew_on_hold = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["patron_category", "item_type"],
                name="unique_policy_by_category_and_type",
            )
        ]
        permissions = [("can_adjust_fines", "Can adjust fine settings")]

    def __str__(self):
        return f"{self.get_patron_category_display()} / {self.get_item_type_display()}"


class Holiday(models.Model):
    date = models.DateField(unique=True)
    name = models.CharField(max_length=120)

    def __str__(self):
        return f"{self.date} — {self.name}"


class Loan(models.Model):
    item = models.ForeignKey(Item, related_name="loans", on_delete=models.PROTECT)
    patron = models.ForeignKey(
        Patron, null=True, blank=True, related_name="loans", on_delete=models.SET_NULL
    )
    checked_out_at = models.DateTimeField()
    due_at = models.DateField()
    returned_at = models.DateTimeField(null=True, blank=True)
    renewal_count = models.PositiveSmallIntegerField(default=0)
    checkout_idempotency_key = models.CharField(max_length=64, unique=True, null=True, blank=True)
    return_idempotency_key = models.CharField(max_length=64, unique=True, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["item"],
                condition=Q(returned_at__isnull=True),
                name="one_open_loan_per_item",
            )
        ]

    @property
    def is_open(self) -> bool:
        return self.returned_at is None

    def __str__(self):
        return f"Loan {self.pk} ({self.item_id})"


class Hold(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "Menunggu"
        READY = "ready", "Siap diambil"
        FULFILLED = "fulfilled", "Terpenuhi"
        CANCELLED = "cancelled", "Dibatalkan"
        EXPIRED = "expired", "Kedaluwarsa"

    bib = models.ForeignKey(BibliographicRecord, related_name="holds", on_delete=models.CASCADE)
    patron = models.ForeignKey(Patron, related_name="holds", on_delete=models.CASCADE)
    pickup_item = models.ForeignKey(
        Item, null=True, blank=True, related_name="pickup_holds", on_delete=models.SET_NULL
    )
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    position = models.PositiveIntegerField()
    expires_at = models.DateField(null=True, blank=True)
    fulfilled_loan = models.OneToOneField(
        Loan, null=True, blank=True, on_delete=models.SET_NULL, related_name="fulfilled_hold"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Hold {self.pk} {self.bib_id} {self.patron_id}"


class Fine(models.Model):
    class Reason(models.TextChoices):
        LATE = "late", "Terlambat"
        LOST = "lost", "Hilang"
        DAMAGED = "damaged", "Rusak"
        MANUAL = "manual", "Manual"

    patron = models.ForeignKey(Patron, related_name="fines", on_delete=models.CASCADE)
    loan = models.ForeignKey(Loan, null=True, blank=True, related_name="fines", on_delete=models.SET_NULL)
    reason = models.CharField(max_length=20, choices=Reason.choices)
    amount_cents = models.PositiveIntegerField()
    assessed_at = models.DateTimeField()
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def outstanding_cents(self) -> int:
        return 0 if self.paid_at else self.amount_cents

    def __str__(self):
        return f"Fine {self.pk} {self.amount_cents}"


class Payment(models.Model):
    fine = models.OneToOneField(Fine, related_name="payment", on_delete=models.PROTECT)
    amount_cents = models.PositiveIntegerField()
    received_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    created_at = models.DateTimeField(auto_now_add=True)
