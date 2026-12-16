from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.db import models


class BibliographicRecord(models.Model):
    title = models.CharField(max_length=255)
    author = models.CharField(max_length=255, blank=True)
    publisher = models.CharField(max_length=255, blank=True)
    publication_year = models.PositiveSmallIntegerField(null=True, blank=True)
    language = models.CharField(max_length=32, blank=True)
    isbn = models.CharField(max_length=32, blank=True, db_index=True)
    subjects = models.TextField(blank=True)
    ddc = models.CharField(max_length=32, blank=True)
    summary = models.TextField(blank=True)
    cover_url = models.URLField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    search_vector = SearchVectorField(null=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            GinIndex(fields=["search_vector"], name="catalog_bib_search_gin"),
        ]

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        type(self).objects.filter(pk=self.pk).update(
            search_vector=(
                SearchVector("title", weight="A", config="simple")
                + SearchVector("author", weight="B", config="simple")
                + SearchVector("subjects", config="simple")
                + SearchVector("isbn", config="simple")
            )
        )
        self.refresh_from_db(fields=["search_vector"])

    def __str__(self):
        return self.title


class Item(models.Model):
    class Type(models.TextChoices):
        BOOK = "book", "Buku"
        JOURNAL = "journal", "Jurnal"
        MULTIMEDIA = "multimedia", "Multimedia"

    class Condition(models.TextChoices):
        GOOD = "good", "Baik"
        FAIR = "fair", "Cukup"
        DAMAGED = "damaged", "Rusak"

    class Status(models.TextChoices):
        AVAILABLE = "available", "Tersedia"
        ON_LOAN = "on_loan", "Dipinjam"
        ON_HOLD_SHELF = "on_hold_shelf", "Di rak titipan"
        IN_TRANSIT = "in_transit", "Dalam transit"
        MISSING = "missing", "Hilang"
        LOST = "lost", "Hilang permanen"
        DAMAGED = "damaged", "Rusak"
        PROCESSING = "processing", "Diproses"

    bib = models.ForeignKey(BibliographicRecord, related_name="items", on_delete=models.CASCADE)
    barcode = models.CharField(max_length=64, unique=True)
    item_type = models.CharField(max_length=20, choices=Type.choices, default=Type.BOOK)
    location_code = models.CharField(max_length=64, blank=True)
    condition = models.CharField(max_length=20, choices=Condition.choices, default=Condition.GOOD)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AVAILABLE)
    replacement_price_cents = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.barcode
