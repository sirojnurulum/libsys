from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone


class KioskPolicy(models.Model):
    class BrowsingMode(models.TextChoices):
        GENERAL = "general", "Browsing umum"
        RESTRICTED = "restricted", "Akses terbatas"

    name = models.CharField(max_length=50, unique=True, default="default")
    default_session_minutes = models.PositiveSmallIntegerField(default=60)
    idle_timeout_minutes = models.PositiveSmallIntegerField(default=15)
    max_daily_minutes_per_patron = models.PositiveIntegerField(default=180)
    allow_guest = models.BooleanField(default=True)
    browsing_mode = models.CharField(
        max_length=20, choices=BrowsingMode.choices, default=BrowsingMode.GENERAL
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.name


class Workstation(models.Model):
    class Status(models.TextChoices):
        ONLINE = "online", "Online"
        OFFLINE = "offline", "Offline"
        IN_SESSION = "in_session", "Sedang digunakan"
        LOCKED = "locked", "Terkunci"
        ERROR = "error", "Error"

    name = models.CharField(max_length=100)
    code = models.CharField(max_length=50, unique=True)
    location = models.CharField(max_length=100, blank=True)
    agent_token_hash = models.CharField(max_length=64, blank=True)
    is_active = models.BooleanField(default=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OFFLINE)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    agent_version = models.CharField(max_length=32, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["location", "name", "id"]

    @property
    def is_online(self) -> bool:
        if self.last_seen_at is None:
            return False
        return timezone.now() - self.last_seen_at <= timedelta(seconds=120)

    def __str__(self):
        return f"{self.code} — {self.name}"


class KioskSession(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Aktif"
        ENDED = "ended", "Selesai"
        EXPIRED = "expired", "Kedaluwarsa"
        CANCELLED = "cancelled", "Dibatalkan"

    workstation = models.ForeignKey(
        Workstation, related_name="sessions", on_delete=models.PROTECT
    )
    patron = models.ForeignKey(
        "patrons.Patron", null=True, blank=True, related_name="kiosk_sessions", on_delete=models.SET_NULL
    )
    guest_name = models.CharField(max_length=100, blank=True)
    started_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.ACTIVE)
    extended_minutes = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-started_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["workstation"],
                condition=models.Q(status="active"),
                name="one_active_session_per_workstation",
            )
        ]

    @property
    def is_active(self) -> bool:
        return self.status == self.Status.ACTIVE and self.ended_at is None

    @property
    def label(self) -> str:
        if self.patron_id is not None:
            return self.patron.full_name
        return self.guest_name or "Tamu"

    def __str__(self):
        return f"{self.workstation.code} / {self.label}"


class AgentCommand(models.Model):
    class Command(models.TextChoices):
        LOCK = "lock", "Kunci layar"
        UNLOCK = "unlock", "Buka kunci"
        RESTART = "restart", "Restart"
        LOGOFF = "logoff", "Logoff"
        SHUTDOWN = "shutdown", "Shutdown"

    class Status(models.TextChoices):
        PENDING = "pending", "Menunggu"
        DELIVERED = "delivered", "Terkirim"
        COMPLETED = "completed", "Selesai"
        FAILED = "failed", "Gagal"

    workstation = models.ForeignKey(
        Workstation, related_name="commands", on_delete=models.CASCADE
    )
    command = models.CharField(max_length=20, choices=Command.choices)
    payload = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    result = models.TextField(blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="issued_kiosk_commands",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    delivered_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["created_at", "id"]

    def __str__(self):
        return f"{self.workstation.code}: {self.command} ({self.status})"
