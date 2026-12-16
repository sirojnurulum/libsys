# Model data inti: mencatat jejak audit setiap aksi penting pengguna.
from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    """Catatan audit: siapa melakukan apa terhadap entitas mana dan kapan."""
    # Atribut tampilan sementara untuk template (diisi dari metadata saat render).
    metadata_json: str
    # Pelaku aksi; nullable dan SET_NULL agar log tetap ada meski user dihapus.
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL
    )
    # Nama aksi yang dilakukan (mis. "create", "checkout").
    action = models.CharField(max_length=100)
    # Jenis entitas target, format "app_label.model_name".
    entity_type = models.CharField(max_length=100)
    # ID entitas target disimpan sebagai string agar fleksibel untuk berbagai tipe PK.
    entity_id = models.CharField(max_length=64)
    # Data tambahan bebas dalam bentuk JSON, default objek kosong.
    metadata = models.JSONField(default=dict)
    # Waktu log dibuat, otomatis terisi saat insert.
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        # Representasi teks ringkas: "<action> <entity_type>#<entity_id>".
        return f"{self.action} {self.entity_type}#{self.entity_id}"
