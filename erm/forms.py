# Form modul ERM: sumber daya elektronik dan data penggunaan bulanan.
from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from .models import ErmResource, EUsageRecord


class ErmResourceForm(forms.ModelForm):
    # Form tambah/ubah sumber daya elektronik (eHoldings).
    # Field URL akses eksplisit dengan assume_scheme https agar tidak memicu peringatan Django 6.
    access_url = forms.URLField(label=_("URL akses"), required=False, assume_scheme="https", widget=forms.URLInput())
    class Meta:
        model = ErmResource
        fields = [
            "title",
            "provider",
            "resource_type",
            "identifier",
            "access_url",
            "coverage_start_year",
            "coverage_end_year",
            "license_name",
            "license_start_date",
            "license_end_date",
            "license_status",
            "annual_cost_cents",
            "notes",
            "is_active",
        ]
        labels = {
            "title": _("Judul"),
            "provider": _("Penyedia"),
            "resource_type": _("Jenis sumber daya"),
            "identifier": _("Identifier (ISSN/ISBN/URL)"),
            "access_url": _("URL akses"),
            "coverage_start_year": _("Tahun mulai cakupan"),
            "coverage_end_year": _("Tahun akhir cakupan"),
            "license_name": _("Nama lisensi"),
            "license_start_date": _("Tanggal mulai lisensi"),
            "license_end_date": _("Tanggal akhir lisensi"),
            "license_status": _("Status lisensi"),
            "annual_cost_cents": _("Biaya tahunan (sen)"),
            "notes": _("Catatan"),
            "is_active": _("Aktif"),
        }
        widgets = {
            "license_start_date": forms.DateInput(attrs={"type": "date"}),
            "license_end_date": forms.DateInput(attrs={"type": "date"}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pesan validasi Bahasa Indonesia untuk field penting.
        self.fields["title"].error_messages.update({"required": _("Judul sumber daya wajib diisi.")})
        self.fields["resource_type"].error_messages.update(
            {
                "required": _("Jenis sumber daya wajib dipilih."),
                "invalid_choice": _("Jenis sumber daya tidak valid."),
            }
        )
        self.fields["license_status"].error_messages.update(
            {
                "required": _("Status lisensi wajib dipilih."),
                "invalid_choice": _("Status lisensi tidak valid."),
            }
        )
        self.fields["access_url"].error_messages.update(
            {"invalid": _("URL akses harus berupa URL yang valid.")}
        )
        for name in ("coverage_start_year", "coverage_end_year"):
            self.fields[name].error_messages.update(
                {
                    "invalid": _("Tahun cakupan harus berupa angka."),
                    "min_value": _("Tahun cakupan tidak boleh negatif."),
                }
            )
        self.fields["annual_cost_cents"].error_messages.update(
            {
                "required": _("Biaya tahunan wajib diisi."),
                "invalid": _("Biaya tahunan harus berupa angka."),
                "min_value": _("Biaya tahunan tidak boleh negatif."),
            }
        )
        self.fields["license_start_date"].error_messages.update(
            {"invalid": _("Tanggal mulai lisensi tidak valid.")}
        )
        self.fields["license_end_date"].error_messages.update(
            {"invalid": _("Tanggal akhir lisensi tidak valid.")}
        )
        # Pasang data-testid pada tiap widget agar mudah diuji otomatis.
        testids = {
            "title": "erm-title-input",
            "provider": "erm-provider-input",
            "resource_type": "erm-resource-type-select",
            "identifier": "erm-identifier-input",
            "access_url": "erm-access-url-input",
            "coverage_start_year": "erm-coverage-start-input",
            "coverage_end_year": "erm-coverage-end-input",
            "license_name": "erm-license-name-input",
            "license_start_date": "erm-license-start-date-input",
            "license_end_date": "erm-license-end-date-input",
            "license_status": "erm-license-status-select",
            "annual_cost_cents": "erm-annual-cost-input",
            "notes": "erm-notes-input",
            "is_active": "erm-active-checkbox",
        }
        for name, testid in testids.items():
            self.fields[name].widget.attrs["data-testid"] = testid

    def clean_title(self):
        # Judul wajib berisi teks (bukan hanya spasi).
        title = (self.cleaned_data.get("title") or "").strip()
        if not title:
            raise ValidationError(_("Judul sumber daya wajib diisi."))
        return title

    def clean_provider(self):
        # Rapikan spasi nama penyedia.
        return (self.cleaned_data.get("provider") or "").strip()

    def clean_identifier(self):
        # Rapikan spasi identifier (ISSN/ISBN/URL).
        return (self.cleaned_data.get("identifier") or "").strip()

    def clean_license_name(self):
        # Rapikan spasi nama lisensi.
        return (self.cleaned_data.get("license_name") or "").strip()

    def clean(self):
        cleaned_data = super().clean() or {}
        # Validasi urutan tahun cakupan bila keduanya diisi.
        start_year = cleaned_data.get("coverage_start_year")
        end_year = cleaned_data.get("coverage_end_year")
        if start_year is not None and end_year is not None and end_year < start_year:
            self.add_error(
                "coverage_end_year",
                _("Tahun akhir cakupan tidak boleh sebelum tahun mulai."),
            )
        # Validasi urutan tanggal lisensi bila keduanya diisi.
        start_date = cleaned_data.get("license_start_date")
        end_date = cleaned_data.get("license_end_date")
        if start_date and end_date and end_date < start_date:
            self.add_error(
                "license_end_date",
                _("Tanggal akhir lisensi tidak boleh sebelum tanggal mulai."),
            )
        return cleaned_data


class UsageRecordForm(forms.Form):
    # Form tambah/ubah satu baris data penggunaan untuk sebuah sumber daya.
    year = forms.IntegerField(label=_("Tahun"), min_value=2000)
    month = forms.IntegerField(label=_("Bulan"), min_value=1, max_value=12)
    metric = forms.ChoiceField(label=_("Metrik"), choices=EUsageRecord.Metric.choices)
    value = forms.IntegerField(label=_("Nilai"), min_value=0)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pesan validasi Bahasa Indonesia untuk setiap field.
        self.fields["year"].error_messages.update(
            {
                "required": _("Tahun wajib diisi."),
                "invalid": _("Tahun harus berupa angka."),
                "min_value": _("Tahun minimal 2000."),
            }
        )
        self.fields["month"].error_messages.update(
            {
                "required": _("Bulan wajib diisi."),
                "invalid": _("Bulan harus berupa angka."),
                "min_value": _("Bulan harus antara 1 dan 12."),
                "max_value": _("Bulan harus antara 1 dan 12."),
            }
        )
        self.fields["metric"].error_messages.update(
            {
                "required": _("Metrik wajib dipilih."),
                "invalid_choice": _("Metrik tidak valid."),
            }
        )
        self.fields["value"].error_messages.update(
            {
                "required": _("Nilai wajib diisi."),
                "invalid": _("Nilai harus berupa angka."),
                "min_value": _("Nilai tidak boleh negatif."),
            }
        )
        # Pasang data-testid pada tiap widget agar mudah diuji otomatis.
        testids = {
            "year": "erm-usage-year-input",
            "month": "erm-usage-month-input",
            "metric": "erm-usage-metric-select",
            "value": "erm-usage-value-input",
        }
        for name, testid in testids.items():
            self.fields[name].widget.attrs["data-testid"] = testid
