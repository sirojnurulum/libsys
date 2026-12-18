# Form modul serials: langganan terbitan berkala dan penambahan terbitan.
from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from catalog.models import BibliographicRecord

from .models import SerialIssue, SerialSubscription


class SerialSubscriptionForm(forms.ModelForm):
    # Form tambah/ubah langganan terbitan berkala.
    class Meta:
        model = SerialSubscription
        fields = [
            "bib",
            "vendor_name",
            "issn",
            "frequency",
            "start_date",
            "end_date",
            "claim_after_days",
            "is_active",
            "notes",
        ]
        labels = {
            "bib": _("Bibliografi"),
            "vendor_name": _("Vendor"),
            "issn": "ISSN",
            "frequency": _("Frekuensi"),
            "start_date": _("Tanggal mulai"),
            "end_date": _("Tanggal akhir"),
            "claim_after_days": _("Batas klaim (hari)"),
            "is_active": _("Aktif"),
            "notes": _("Catatan"),
        }
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pilihan bibliografi diurutkan berdasarkan judul agar mudah dicari.
        # Pastikan field bertipe ModelChoiceField sebelum mengatur queryset/empty_label.
        bib_field = self.fields["bib"]
        assert isinstance(bib_field, forms.ModelChoiceField)
        bib_field.queryset = BibliographicRecord.objects.order_by("title", "id")
        bib_field.empty_label = _("— Pilih bibliografi —")
        self.fields["end_date"].required = False
        if not self.instance.pk:
            # Default tanggal mulai = hari ini (waktu lokal) untuk data baru.
            self.fields["start_date"].initial = timezone.localdate()
        # Pesan validasi Bahasa Indonesia untuk field penting.
        self.fields["bib"].error_messages.update(
            {
                "required": _("Bibliografi wajib dipilih."),
                "invalid_choice": _("Bibliografi tidak valid."),
            }
        )
        self.fields["frequency"].error_messages.update(
            {
                "required": _("Frekuensi wajib dipilih."),
                "invalid_choice": _("Frekuensi tidak valid."),
            }
        )
        self.fields["start_date"].error_messages.update(
            {
                "required": _("Tanggal mulai wajib diisi."),
                "invalid": _("Tanggal mulai tidak valid."),
            }
        )
        self.fields["end_date"].error_messages.update({"invalid": _("Tanggal akhir tidak valid.")})
        self.fields["claim_after_days"].error_messages.update(
            {
                "required": _("Batas klaim wajib diisi."),
                "invalid": _("Batas klaim harus berupa angka."),
                "min_value": _("Batas klaim tidak boleh negatif."),
            }
        )
        # Pasang data-testid pada tiap widget agar mudah diuji otomatis.
        testids = {
            "bib": "serial-subscription-bib-select",
            "vendor_name": "serial-subscription-vendor-input",
            "issn": "serial-subscription-issn-input",
            "frequency": "serial-subscription-frequency-select",
            "start_date": "serial-subscription-start-date-input",
            "end_date": "serial-subscription-end-date-input",
            "claim_after_days": "serial-subscription-claim-days-input",
            "is_active": "serial-subscription-active-checkbox",
            "notes": "serial-subscription-notes-input",
        }
        for name, testid in testids.items():
            self.fields[name].widget.attrs["data-testid"] = testid

    def clean_vendor_name(self):
        # Rapikan spasi nama vendor.
        return (self.cleaned_data.get("vendor_name") or "").strip()

    def clean_issn(self):
        # Rapikan spasi ISSN.
        return (self.cleaned_data.get("issn") or "").strip()

    def clean(self):
        cleaned_data = super().clean() or {}
        start_date = cleaned_data.get("start_date")
        end_date = cleaned_data.get("end_date")
        # Tanggal akhir bila diisi tidak boleh mendahului tanggal mulai.
        if start_date and end_date and end_date < start_date:
            self.add_error("end_date", _("Tanggal akhir tidak boleh sebelum tanggal mulai."))
        return cleaned_data


class SerialIssueForm(forms.ModelForm):
    # Form tambah satu terbitan pada langganan.
    class Meta:
        model = SerialIssue
        fields = ["volume", "issue_number", "expected_date", "notes"]
        labels = {
            "volume": _("Volume"),
            "issue_number": _("Nomor terbitan"),
            "expected_date": _("Tanggal perkiraan"),
            "notes": _("Catatan"),
        }
        widgets = {
            "expected_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pesan validasi Bahasa Indonesia.
        self.fields["expected_date"].error_messages.update(
            {
                "required": _("Tanggal perkiraan wajib diisi."),
                "invalid": _("Tanggal perkiraan tidak valid."),
            }
        )
        # Pasang data-testid pada tiap widget.
        testids = {
            "volume": "serial-issue-volume-input",
            "issue_number": "serial-issue-number-input",
            "expected_date": "serial-issue-expected-date-input",
            "notes": "serial-issue-notes-input",
        }
        for name, testid in testids.items():
            self.fields[name].widget.attrs["data-testid"] = testid

    def clean(self):
        cleaned_data = super().clean() or {}
        volume = (cleaned_data.get("volume") or "").strip()
        issue_number = (cleaned_data.get("issue_number") or "").strip()
        # Kedua field dinormalkan agar duplikat tidak lolos karena spasi.
        cleaned_data["volume"] = volume
        cleaned_data["issue_number"] = issue_number
        if not volume and not issue_number:
            raise ValidationError(_("Volume atau nomor terbitan wajib diisi."))
        return cleaned_data
