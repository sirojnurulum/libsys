# Form modul ILL: form pengajuan permintaan dan form penerimaan (tanggal jatuh tempo).
from django import forms
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from patrons.models import Patron

from .models import IllRequest


class IllRequestForm(forms.ModelForm):
    # Form pengajuan permintaan ILL oleh staf.
    patron = forms.ModelChoiceField(
        queryset=Patron.objects.none(),
        label=_("Anggota"),
        empty_label=_("— Pilih anggota —"),
    )

    class Meta:
        model = IllRequest
        fields = ["patron", "title", "author", "isbn", "lender_name", "notes"]
        labels = {
            "title": _("Judul"),
            "author": _("Penulis"),
            "isbn": _("ISBN"),
            "lender_name": _("Perpustakaan penyedia"),
            "notes": _("Catatan"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Pilihan anggota hanya anggota aktif; validasi lanjutan (kedaluwarsa/restriksi) di service.
        # Pastikan field bertipe ModelChoiceField sebelum mengatur queryset.
        patron_field = self.fields["patron"]
        assert isinstance(patron_field, forms.ModelChoiceField)
        patron_field.queryset = Patron.objects.filter(is_active=True).order_by(
            "member_no", "id"
        )
        # Pesan validasi Bahasa Indonesia.
        self.fields["patron"].error_messages.update(
            {
                "required": _("Anggota wajib dipilih."),
                "invalid_choice": _("Anggota tidak valid."),
            }
        )
        self.fields["title"].error_messages.update(
            {"required": _("Judul permintaan ILL wajib diisi.")}
        )
        # Pasang data-testid pada tiap widget agar mudah diuji otomatis.
        testids = {
            "patron": "ill-patron-select",
            "title": "ill-title-input",
            "author": "ill-author-input",
            "isbn": "ill-isbn-input",
            "lender_name": "ill-lender-input",
            "notes": "ill-notes-input",
        }
        for name, testid in testids.items():
            self.fields[name].widget.attrs["data-testid"] = testid

    def clean_title(self):
        # Judul wajib berisi teks (bukan hanya spasi).
        title = (self.cleaned_data.get("title") or "").strip()
        if not title:
            raise ValidationError(_("Judul permintaan ILL wajib diisi."))
        return title


class IllReceiveForm(forms.Form):
    # Form penerimaan koleksi ILL: tanggal jatuh tempo wajib diisi.
    due_date = forms.DateField(
        label=_("Tanggal jatuh tempo"),
        error_messages={
            "required": _("Tanggal jatuh tempo wajib diisi."),
            "invalid": _("Tanggal jatuh tempo tidak valid."),
        },
        widget=forms.DateInput(
            attrs={"type": "date", "data-testid": "ill-due-date-input"}
        ),
    )
