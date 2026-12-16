from django.contrib.postgres.search import SearchQuery
from django.db.models import QuerySet

from .models import BibliographicRecord


def search_records(query: str) -> QuerySet[BibliographicRecord]:
    # Rapikan input pencarian; nilai kosong/None dianggap string kosong.
    cleaned = (query or "").strip()
    # Query kosong tidak mengembalikan catatan apa pun.
    if not cleaned:
        return BibliographicRecord.objects.none()
    # Bentuk query full-text PostgreSQL dengan konfigurasi "simple".
    search_query = SearchQuery(cleaned, config="simple")
    # Filter berdasarkan vektor pencarian yang sudah dihitung saat save model.
    return BibliographicRecord.objects.filter(search_vector=search_query).order_by("id")
