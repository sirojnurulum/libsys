# Form modul course reserve: form mata kuliah dan form tambah eksemplar cadangan.
from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from .models import Course


class CourseForm(forms.ModelForm):
    # Form tambah/ubah data mata kuliah.
    class Meta:
        model = Course
        fields = ["code", "name", "instructor", "department", "semester", "is_active"]
        labels = {
            "code": _("Kode mata kuliah"),
            "name": _("Nama mata kuliah"),
            "instructor": _("Dosen pengampu"),
            "department": _("Program studi"),
            "semester": _("Semester"),
            "is_active": _("Aktif"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pesan validasi Bahasa Indonesia untuk field wajib.
        self.fields["code"].error_messages.update(
            {"required": _("Kode mata kuliah wajib diisi.")}
        )
        self.fields["name"].error_messages.update(
            {"required": _("Nama mata kuliah wajib diisi.")}
        )
        # Pasang data-testid pada tiap widget agar mudah diuji otomatis.
        testids = {
            "code": "reserve-course-code-input",
            "name": "reserve-course-name-input",
            "instructor": "reserve-course-instructor-input",
            "department": "reserve-course-department-input",
            "semester": "reserve-course-semester-input",
            "is_active": "reserve-course-active-checkbox",
        }
        for name, testid in testids.items():
            self.fields[name].widget.attrs["data-testid"] = testid

    def clean_code(self):
        # Kode wajib berisi teks (bukan hanya spasi).
        code = (self.cleaned_data.get("code") or "").strip()
        if not code:
            raise ValidationError(_("Kode mata kuliah wajib diisi."))
        return code

    def clean_name(self):
        # Nama mata kuliah wajib berisi teks (bukan hanya spasi).
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise ValidationError(_("Nama mata kuliah wajib diisi."))
        return name


class ReserveItemForm(forms.Form):
    # Form tambah eksemplar cadangan berdasarkan barcode + lama pinjam.
    item_barcode = forms.CharField(
        label=_("Barcode eksemplar"),
        max_length=64,
        error_messages={"required": _("Barcode eksemplar wajib diisi.")},
        widget=forms.TextInput(attrs={"data-testid": "reserve-item-barcode-input"}),
    )
    loan_days = forms.IntegerField(
        label=_("Lama pinjam (hari)"),
        min_value=1,
        max_value=30,
        initial=2,
        error_messages={
            "required": _("Lama pinjam wajib diisi."),
            "invalid": _("Lama pinjam harus berupa angka."),
            "min_value": _("Lama pinjam harus antara 1 dan 30 hari."),
            "max_value": _("Lama pinjam harus antara 1 dan 30 hari."),
        },
        widget=forms.NumberInput(attrs={"data-testid": "reserve-item-loan-days-input"}),
    )

    def clean_item_barcode(self):
        # Barcode eksemplar wajib berisi teks (bukan hanya spasi).
        barcode = (self.cleaned_data.get("item_barcode") or "").strip()
        if not barcode:
            raise ValidationError(_("Barcode eksemplar wajib diisi."))
        return barcode
