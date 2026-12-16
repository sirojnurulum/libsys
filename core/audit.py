from django.db import models

from .models import AuditLog


def log_action(*, actor, action: str, entity: models.Model, metadata: dict | None = None) -> AuditLog:
    return AuditLog.objects.create(
        actor=actor,
        action=action,
        entity_type=f"{entity._meta.app_label}.{entity._meta.model_name}",
        entity_id=str(entity.pk),
        metadata=metadata or {},
    )
