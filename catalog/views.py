from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, render

from .models import BibliographicRecord, Item
from .search import search_records


def opac_search(request):
    query = request.GET.get("q", "").strip()
    language = request.GET.get("language", "").strip()
    available = request.GET.get("available", "").strip()

    records = BibliographicRecord.objects.annotate(
        available_count=Count("items", filter=Q(items__status=Item.Status.AVAILABLE))
    )
    if query:
        records = records.filter(pk__in=search_records(query).values("pk"))
    if language:
        records = records.filter(language=language)
    if available == "1":
        records = records.filter(available_count__gt=0)
    records = records.order_by("title", "id")

    paginator = Paginator(records, 20)
    page = paginator.get_page(request.GET.get("page", 1))
    languages = (
        BibliographicRecord.objects.exclude(language="")
        .values_list("language", flat=True)
        .distinct()
        .order_by("language")
    )
    context = {
        "page_obj": page,
        "records": page.object_list,
        "languages": languages,
        "query": query,
        "selected_language": language,
        "available": available,
    }
    return render(request, "opac/search.html", context)


def opac_detail(request, pk: int):
    record = get_object_or_404(BibliographicRecord, pk=pk)
    items = record.items.all().order_by("location_code", "barcode")
    can_reserve = bool(request.user.is_authenticated and getattr(request.user, "patron", None))
    return render(
        request,
        "opac/detail.html",
        {"record": record, "items": items, "can_reserve": can_reserve},
    )
