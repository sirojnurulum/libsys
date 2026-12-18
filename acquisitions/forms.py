# Form modul akuisisi: vendor, pesanan pembelian, dan baris pesanan.
from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.translation import gettext_lazy as _

from .models import PurchaseOrder, Vendor


class VendorForm(forms.ModelForm):
    # Form tambah/ubah data vendor.
    class Meta:
        model = Vendor
        fields = ["name", "contact_person", "email", "phone", "address", "is_active"]
        labels = {
            "name": _("Nama vendor"),
            "contact_person": _("Narahubung"),
            "email": _("Email"),
            "phone": _("Telepon"),
            "address": _("Alamat"),
            "is_active": _("Aktif"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pesan validasi Bahasa Indonesia untuk field wajib.
        self.fields["name"].error_messages.update(
            {"required": _("Nama vendor wajib diisi.")}
        )
        # Pasang data-testid pada tiap widget agar mudah diuji otomatis.
        testids = {
            "name": "acquisition-vendor-name-input",
            "contact_person": "acquisition-vendor-contact-person-input",
            "email": "acquisition-vendor-email-input",
            "phone": "acquisition-vendor-phone-input",
            "address": "acquisition-vendor-address-input",
            "is_active": "acquisition-vendor-active-checkbox",
        }
        for name, testid in testids.items():
            self.fields[name].widget.attrs["data-testid"] = testid

    def clean_name(self):
        # Nama vendor wajib berisi teks (bukan hanya spasi).
        name = (self.cleaned_data.get("name") or "").strip()
        if not name:
            raise ValidationError(_("Nama vendor wajib diisi."))
        return name


class PurchaseOrderForm(forms.ModelForm):
    # Form buat/ubah pesanan pembelian (status draf).
    class Meta:
        model = PurchaseOrder
        fields = ["vendor", "number", "order_date", "expected_date", "notes"]
        labels = {
            "vendor": _("Vendor"),
            "number": _("Nomor pesanan"),
            "order_date": _("Tanggal pesan"),
            "expected_date": _("Perkiraan tiba"),
            "notes": _("Catatan"),
        }
        widgets = {
            "order_date": forms.DateInput(attrs={"type": "date"}),
            "expected_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Vendor boleh kosong di form lalu divalidasi sebagai error wajib pilih.
        # Pastikan field bertipe ModelChoiceField sebelum mengatur queryset/empty_label.
        vendor_field = self.fields["vendor"]
        assert isinstance(vendor_field, forms.ModelChoiceField)
        vendor_field.queryset = Vendor.objects.order_by("name", "id")
        vendor_field.empty_label = _("— Pilih vendor —")
        self.fields["order_date"].required = False
        self.fields["expected_date"].required = False
        if not self.instance.pk:
            # Default tanggal pesan = hari ini (waktu lokal).
            self.fields["order_date"].initial = timezone.localdate()
        # Pesan validasi Bahasa Indonesia.
        self.fields["vendor"].error_messages.update(
            {"required": _("Vendor wajib dipilih."), "invalid_choice": _("Vendor tidak valid.")}
        )
        self.fields["number"].error_messages.update(
            {"required": _("Nomor pesanan wajib diisi.")}
        )
        # Pasang data-testid pada tiap widget.
        testids = {
            "vendor": "acquisition-po-vendor-select",
            "number": "acquisition-po-number-input",
            "order_date": "acquisition-po-order-date-input",
            "expected_date": "acquisition-po-expected-date-input",
            "notes": "acquisition-po-notes-input",
        }
        for name, testid in testids.items():
            self.fields[name].widget.attrs["data-testid"] = testid

    def clean_number(self):
        # Rapikan spasi dan tolak nomor kosong/duplikat.
        number = (self.cleaned_data.get("number") or "").strip()
        if not number:
            raise ValidationError(_("Nomor pesanan wajib diisi."))
        qs = PurchaseOrder.objects.filter(number=number)
        if self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise ValidationError(_("Nomor pesanan sudah dipakai."))
        return number

    def clean_order_date(self):
        # Tanggal pesan kosong -> pakai tanggal lokal hari ini.
        return self.cleaned_data.get("order_date") or timezone.localdate()


class PurchaseOrderLineForm(forms.Form):
    # Form tambah satu baris judul ke pesanan pembelian.
    title = forms.CharField(label=_("Judul"), max_length=255)
    isbn = forms.CharField(label=_("ISBN"), max_length=32, required=False)
    quantity = forms.IntegerField(label=_("Jumlah"), min_value=1)
    unit_price_rupiah = forms.IntegerField(label=_("Harga satuan (Rp)"), min_value=0)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pesan validasi Bahasa Indonesia.
        self.fields["title"].error_messages.update(
            {"required": _("Judul baris pesanan wajib diisi.")}
        )
        self.fields["quantity"].error_messages.update(
            {
                "required": _("Jumlah wajib diisi."),
                "invalid": _("Jumlah harus berupa angka."),
                "min_value": _("Jumlah harus minimal 1."),
            }
        )
        self.fields["unit_price_rupiah"].error_messages.update(
            {
                "required": _("Harga satuan wajib diisi."),
                "invalid": _("Harga satuan harus berupa angka."),
                "min_value": _("Harga satuan tidak boleh negatif."),
            }
        )
        # Pasang data-testid pada tiap widget.
        testids = {
            "title": "acquisition-po-line-title-input",
            "isbn": "acquisition-po-line-isbn-input",
            "quantity": "acquisition-po-line-quantity-input",
            "unit_price_rupiah": "acquisition-po-line-unit-price-input",
        }
        for name, testid in testids.items():
            self.fields[name].widget.attrs["data-testid"] = testid

    def clean_title(self):
        # Judul wajib berisi teks (bukan hanya spasi).
        title = (self.cleaned_data.get("title") or "").strip()
        if not title:
            raise ValidationError(_("Judul baris pesanan wajib diisi."))
        return title
