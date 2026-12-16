# Form modul serials: langganan terbitan berkala dan penambahan terbitan.
from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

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
            "bib": "Bibliografi",
            "vendor_name": "Vendor",
            "issn": "ISSN",
            "frequency": "Frekuensi",
            "start_date": "Tanggal mulai",
            "end_date": "Tanggal akhir",
            "claim_after_days": "Batas klaim (hari)",
            "is_active": "Aktif",
            "notes": "Catatan",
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
        bib_field.empty_label = "— Pilih bibliografi —"
        self.fields["end_date"].required = False
        if not self.instance.pk:
            # Default tanggal mulai = hari ini (waktu lokal) untuk data baru.
            self.fields["start_date"].initial = timezone.localdate()
        # Pesan validasi Bahasa Indonesia untuk field penting.
        self.fields["bib"].error_messages.update(
            {
                "required": "Bibliografi wajib dipilih.",
                "invalid_choice": "Bibliografi tidak valid.",
            }
        )
        self.fields["frequency"].error_messages.update(
            {
                "required": "Frekuensi wajib dipilih.",
                "invalid_choice": "Frekuensi tidak valid.",
            }
        )
        self.fields["start_date"].error_messages.update(
            {
                "required": "Tanggal mulai wajib diisi.",
                "invalid": "Tanggal mulai tidak valid.",
            }
        )
        self.fields["end_date"].error_messages.update({"invalid": "Tanggal akhir tidak valid."})
        self.fields["claim_after_days"].error_messages.update(
            {
                "required": "Batas klaim wajib diisi.",
                "invalid": "Batas klaim harus berupa angka.",
                "min_value": "Batas klaim tidak boleh negatif.",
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
            self.add_error("end_date", "Tanggal akhir tidak boleh sebelum tanggal mulai.")
        return cleaned_data


class SerialIssueForm(forms.ModelForm):
    # Form tambah satu terbitan pada langganan.
    class Meta:
        model = SerialIssue
        fields = ["volume", "issue_number", "expected_date", "notes"]
        labels = {
            "volume": "Volume",
            "issue_number": "Nomor terbitan",
            "expected_date": "Tanggal perkiraan",
            "notes": "Catatan",
        }
        widgets = {
            "expected_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pesan validasi Bahasa Indonesia.
        self.fields["expected_date"].error_messages.update(
            {
                "required": "Tanggal perkiraan wajib diisi.",
                "invalid": "Tanggal perkiraan tidak valid.",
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
            raise ValidationError("Volume atau nomor terbitan wajib diisi.")
        return cleaned_data
