from django import forms
from django.utils.translation import gettext_lazy as _

from .models import Holiday, LoanPolicy


class FinePolicyForm(forms.ModelForm):
    # Form pengaturan kebijakan denda. Input nominal dalam RUPIAH, lalu dikonversi ke SEN saat simpan.
    fine_per_day_rupiah = forms.IntegerField(label=_("Denda per hari (Rp)"), min_value=0)
    fine_cap_rupiah = forms.IntegerField(label=_("Batas maksimal denda (Rp)"), min_value=0)
    block_fine_threshold_rupiah = forms.IntegerField(
        label=_("Ambang blokir denda (Rp)"), min_value=0
    )
    replacement_price_rupiah = forms.IntegerField(
        label=_("Biaya pengganti default (Rp)"), min_value=0
    )

    class Meta:
        model = LoanPolicy
        # Field model yang diedit langsung lewat form (field rupiah di atas ditangani manual)
        fields = [
            "patron_category",
            "item_type",
            "loan_days",
            "renewal_days",
            "max_items",
            "max_renewals",
            "fine_multiplier",
            "fine_grace_days",
            "block_overdue_count",
            "block_renew_on_hold",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        instance = self.instance
        if instance is not None and instance.pk is not None:
            # Saat edit data yang sudah ada: ubah nilai sen di model menjadi rupiah untuk ditampilkan di input
            self.fields["fine_per_day_rupiah"].initial = instance.fine_per_day_cents // 100
            self.fields["fine_cap_rupiah"].initial = instance.fine_cap_cents // 100
            self.fields["block_fine_threshold_rupiah"].initial = (
                instance.block_fine_threshold_cents // 100
            )
            self.fields["replacement_price_rupiah"].initial = (
                instance.replacement_price_cents // 100
            )
        # Pasang data-testid pada tiap widget agar mudah diuji otomatis (E2E)
        testids = {
            "fine_per_day_rupiah": "fine-daily-rate-input",
            "fine_multiplier": "fine-multiplier-input",
            "fine_grace_days": "fine-grace-input",
            "fine_cap_rupiah": "fine-cap-input",
            "block_fine_threshold_rupiah": "fine-threshold-input",
            "block_overdue_count": "fine-overdue-count-input",
            "replacement_price_rupiah": "fine-replacement-input",
            "patron_category": "fine-category-select",
            "item_type": "fine-item-type-select",
            "loan_days": "fine-loan-days-input",
            "renewal_days": "fine-renewal-days-input",
            "max_items": "fine-max-items-input",
            "max_renewals": "fine-max-renewals-input",
            "block_renew_on_hold": "fine-block-renew-hold-checkbox",
        }
        for name, testid in testids.items():
            self.fields[name].widget.attrs["data-testid"] = testid

    def clean(self):
        # Validasi lintas-field tambahan sebelum form dianggap valid
        cleaned = super().clean() or {}
        # Pengali denda minimal 1 agar denda tidak nol/negatif
        if cleaned.get("fine_multiplier") is not None and cleaned["fine_multiplier"] < 1:
            self.add_error("fine_multiplier", _("Pengali minimal 1."))
        # Lama pinjam minimal 1 hari
        if cleaned.get("loan_days") is not None and cleaned["loan_days"] < 1:
            self.add_error("loan_days", _("Lama pinjam minimal 1 hari."))
        # Batas jumlah pinjaman minimal 1
        if cleaned.get("max_items") is not None and cleaned["max_items"] < 1:
            self.add_error("max_items", _("Batas jumlah pinjaman minimal 1."))
        category = cleaned.get("patron_category")
        item_type = cleaned.get("item_type")
        if category and item_type:
            # Cek duplikasi kombinasi kategori + jenis koleksi (sesuai UniqueConstraint model)
            duplicate = LoanPolicy.objects.filter(patron_category=category, item_type=item_type)
            if self.instance.pk is not None:
                # Saat edit, abaikan record dirinya sendiri
                duplicate = duplicate.exclude(pk=self.instance.pk)
            if duplicate.exists():
                raise forms.ValidationError(
                    _("Kebijakan untuk kategori dan jenis koleksi ini sudah ada.")
                )
        return cleaned

    def save(self, commit=True):
        instance = super().save(commit=False)
        # Konversi input rupiah menjadi sen (x100) sebelum disimpan ke model
        instance.fine_per_day_cents = self.cleaned_data["fine_per_day_rupiah"] * 100
        instance.fine_cap_cents = self.cleaned_data["fine_cap_rupiah"] * 100
        instance.block_fine_threshold_cents = (
            self.cleaned_data["block_fine_threshold_rupiah"] * 100
        )
        instance.replacement_price_cents = self.cleaned_data["replacement_price_rupiah"] * 100
        if commit:
            instance.save()
            self.save_m2m()  # simpan relasi many-to-many bila ada
        return instance


class HolidayForm(forms.ModelForm):
    # Form tambah hari libur: tanggal (unik) dan nama hari libur dengan pesan validasi Indonesia.
    date = forms.DateField(
        label=_("Tanggal"),
        widget=forms.DateInput(attrs={"type": "date", "data-testid": "holiday-date-input"}),
        error_messages={
            "required": _("Tanggal libur wajib diisi."),
            "invalid": _("Format tanggal tidak valid."),
        },
    )
    name = forms.CharField(
        label=_("Nama hari libur"),
        max_length=120,
        widget=forms.TextInput(attrs={"data-testid": "holiday-name-input"}),
        error_messages={"required": _("Nama hari libur wajib diisi.")},
    )

    class Meta:
        model = Holiday
        fields = ["date", "name"]

    def clean_date(self):
        # Validasi keunikan tanggal libur dengan pesan Bahasa Indonesia (bukan pesan bawaan model)
        value = self.cleaned_data["date"]
        duplicate = Holiday.objects.filter(date=value)
        if self.instance.pk is not None:
            duplicate = duplicate.exclude(pk=self.instance.pk)
        if duplicate.exists():
            raise forms.ValidationError(_("Tanggal libur ini sudah ada."))
        return value
