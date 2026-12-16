from django.contrib.postgres.search import (
    SearchQuery,
    TrigramSimilarity,
    TrigramWordSimilarity,
)
from django.db.models import QuerySet
from django.db.models.functions import Greatest

from .models import BibliographicRecord

# Ambang kemiripan trigram minimal agar fallback typo tidak mengembalikan judul acak.
TRIGRAM_SIMILARITY_THRESHOLD = 0.2


def search_records(query: str) -> QuerySet[BibliographicRecord]:
    # Rapikan input pencarian; nilai kosong/None dianggap string kosong.
    cleaned = (query or "").strip()
    # Query kosong tidak mengembalikan catatan apa pun.
    if not cleaned:
        return BibliographicRecord.objects.none()
    # Bentuk query full-text PostgreSQL dengan konfigurasi "simple".
    search_query = SearchQuery(cleaned, config="simple")
    # Filter berdasarkan vektor pencarian yang sudah dihitung saat save model.
    results = BibliographicRecord.objects.filter(search_vector=search_query).order_by("id")
    # Full-text search tetap jalur utama; fallback trigram hanya bila FTS tidak menemukan hasil.
    if results.exists():
        return results
    # Skor kemiripan trigram: similarity judul penuh + word similarity untuk typo per kata.
    similarity = Greatest(
        TrigramSimilarity("title", cleaned),
        TrigramWordSimilarity(cleaned, "title"),
        TrigramWordSimilarity(cleaned, "author"),
        TrigramWordSimilarity(cleaned, "subjects"),
    )
    # Ambil catatan di atas ambang, urutkan dari kemiripan tertinggi lalu id.
    return (
        BibliographicRecord.objects.annotate(similarity=similarity)
        .filter(similarity__gte=TRIGRAM_SIMILARITY_THRESHOLD)
        .order_by("-similarity", "id")
    )
