# Form staf untuk CRUD catatan bibliografi dan eksemplar (Item).
from django import forms
from django.utils.translation import gettext_lazy as _

from .models import Authority, BibliographicRecord, Item


# Form pencarian judul katalog berdasarkan ISBN untuk impor metadata otomatis.
class IsbnImportForm(forms.Form):
    # Input ISBN mentah (boleh bertanda hubung/spasi); validasi format dilakukan layanan isbn.
    isbn = forms.CharField(
        label=_("ISBN"),
        max_length=32,
        widget=forms.TextInput(
            attrs={
                "data-testid": "isbn-import-input",
                "placeholder": "978-0-306-40615-7",
                "autocomplete": "off",
            }
        ),
    )


# Form tambah/ubah catatan bibliografi (judul buku, jurnal, dsb).
class BibliographicRecordForm(forms.ModelForm):
    # Deklarasi eksplisit agar field URL tidak memicu peringatan skema default Django 6.
    cover_url = forms.URLField(
        label=_("URL Sampul"),
        required=False,
        assume_scheme="https",
        widget=forms.URLInput(attrs={"data-testid": "catalog-bib-cover-url-input"}),
    )

    class Meta:
        model = BibliographicRecord
        # Field yang boleh diisi staf lewat form; metadata & search_vector dikelola sistem.
        fields = [
            "title",
            "author",
            "publisher",
            "publication_year",
            "language",
            "isbn",
            "subjects",
            "ddc",
            "summary",
            "cover_url",
            "cover_file",
        ]
        # Label Bahasa Indonesia untuk setiap field.
        labels = {
            "title": _("Judul"),
            "author": _("Pengarang"),
            "publisher": _("Penerbit"),
            "publication_year": _("Tahun Terbit"),
            "language": _("Bahasa"),
            "isbn": _("ISBN"),
            "subjects": _("Subjek"),
            "ddc": _("Klasifikasi DDC"),
            "summary": _("Ringkasan"),
            "cover_url": _("URL Sampul"),
            "cover_file": _("Unggah Sampul"),
        }
        # Atribut data-testid untuk kebutuhan test otomatis.
        widgets = {
            "title": forms.TextInput(attrs={"data-testid": "catalog-bib-title-input"}),
            "author": forms.TextInput(attrs={"data-testid": "catalog-bib-author-input"}),
            "publisher": forms.TextInput(attrs={"data-testid": "catalog-bib-publisher-input"}),
            "publication_year": forms.NumberInput(
                attrs={"data-testid": "catalog-bib-year-input"}
            ),
            "language": forms.TextInput(attrs={"data-testid": "catalog-bib-language-input"}),
            "isbn": forms.TextInput(attrs={"data-testid": "catalog-bib-isbn-input"}),
            "subjects": forms.Textarea(attrs={"data-testid": "catalog-bib-subjects-input"}),
            "ddc": forms.TextInput(attrs={"data-testid": "catalog-bib-ddc-input"}),
            "summary": forms.Textarea(attrs={"data-testid": "catalog-bib-summary-input"}),
            "cover_url": forms.URLInput(attrs={"data-testid": "catalog-bib-cover-url-input"}),
            "cover_file": forms.ClearableFileInput(
                attrs={"data-testid": "catalog-bib-cover-input"}
            ),
        }


# Form tambah/ubah eksemplar fisik (Item); relasi bib diisi dari view, bukan dari form.
class ItemForm(forms.ModelForm):
    class Meta:
        model = Item
        # Field yang boleh diisi staf; bib diatur oleh view sesuai konteks.
        fields = [
            "barcode",
            "item_type",
            "location_code",
            "condition",
            "status",
            "replacement_price_cents",
        ]
        # Label Bahasa Indonesia untuk setiap field.
        labels = {
            "barcode": _("Barcode"),
            "item_type": _("Jenis Item"),
            "location_code": _("Kode Lokasi"),
            "condition": _("Kondisi"),
            "status": _("Status Sirkulasi"),
            "replacement_price_cents": _("Harga Pengganti (sen)"),
        }
        # Atribut data-testid untuk kebutuhan test otomatis.
        widgets = {
            "barcode": forms.TextInput(attrs={"data-testid": "catalog-item-barcode-input"}),
            "item_type": forms.Select(attrs={"data-testid": "catalog-item-type-select"}),
            "location_code": forms.TextInput(
                attrs={"data-testid": "catalog-item-location-input"}
            ),
            "condition": forms.Select(attrs={"data-testid": "catalog-item-condition-select"}),
            "status": forms.Select(attrs={"data-testid": "catalog-item-status-select"}),
            "replacement_price_cents": forms.NumberInput(
                attrs={"data-testid": "catalog-item-price-input"}
            ),
        }


# Form tambah/ubah catatan authority (kendali istilah heading).
class AuthorityForm(forms.ModelForm):
    class Meta:
        model = Authority
        # Field yang boleh diisi staf lewat form authority.
        fields = ["heading", "heading_type", "see_also", "source"]
        # Label Bahasa Indonesia untuk setiap field.
        labels = {
            "heading": _("Heading"),
            "heading_type": _("Jenis Heading"),
            "see_also": _("Lihat Juga"),
            "source": _("Sumber"),
        }
        # Atribut data-testid untuk kebutuhan test otomatis.
        widgets = {
            "heading": forms.TextInput(attrs={"data-testid": "authority-heading-input"}),
            "heading_type": forms.Select(attrs={"data-testid": "authority-type-select"}),
            "see_also": forms.Textarea(attrs={"data-testid": "authority-see-also-input"}),
            "source": forms.TextInput(attrs={"data-testid": "authority-source-input"}),
        }
