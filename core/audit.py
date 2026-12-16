# Helper untuk menulis entri audit log secara konsisten.
from django.db import models

from .models import AuditLog


def log_action(*, actor, action: str, entity: models.Model, metadata: dict | None = None) -> AuditLog:
    """Buat satu baris AuditLog untuk aksi tertentu pada sebuah model instance."""
    # Buat record audit; semua argumen wajib dipass lewat keyword (tanda *).
    return AuditLog.objects.create(
        actor=actor,  # User pelaku aksi (boleh None).
        action=action,  # Nama aksi.
        # Tipe entitas diambil dari metadata model: "<app_label>.<model_name>".
        entity_type=f"{entity._meta.app_label}.{entity._meta.model_name}",
        # ID entitas dikonversi ke string.
        entity_id=str(entity.pk),
        # Metadata opsional; jika None diganti dict kosong.
        metadata=metadata or {},
    )
