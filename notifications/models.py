from django.db import models


class NotificationLog(models.Model):
    class Kind(models.TextChoices):
        DUE_SOON = "due_soon", "Pengingat jatuh tempo"
        OVERDUE = "overdue", "Terlambat"
        HOLD_READY = "hold_ready", "Reservasi siap diambil"

    class Status(models.TextChoices):
        PENDING = "pending", "Menunggu"
        SENT = "sent", "Terkirim"
        FAILED = "failed", "Gagal"

    kind = models.CharField(max_length=20, choices=Kind.choices)
    recipient = models.EmailField()
    dedupe_key = models.CharField(max_length=150, unique=True)
    subject = models.CharField(max_length=255)
    body = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    error = models.TextField(blank=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.kind} {self.recipient} {self.status}"
