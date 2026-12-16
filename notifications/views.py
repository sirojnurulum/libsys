from django.shortcuts import render

from core.decorators import staff_permission_required

from .models import NotificationLog


@staff_permission_required("patrons.view_patron")
def notification_log(request):
    logs = NotificationLog.objects.order_by("-created_at", "-id")[:100]
    return render(request, "staff/notifications.html", {"logs": logs})
