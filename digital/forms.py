import zipfile
from pathlib import Path

from django import forms
from django.conf import settings
from django.core.files.uploadedfile import UploadedFile

from .models import AllowedNetwork, EbookAsset


class EbookForm(forms.ModelForm):
    class Meta:
        model = EbookAsset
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
        self.fields["file"].required = not bool(self.instance and self.instance.pk)

    def clean(self):
        cleaned = super().clean()
        uploaded = cleaned.get("file")
        fmt = cleaned.get("format")
        if isinstance(uploaded, UploadedFile) and fmt:
            suffix = Path(getattr(uploaded, "name", "")).suffix.lower()
            expected = {EbookAsset.Format.PDF: {".pdf"}, EbookAsset.Format.EPUB: {".epub"}}[fmt]
            if suffix not in expected:
                self.add_error("file", "Format berkas harus sesuai: PDF (.pdf) atau EPUB (.epub).")
                return cleaned
            max_bytes = settings.EBOOK_MAX_UPLOAD_BYTES
            if uploaded.size > max_bytes:
                self.add_error("file", "Ukuran berkas melebihi batas yang diizinkan.")
                return cleaned
            uploaded.seek(0)
            head = uploaded.read(16)
            uploaded.seek(0)
            if fmt == EbookAsset.Format.PDF and not head.startswith(b"%PDF-"):
                self.add_error("file", "Berkas bukan PDF yang valid.")
            elif fmt == EbookAsset.Format.EPUB:
                try:
                    with zipfile.ZipFile(uploaded) as archive:
                        if "META-INF/container.xml" not in archive.namelist():
                            raise zipfile.BadZipFile
                except (zipfile.BadZipFile, OSError):
                    self.add_error("file", "Berkas bukan EPUB yang valid.")
                finally:
                    uploaded.seek(0)
        elif self.instance and self.instance.pk and fmt and fmt != self.instance.format:
            self.add_error("format", "Unggah ulang berkas sesuai format baru.")
        return cleaned


class NetworkForm(forms.ModelForm):
    class Meta:
        model = AllowedNetwork
        fields = ["label", "cidr", "is_active"]
        widgets = {
            "label": forms.TextInput(attrs={"data-testid": "network-label-input"}),
            "cidr": forms.TextInput(attrs={"data-testid": "network-cidr-input"}),
            "is_active": forms.CheckboxInput(attrs={"data-testid": "network-active-checkbox"}),
        }
