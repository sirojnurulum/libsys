# Service domain modul course reserve: kelola mata kuliah dan eksemplar cadangan.
from django.db import IntegrityError, transaction

from catalog.models import Item
from core.audit import log_action

from .models import Course, CourseReserve


class ReserveError(Exception):
    # Error domain cadangan mata kuliah; membawa kode (code) yang dipetakan ke pesan view.
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


# Batas lama pinjam cadangan (hari) yang diizinkan.
MIN_LOAN_DAYS = 1
MAX_LOAN_DAYS = 30


def _clean_text(value) -> str:
    # Rapikan teks input (None -> string kosong, spasi tepi dibuang).
    return (value or "").strip() if isinstance(value, str) else (value or "")


def create_course(
    *,
    code: str,
    name: str,
    instructor: str = "",
    department: str = "",
    semester: str = "",
    is_active: bool = True,
    actor=None,
) -> Course:
    # Buat mata kuliah baru dengan validasi kode/nama wajib dan kode unik.
    code = _clean_text(code)
    name = _clean_text(name)
    if not code:
        raise ReserveError("code_required")
    if not name:
        raise ReserveError("name_required")
    # Cek duplikasi lebih dulu agar pesan error konsisten (termasuk saat dipanggil di luar form).
    if Course.objects.filter(code=code).exists():
        raise ReserveError("duplicate_code")
    try:
        with transaction.atomic():
            course = Course.objects.create(
                code=code,
                name=name,
                instructor=_clean_text(instructor),
                department=_clean_text(department),
                semester=_clean_text(semester),
                is_active=bool(is_active),
            )
            # Audit log pembuatan mata kuliah.
            log_action(
                actor=actor,
                action="course.create",
                entity=course,
                metadata={"code": course.code, "name": course.name},
            )
            return course
    except IntegrityError:
        # Tangani balapan (race) unique constraint kode.
        raise ReserveError("duplicate_code") from None


def update_course(
    course_id: int,
    *,
    code: str,
    name: str,
    instructor: str = "",
    department: str = "",
    semester: str = "",
    is_active: bool = True,
    actor=None,
) -> Course:
    # Ubah data mata kuliah; kode tetap harus unik di antara mata kuliah lain.
    code = _clean_text(code)
    name = _clean_text(name)
    if not code:
        raise ReserveError("code_required")
    if not name:
        raise ReserveError("name_required")
    try:
        with transaction.atomic():
            course = Course.objects.select_for_update().filter(pk=course_id).first()
            if course is None:
                raise ReserveError("course_not_found")
            if Course.objects.filter(code=code).exclude(pk=course.pk).exists():
                raise ReserveError("duplicate_code")
            course.code = code
            course.name = name
            course.instructor = _clean_text(instructor)
            course.department = _clean_text(department)
            course.semester = _clean_text(semester)
            course.is_active = bool(is_active)
            course.save()
            # Audit log perubahan mata kuliah.
            log_action(
                actor=actor,
                action="course.update",
                entity=course,
                metadata={"code": course.code, "name": course.name},
            )
            return course
    except IntegrityError:
        # Tangani balapan (race) unique constraint kode.
        raise ReserveError("duplicate_code") from None


def add_reserve_item(course_id, item_id, loan_days=2, actor=None) -> CourseReserve:
    # Tambahkan satu eksemplar fisik ke daftar cadangan mata kuliah.
    # Validasi lama pinjam 1..30 hari.
    if not isinstance(loan_days, int) or isinstance(loan_days, bool) or not (
        MIN_LOAN_DAYS <= loan_days <= MAX_LOAN_DAYS
    ):
        raise ReserveError("invalid_loan_days")
    try:
        with transaction.atomic():
            # Kunci baris mata kuliah agar pengecekan duplikat konsisten.
            course = Course.objects.select_for_update().filter(pk=course_id).first()
            if course is None:
                raise ReserveError("course_not_found")
            item = Item.objects.filter(pk=item_id).first()
            if item is None:
                raise ReserveError("reserve_item_not_found")
            # Satu eksemplar hanya boleh tercadang sekali per mata kuliah.
            if CourseReserve.objects.filter(course=course, item=item).exists():
                raise ReserveError("already_reserved")
            reserve = CourseReserve.objects.create(
                course=course,
                item=item,
                loan_days=loan_days,
                added_by=actor,
            )
            # Audit log penambahan eksemplar cadangan.
            log_action(
                actor=actor,
                action="reserve.add",
                entity=reserve,
                metadata={
                    "reserve_id": reserve.pk,
                    "course_id": course.pk,
                    "item_id": item.pk,
                    "loan_days": reserve.loan_days,
                },
            )
            return reserve
    except IntegrityError:
        # Balapan unique constraint (course, item) -> anggap sudah terdaftar.
        raise ReserveError("already_reserved") from None


def remove_reserve_item(reserve_id, actor=None) -> None:
    # Hapus satu entri cadangan eksemplar dari mata kuliah beserta audit log-nya.
    with transaction.atomic():
        reserve = (
            CourseReserve.objects.select_for_update()
            .select_related("course", "item")
            .filter(pk=reserve_id)
            .first()
        )
        if reserve is None:
            raise ReserveError("reserve_not_found")
        # Audit log dicatat sebelum baris dihapus agar entitas & metadata tetap valid.
        log_action(
            actor=actor,
            action="reserve.remove",
            entity=reserve,
            metadata={
                "reserve_id": reserve.pk,
                "course_id": reserve.course_id,
                "item_id": reserve.item_id,
            },
        )
        reserve.delete()


def active_reserve_for_item(item, now=None) -> CourseReserve | None:
    # Cari entri course reserve aktif untuk eksemplar (mata kuliah & entri sama-sama aktif).
    # Bila ada beberapa mata kuliah aktif, pilih loan_days terkecil (paling ketat).
    # Parameter now disediakan untuk kompatibilitas pemanggil; aturan aktif memakai flag is_active.
    item_id = getattr(item, "pk", item)
    if item_id is None:
        return None
    return (
        CourseReserve.objects.select_related("course")
        .filter(item_id=item_id, is_active=True, course__is_active=True)
        .order_by("loan_days", "id")
        .first()
    )
