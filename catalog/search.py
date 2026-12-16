from django.contrib.postgres.search import SearchQuery
from django.db.models import QuerySet

from .models import BibliographicRecord


def search_records(query: str) -> QuerySet[BibliographicRecord]:
    cleaned = (query or "").strip()
    if not cleaned:
        return BibliographicRecord.objects.none()
    search_query = SearchQuery(cleaned, config="simple")
    return BibliographicRecord.objects.filter(search_vector=search_query).order_by("id")
