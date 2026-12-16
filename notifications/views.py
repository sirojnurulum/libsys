# Import render untuk menampilkan template.
from django.shortcuts import render

# Import decorator permission staff.
from core.decorators import staff_permission_required

# Import model log notifikasi.
from .models import NotificationLog


# Halaman staff menampilkan 100 log notifikasi terbaru.
@staff_permission_required("patrons.view_patron")
def notification_log(request):
    # Query log terbaru (urut created_at menurun, lalu id) maksimal 100 baris.
    logs = NotificationLog.objects.order_by("-created_at", "-id")[:100]
    # Render template daftar notifikasi.
    return render(request, "staff/notifications.html", {"logs": logs})
