from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.audit import log_action
from core.decorators import staff_permission_required

from .forms import EbookForm, NetworkForm
from .models import AllowedNetwork, EbookAsset


@staff_permission_required("digital.view_ebookasset")
def staff_ebook_list(request):
    return render(
        request,
        "staff/ebook_list.html",
        {"ebooks": EbookAsset.objects.all().order_by("title", "id")},
    )


@staff_permission_required("digital.add_ebookasset")
def staff_ebook_create(request):
    form = EbookForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        asset = form.save(commit=False)
        asset.uploaded_by = request.user
        asset.access_scope = EbookAsset.AccessScope.IN_LIBRARY_ONLY
        asset.allow_download = False
        asset.save()
        log_action(actor=request.user, action="ebook.create", entity=asset)
        messages.success(request, "E-book berhasil ditambahkan.")
        return redirect("staff_ebook_list")
    return render(
        request, "staff/ebook_form.html", {"form": form, "is_create": True}
    )


@staff_permission_required("digital.change_ebookasset")
def staff_ebook_edit(request, pk: int):
    asset = get_object_or_404(EbookAsset, pk=pk)
    old_name = asset.file.name if asset.file else ""
    old_storage = asset.file.storage if asset.file else None
    form = EbookForm(request.POST or None, request.FILES or None, instance=asset)
    if request.method == "POST" and form.is_valid():
        asset = form.save(commit=False)
        asset.access_scope = EbookAsset.AccessScope.IN_LIBRARY_ONLY
        asset.allow_download = False
        asset.save()
        if old_name and old_storage and asset.file.name != old_name:
            try:
                old_storage.delete(old_name)
            except OSError:
                pass
        log_action(
            actor=request.user,
            action="ebook.update",
            entity=asset,
            metadata={"changed": form.changed_data},
        )
        messages.success(request, "E-book berhasil diperbarui.")
        return redirect("staff_ebook_list")
    return render(
        request, "staff/ebook_form.html", {"form": form, "is_create": False, "asset": asset}
    )


@staff_permission_required("digital.delete_ebookasset")
@require_POST
def staff_ebook_delete(request, pk: int):
    asset = get_object_or_404(EbookAsset, pk=pk)
    log_action(
        actor=request.user,
        action="ebook.delete",
        entity=asset,
        metadata={"title": asset.title},
    )
    if asset.file:
        asset.file.delete(save=False)
    asset.delete()
    messages.success(request, "E-book berhasil dihapus.")
    return redirect("staff_ebook_list")


@staff_permission_required("digital.view_allowednetwork")
def staff_network_list(request):
    return render(
        request,
        "staff/network_list.html",
        {"networks": AllowedNetwork.objects.all().order_by("cidr")},
    )


@staff_permission_required("digital.add_allowednetwork")
def staff_network_create(request):
    form = NetworkForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        network = form.save()
        log_action(
            actor=request.user,
            action="network.create",
            entity=network,
            metadata={"label": network.label, "cidr": network.cidr},
        )
        messages.success(request, "Jaringan berhasil ditambahkan.")
        return redirect("staff_network_list")
    return render(request, "staff/network_form.html", {"form": form})


@staff_permission_required("digital.delete_allowednetwork")
@require_POST
def staff_network_delete(request, pk: int):
    network = get_object_or_404(AllowedNetwork, pk=pk)
    log_action(
        actor=request.user,
        action="network.delete",
        entity=network,
        metadata={"label": network.label, "cidr": network.cidr},
    )
    network.delete()
    messages.success(request, "Jaringan berhasil dihapus.")
    return redirect("staff_network_list")


import os
from urllib.parse import quote

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.urls import reverse

from .access import client_ip, is_in_library_network, patron_is_eligible
from .epub import EpubError, extract_epub_text

STREAM_TOKEN_SALT = "ebook-stream"
STREAM_TOKEN_MAX_AGE = 300


def ebook_list(request):
    ebooks = EbookAsset.objects.filter(is_published=True).order_by("title", "id")
    return render(request, "ebook/list.html", {"ebooks": ebooks})


def ebook_detail(request, pk: int):
    asset = get_object_or_404(EbookAsset, pk=pk, is_published=True)
    return render(request, "ebook/detail.html", {"asset": asset})


@login_required
def ebook_read(request, pk: int):
    patron = getattr(request.user, "patron", None)
    if patron is None:
        raise PermissionDenied
    asset = get_object_or_404(EbookAsset, pk=pk, is_published=True)
    if not is_in_library_network(client_ip(request)):
        return render(
            request,
            "ebook/viewer.html",
            {
                "asset": asset,
                "patron": patron,
                "error": "E-book hanya dapat diakses dari komputer di dalam perpustakaan.",
                "stream_url": None,
                "chapters": [],
            },
            status=403,
        )
    if not patron_is_eligible(patron):
        return render(
            request,
            "ebook/viewer.html",
            {
                "asset": asset,
                "patron": patron,
                "error": "Keanggotaan tidak aktif atau masa berlaku sudah habis.",
                "stream_url": None,
                "chapters": [],
            },
            status=403,
        )
    context = {
        "asset": asset,
        "patron": patron,
        "error": None,
        "stream_url": None,
        "chapters": [],
    }
    if asset.format == EbookAsset.Format.PDF:
        token = signing.dumps(
            {"ebook_id": asset.pk, "user_id": request.user.pk},
            salt=STREAM_TOKEN_SALT,
        )
        context["stream_url"] = f"{reverse('ebook_stream', args=[asset.pk])}?token={quote(token)}"
    else:
        try:
            with asset.file.open("rb") as file_obj:
                context["chapters"] = extract_epub_text(file_obj)
        except (EpubError, OSError):
            context["error"] = "Berkas e-book tidak dapat dibaca."
    return render(request, "ebook/viewer.html", context)


def ebook_stream(request, pk: int):
    token = request.GET.get("token", "")
    try:
        payload = signing.loads(
            token, salt=STREAM_TOKEN_SALT, max_age=STREAM_TOKEN_MAX_AGE
        )
    except (signing.BadSignature, signing.SignatureExpired):
        return HttpResponseForbidden("Tautan e-book tidak valid atau kedaluwarsa.")
    if not isinstance(payload, dict) or payload.get("ebook_id") != pk:
        return HttpResponseForbidden("Tautan e-book tidak valid.")
    if not request.user.is_authenticated or request.user.pk != payload.get("user_id"):
        return HttpResponseForbidden("Tautan e-book bukan untuk akun ini.")
    patron = getattr(request.user, "patron", None)
    if patron is None:
        return HttpResponseForbidden("Hanya anggota yang dapat membaca e-book.")
    if not patron_is_eligible(patron):
        return HttpResponseForbidden("Keanggotaan tidak aktif atau masa berlaku sudah habis.")
    if not is_in_library_network(client_ip(request)):
        return HttpResponseForbidden(
            "E-book hanya dapat diakses dari komputer di dalam perpustakaan."
        )
    asset = EbookAsset.objects.filter(pk=pk, is_published=True).first()
    if asset is None:
        return HttpResponseForbidden("E-book tidak tersedia.")
    if not asset.file:
        raise Http404
    content_type = (
        "application/pdf"
        if asset.format == EbookAsset.Format.PDF
        else "application/epub+zip"
    )
    try:
        file_handle = asset.file.open("rb")
    except FileNotFoundError as exc:
        raise Http404 from exc
    filename = os.path.basename(asset.file.name)
    response = FileResponse(
        file_handle,
        content_type=content_type,
        as_attachment=False,
        filename=filename,
    )
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Frame-Options"] = "SAMEORIGIN"
    response["Content-Security-Policy"] = "frame-ancestors 'self'"
    return response
