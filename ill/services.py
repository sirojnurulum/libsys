# Layanan domain modul ILL: pembuatan permintaan, transisi status, dan audit.
from datetime import date, datetime

from django.db import transaction
from django.utils import timezone

from core.audit import log_action
from patrons.models import Patron

from .models import IllRequest


class IllError(Exception):
    # Error domain ILL; membawa kode (code) yang dipetakan ke pesan Indonesia di view.
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _resolve_now(now: datetime | None) -> datetime:
    # 'now' harus timezone-aware agar perbandingan tanggal konsisten; default waktu sekarang.
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    return now or timezone.now()


def _locked_request(request_id) -> IllRequest:
    # Kunci baris permintaan (SELECT ... FOR UPDATE) untuk mencegah perubahan bersamaan.
    request = IllRequest.objects.select_for_update().filter(pk=request_id).first()
    if request is None:
        raise IllError("request_not_found")
    return request


def _resolve_due_date(due_date, today: date) -> date:
    # Normalisasi due_date: wajib tanggal valid dan tidak sebelum tanggal lokal diterima.
    if isinstance(due_date, str):
        try:
            due_date = date.fromisoformat(due_date)
        except ValueError:
            raise IllError("invalid_due_date") from None
    if not isinstance(due_date, date) or isinstance(due_date, datetime):
        raise IllError("invalid_due_date")
    if due_date < today:
        raise IllError("invalid_due_date")
    return due_date


def create_request(
    *,
    patron_id,
    title: str,
    author: str = "",
    isbn: str = "",
    lender_name: str = "",
    notes: str = "",
    actor,
    now: datetime | None = None,
) -> IllRequest:
    # Buat permintaan ILL baru berstatus requested beserta jejak audit ill.create.
    now = _resolve_now(now)
    today = timezone.localdate(now)
    clean_title = (title or "").strip()
    with transaction.atomic():
        # Lock baris anggota agar status keanggotaan konsisten saat validasi.
        patron = Patron.objects.select_for_update().filter(pk=patron_id).first()
        if patron is None:
            raise IllError("patron_not_found")
        if not clean_title:
            raise IllError("invalid_title")
        # Anggota harus aktif, belum kedaluwarsa, dan tidak terkena restriksi aktif.
        if not patron.is_active:
            raise IllError("patron_inactive")
        if patron.membership_expires_at < today:
            raise IllError("patron_expired")
        if patron.has_active_restriction(today):
            raise IllError("patron_restricted")
        request = IllRequest.objects.create(
            patron=patron,
            title=clean_title,
            author=(author or "").strip(),
            isbn=(isbn or "").strip(),
            lender_name=(lender_name or "").strip(),
            status=IllRequest.Status.REQUESTED,
            requested_at=now,
            notes=notes or "",
            created_by=actor,
        )
        log_action(
            actor=actor,
            action="ill.create",
            entity=request,
            metadata={"patron_id": patron.pk, "title": request.title},
        )
    return request


def mark_shipped(request_id, actor, now: datetime | None = None) -> IllRequest:
    # Transisi requested -> shipped; isi shipped_at dan catat audit ill.ship.
    now = _resolve_now(now)
    with transaction.atomic():
        request = _locked_request(request_id)
        if request.status != IllRequest.Status.REQUESTED:
            raise IllError("invalid_status")
        previous_status = request.status
        request.status = IllRequest.Status.SHIPPED
        request.shipped_at = now
        request.save(update_fields=["status", "shipped_at", "updated_at"])
        log_action(
            actor=actor,
            action="ill.ship",
            entity=request,
            metadata={"previous_status": previous_status},
        )
    return request


def mark_received(
    request_id, actor, due_date, now: datetime | None = None
) -> IllRequest:
    # Transisi shipped -> received; isi received_at & due_date dan catat audit ill.receive.
    now = _resolve_now(now)
    today = timezone.localdate(now)
    with transaction.atomic():
        request = _locked_request(request_id)
        if request.status != IllRequest.Status.SHIPPED:
            raise IllError("invalid_status")
        clean_due_date = _resolve_due_date(due_date, today)
        request.status = IllRequest.Status.RECEIVED
        request.received_at = now
        request.due_date = clean_due_date
        request.save(update_fields=["status", "received_at", "due_date", "updated_at"])
        log_action(
            actor=actor,
            action="ill.receive",
            entity=request,
            metadata={"due_date": clean_due_date.isoformat()},
        )
    return request


def mark_returned(request_id, actor, now: datetime | None = None) -> IllRequest:
    # Transisi received -> returned; isi returned_at dan catat audit ill.return.
    now = _resolve_now(now)
    with transaction.atomic():
        request = _locked_request(request_id)
        if request.status != IllRequest.Status.RECEIVED:
            raise IllError("invalid_status")
        request.status = IllRequest.Status.RETURNED
        request.returned_at = now
        request.save(update_fields=["status", "returned_at", "updated_at"])
        log_action(actor=actor, action="ill.return", entity=request)
    return request


def cancel_request(request_id, actor, now: datetime | None = None) -> IllRequest:
    # Transisi requested/shipped -> cancelled; catat audit ill.cancel.
    _resolve_now(now)
    with transaction.atomic():
        request = _locked_request(request_id)
        if request.status not in (
            IllRequest.Status.REQUESTED,
            IllRequest.Status.SHIPPED,
        ):
            raise IllError("invalid_status")
        previous_status = request.status
        request.status = IllRequest.Status.CANCELLED
        request.save(update_fields=["status", "updated_at"])
        log_action(
            actor=actor,
            action="ill.cancel",
            entity=request,
            metadata={"previous_status": previous_status},
        )
    return request
