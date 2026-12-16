from django.contrib.auth.views import LoginView
from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse

from .decorators import staff_required


def healthz(request):
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        return JsonResponse({"status": "error"}, status=503)
    return JsonResponse({"status": "ok"})


class StaffLoginView(LoginView):
    template_name = "registration/login.html"

    def get_default_redirect_url(self):
        return reverse("staff_home")


@staff_required
def staff_home(request):
    return render(request, "staff/home.html")
