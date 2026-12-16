from django.conf import settings
from django.db import models
from django.db.models import Q


class Patron(models.Model):
    class Category(models.TextChoices):
        GENERAL = "general", "Umum"
        STUDENT = "student", "Pelajar/Mahasiswa"
        TEACHER = "teacher", "Guru/Dosen"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="patron"
    )
    member_no = models.CharField(max_length=32, unique=True)
    full_name = models.CharField(max_length=255)
    email = models.EmailField()
    phone = models.CharField(max_length=32, blank=True)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.GENERAL)
    is_active = models.BooleanField(default=True)
    membership_expires_at = models.DateField()
    history_retention_opt_in = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        permissions = [
            ("can_export_patrons", "Can export patron data"),
        ]

    def __str__(self):
        return f"{self.member_no} — {self.full_name}"

    def has_active_restriction(self, on) -> bool:
        return self.restrictions.filter(revoked_at__isnull=True).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gte=on)
        ).exists()


class PatronRestriction(models.Model):
    patron = models.ForeignKey(Patron, related_name="restrictions", on_delete=models.CASCADE)
    reason = models.TextField()
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="created_restrictions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateField(null=True, blank=True)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="revoked_restrictions",
    )
    revoked_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Restriction {self.pk} for {self.patron.member_no}"
