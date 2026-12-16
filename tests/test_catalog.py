import pytest
from django.db import IntegrityError, transaction

from catalog.models import BibliographicRecord, Item
from catalog.search import search_records


@pytest.mark.django_db
def test_search_records_finds_title_and_ignores_empty_query():
    rec = BibliographicRecord.objects.create(title="Pemrograman Python Modern", author="Budi")
    assert list(search_records("Python")) == [rec]
    assert list(search_records("   ")) == []


@pytest.mark.django_db
def test_search_records_matches_author_and_subjects():
    rec = BibliographicRecord.objects.create(
        title="Dasar Basis Data", author="Siti", subjects="database relasional"
    )
    assert list(search_records("Siti")) == [rec]
    assert list(search_records("relasional")) == [rec]


@pytest.mark.django_db
def test_search_records_falls_back_to_trigram_for_typo():
    # FTS tidak menemukan "Pythn" (salah ketik); fallback trigram harus menemukan judul yang mirip.
    rec = BibliographicRecord.objects.create(title="Pemrograman Python Modern", author="Budi")
    other = BibliographicRecord.objects.create(title="Sejarah Nusantara", author="Rina")
    results = list(search_records("Pythn"))
    assert rec in results
    assert other not in results
    # Query yang sama sekali tidak mirip tetap tidak mengembalikan hasil.
    assert list(search_records("zzqqxx")) == []


@pytest.mark.django_db
def test_item_barcode_unique():
    rec = BibliographicRecord.objects.create(title="Buku")
    Item.objects.create(bib=rec, barcode="BC-001", item_type="book", status="available")
    with pytest.raises(IntegrityError), transaction.atomic():
        Item.objects.create(bib=rec, barcode="BC-001")


@pytest.mark.django_db
def test_item_defaults_and_search_vector_refresh_on_update():
    rec = BibliographicRecord.objects.create(title="Judul Lama")
    assert rec.search_vector is not None
    rec.title = "Judul Baru Unik"
    rec.save()
    assert list(search_records("Unik")) == [rec]
    item = Item.objects.create(bib=rec, barcode="BC-002")
    assert item.item_type == "book"
    assert item.status == "available"
    assert item.condition == "good"
