import zipfile
from pathlib import Path

from django import forms
from django.conf import settings
from django.core.files.uploadedfile import UploadedFile
from django.utils.translation import gettext_lazy as _

from .models import AllowedNetwork, EbookAsset, EbookLicense


# Form unggah/edit EbookAsset; hanya field tertentu yang boleh diisi staf.
class EbookForm(forms.ModelForm):
    class Meta:
        model = EbookAsset
        # Field yang ditampilkan di form (access_scope/allow_download tidak termasuk).
        fields = [
            "title",
            "author",
            "publisher",
            "publication_year",
            "isbn",
            "description",
            "category",
            "format",
            "file",
            "is_published",
        ]
        # Tambahkan atribut data-testid untuk kebutuhan test otomatis.
        widgets = {
            "title": forms.TextInput(attrs={"data-testid": "ebook-title-input"}),
            "author": forms.TextInput(attrs={"data-testid": "ebook-author-input"}),
            "publisher": forms.TextInput(attrs={"data-testid": "ebook-publisher-input"}),
            "publication_year": forms.NumberInput(attrs={"data-testid": "ebook-year-input"}),
            "isbn": forms.TextInput(attrs={"data-testid": "ebook-isbn-input"}),
            "description": forms.Textarea(attrs={"data-testid": "ebook-description-input"}),
            "category": forms.Select(attrs={"data-testid": "ebook-category-select"}),
            "format": forms.Select(attrs={"data-testid": "ebook-format-select"}),
            "file": forms.ClearableFileInput(attrs={"data-testid": "ebook-file-input"}),
            "is_published": forms.CheckboxInput(attrs={"data-testid": "ebook-publish-checkbox"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # File wajib diunggah saat create, tapi opsional saat edit (sudah ada file lama).
        self.fields["file"].required = not bool(self.instance and self.instance.pk)

    # Validasi tambahan: konsistensi ekstensi, ukuran, dan header/magic file.
    def clean(self):
        cleaned = super().clean() or {}
        uploaded = cleaned.get("file")
        fmt = cleaned.get("format")
        # Hanya validasi isi file jika ada upload baru dan format dipilih.
        if isinstance(uploaded, UploadedFile) and fmt:
            # Ekstensi file harus sesuai format yang dipilih.
            suffix = Path(getattr(uploaded, "name", "")).suffix.lower()
            expected = {EbookAsset.Format.PDF: {".pdf"}, EbookAsset.Format.EPUB: {".epub"}}[fmt]
            if suffix not in expected:
                self.add_error("file", _("Format berkas harus sesuai: PDF (.pdf) atau EPUB (.epub)."))
                return cleaned
            # Batas ukuran unggahan dari settings.
            max_bytes = settings.EBOOK_MAX_UPLOAD_BYTES
            if uploaded.size > max_bytes:
                self.add_error("file", _("Ukuran berkas melebihi batas yang diizinkan."))
                return cleaned
            # Baca 16 byte pertama untuk cek signature/magic bytes.
            uploaded.seek(0)
            head = uploaded.read(16)
            uploaded.seek(0)
            # PDF valid harus diawali "%PDF-".
            if fmt == EbookAsset.Format.PDF and not head.startswith(b"%PDF-"):
                self.add_error("file", _("Berkas bukan PDF yang valid."))
            elif fmt == EbookAsset.Format.EPUB:
                # EPUB valid adalah ZIP yang memiliki META-INF/container.xml.
                try:
                    with zipfile.ZipFile(uploaded) as archive:
                        if "META-INF/container.xml" not in archive.namelist():
                            raise zipfile.BadZipFile
                except (zipfile.BadZipFile, OSError):
                    self.add_error("file", _("Berkas bukan EPUB yang valid."))
                finally:
                    # Kembalikan posisi file ke awal apa pun hasilnya.
                    uploaded.seek(0)
        # Saat edit tanpa upload baru, format tidak boleh diubah tanpa unggah ulang file.
        elif self.instance and self.instance.pk and fmt and fmt != self.instance.format:
            self.add_error("format", _("Unggah ulang berkas sesuai format baru."))
        return cleaned


# Form untuk menambah/mengubah jaringan IP yang diizinkan.
class NetworkForm(forms.ModelForm):
    class Meta:
        model = AllowedNetwork
        fields = ["label", "cidr", "is_active"]
        # Atribut data-testid untuk test otomatis.
        widgets = {
            "label": forms.TextInput(attrs={"data-testid": "network-label-input"}),
            "cidr": forms.TextInput(attrs={"data-testid": "network-cidr-input"}),
            "is_active": forms.CheckboxInput(attrs={"data-testid": "network-active-checkbox"}),
        }


# Form pengaturan lisensi e-book untuk staf (kuota paralel & lama pinjam).
class EbookLicenseForm(forms.ModelForm):
    class Meta:
        model = EbookLicense
        fields = ["concurrent_loans", "loan_days", "is_active"]
        widgets = {
            "concurrent_loans": forms.NumberInput(
                attrs={"data-testid": "ebook-license-copies-input", "min": 1}
            ),
            "loan_days": forms.NumberInput(
                attrs={"data-testid": "ebook-license-days-input", "min": 1}
            ),
            "is_active": forms.CheckboxInput(
                attrs={"data-testid": "ebook-license-active-checkbox"}
            ),
        }

    def clean_concurrent_loans(self):
        value = self.cleaned_data.get("concurrent_loans")
        if value is not None and value < 1:
            raise forms.ValidationError(_("Jumlah salinan minimal 1."))
        return value

    def clean_loan_days(self):
        value = self.cleaned_data.get("loan_days")
        if value is not None and value < 1:
            raise forms.ValidationError(_("Lama pinjam minimal 1 hari."))
        return value
