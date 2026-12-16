# Route tambahan core: halaman lihat audit log untuk staf berizin.
from django.urls import path

from core.views import staff_audit_log

urlpatterns = [
    path("staf/audit-log/", staff_audit_log, name="staff_audit_log"),
]
