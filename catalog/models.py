from typing import TYPE_CHECKING

from django.conf import settings
from django.contrib.postgres.indexes import GinIndex
from django.contrib.postgres.search import SearchVector, SearchVectorField
from django.db import models
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    from django.db.models.fields.related_descriptors import RelatedManager


# Catatan bibliografi (judul buku, jurnal, dsb). Satu record bisa punya banyak Item.
class BibliographicRecord(models.Model):
    # Reverse relation dari eksemplar (dibuat Django, diketik untuk pyright).
    items: "RelatedManager[Item]"

    # Metadata utama bibliografi.
    title = models.CharField(max_length=255)
    author = models.CharField(max_length=255, blank=True)
    publisher = models.CharField(max_length=255, blank=True)
    publication_year = models.PositiveSmallIntegerField(null=True, blank=True)
    language = models.CharField(max_length=32, blank=True)
    # ISBN diberi index database untuk mempercepat pencarian/import.
    isbn = models.CharField(max_length=32, blank=True, db_index=True)
    subjects = models.TextField(blank=True)
    # Dewey Decimal Classification.
    ddc = models.CharField(max_length=32, blank=True)
    summary = models.TextField(blank=True)
    cover_url = models.URLField(blank=True)
    # Berkas gambar sampul yang diunggah staf (disimpan di folder covers/ media).
    cover_file = models.ImageField(upload_to="covers/", blank=True)
    # Metadata tambahan bebas dalam format JSON.
    metadata = models.JSONField(default=dict, blank=True)
    # Kolom vektor pencarian full-text; diisi otomatis di save(), tidak bisa diedit langsung.
    search_vector = SearchVectorField(null=True, editable=False)
    # Timestamp dibuat/diubah otomatis.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Index GIN PostgreSQL untuk pencarian full-text pada kolom search_vector.
        indexes = [
            GinIndex(fields=["search_vector"], name="catalog_bib_search_gin"),
            # Index komposit untuk keyset pagination OAI-PMH (updated_at, id).
            models.Index(fields=["updated_at", "id"], name="catalog_bib_updated_idx"),
        ]

    # Simpan record lalu perbarui vektor pencariannya.
    def save(self, *args, **kwargs):
        # Simpan dulu agar baris ada di database (termasuk saat create).
        super().save(*args, **kwargs)
        # Hitung ulang search_vector dari title/author/subjects/isbn dengan bobot berbeda.
        # title bobot A (paling penting), author bobot B, subjects dan isbn tanpa bobot.
        type(self).objects.filter(pk=self.pk).update(
            search_vector=(
                SearchVector("title", weight="A", config="simple")
                + SearchVector("author", weight="B", config="simple")
                + SearchVector("subjects", config="simple")
                + SearchVector("isbn", config="simple")
            )
        )
        # Muat ulang kolom search_vector ke instance agar nilainya sinkron.
        self.refresh_from_db(fields=["search_vector"])

    def __str__(self):
        return self.title


# Eksemplar fisik koleksi (satu salinan buku/jurnal/multimedia dengan barcode unik).
class Item(models.Model):
    # Kolom FK yang dibuat Django untuk relasi bib.
    bib_id: int

    # Pilihan jenis item.
    class Type(models.TextChoices):
        BOOK = "book", _("Buku")
        JOURNAL = "journal", _("Jurnal")
        MULTIMEDIA = "multimedia", _("Multimedia")

    # Pilihan kondisi fisik item.
    class Condition(models.TextChoices):
        GOOD = "good", _("Baik")
        FAIR = "fair", _("Cukup")
        DAMAGED = "damaged", _("Rusak")

    # Pilihan status sirkulasi item.
    class Status(models.TextChoices):
        AVAILABLE = "available", _("Tersedia")
        ON_LOAN = "on_loan", _("Dipinjam")
        ON_HOLD_SHELF = "on_hold_shelf", _("Di rak titipan")
        IN_TRANSIT = "in_transit", _("Dalam transit")
        MISSING = "missing", _("Hilang")
        LOST = "lost", _("Hilang permanen")
        DAMAGED = "damaged", _("Rusak")
        PROCESSING = "processing", _("Diproses")

    # Relasi ke bibliografi induk; jika bib dihapus, item ikut terhapus.
    bib = models.ForeignKey(BibliographicRecord, related_name="items", on_delete=models.CASCADE)
    # Barcode unik untuk identifikasi eksemplar (dipakai scanning/stock opname).
    barcode = models.CharField(max_length=64, unique=True)
    item_type = models.CharField(max_length=20, choices=Type.choices, default=Type.BOOK)
    # Kode lokasi rak/ruang penyimpanan.
    location_code = models.CharField(max_length=64, blank=True)
    condition = models.CharField(max_length=20, choices=Condition.choices, default=Condition.GOOD)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.AVAILABLE)
    # Harga pengganti disimpan dalam satuan sen (cent) agar aman dari pembulatan.
    replacement_price_cents = models.PositiveIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    if TYPE_CHECKING:
        def get_status_display(self) -> str: ...

    def __str__(self):
        return self.barcode


# Sesi stock opname (penghitungan fisik koleksi).
class StocktakeSession(models.Model):
    # Reverse relation dari entri stock opname (dibuat Django, diketik untuk pyright).
    entries: "RelatedManager[StocktakeEntry]"

    # Status sesi: berjalan atau sudah selesai.
    class Status(models.TextChoices):
        OPEN = "open", "Berjalan"
        COMPLETED = "completed", "Selesai"

    name = models.CharField(max_length=150)
    # Bila diisi, sesi hanya mencakup item pada lokasi tersebut.
    location_code = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.OPEN)
    # Petugas pembuat sesi; null jika user dihapus.
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_stocktakes",
    )
    # Petugas yang menyelesaikan sesi; null jika user dihapus.
    completed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="completed_stocktakes",
    )
    # Waktu sesi diselesaikan.
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Urutkan sesi terbaru lebih dulu.
        ordering = ["-created_at", "-id"]
        # Permission khusus untuk menjalankan stock opname.
        permissions = [("can_stocktake", "Can perform stock taking")]

    def __str__(self):
        return self.name


# Satu baris hasil stock opname untuk satu barcode dalam satu sesi.
class StocktakeEntry(models.Model):
    # Kolom FK opsional yang dibuat Django untuk relasi item.
    item_id: int | None

    # Sesi induk entry; entry ikut terhapus jika sesi dihapus.
    session = models.ForeignKey(
        StocktakeSession, related_name="entries", on_delete=models.CASCADE
    )
    # Item terkait; boleh null bila barcode tak dikenal, dan diset null jika item dihapus.
    item = models.ForeignKey(
        Item, null=True, blank=True, related_name="stocktake_entries", on_delete=models.SET_NULL
    )
    # Barcode yang diharapkan/dipindai (disimpan terpisah agar tetap ada walau item dihapus).
    barcode = models.CharField(max_length=64)
    # True = item memang seharusnya ada di sesi; False = temuan tak terduga.
    is_expected = models.BooleanField(default=True)
    # Waktu barcode dipindai; null berarti belum ditemukan.
    scanned_at = models.DateTimeField(null=True, blank=True)
    # Petugas yang memindai barcode tersebut.
    scanned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="stocktake_scans",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        # Tampilkan item tak terduga lebih dulu (False sebelum True), lalu urut id.
        ordering = ["is_expected", "id"]
        # Satu barcode hanya boleh tercatat sekali dalam satu sesi.
        constraints = [
            models.UniqueConstraint(
                fields=["session", "barcode"], name="unique_stocktake_barcode_per_session"
            )
        ]

    def __str__(self):
        return f"{self.session.name}: {self.barcode}"


# Catatan authority (kendali istilah nama/subjek) untuk konsistensi katalog.
class Authority(models.Model):
    # Pilihan jenis heading authority.
    class HeadingType(models.TextChoices):
        PERSONAL = "personal", "Nama Pribadi"
        CORPORATE = "corporate", "Nama Korporasi"
        SUBJECT = "subject", _("Subjek")
        UNIFORM = "uniform", "Judul Seragam"

    # Istilah/heading utama yang dikendalikan.
    heading = models.CharField(max_length=255)
    # Jenis heading authority.
    heading_type = models.CharField(
        max_length=20, choices=HeadingType.choices, default=HeadingType.PERSONAL
    )
    # Rujukan silang "lihat juga" (boleh kosong).
    see_also = models.TextField(blank=True)
    # Sumber referensi heading (mis. LC, Perpustakaan Nasional).
    source = models.CharField(max_length=255, blank=True)
    # Timestamp dibuat/diubah otomatis.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Urutkan daftar authority berdasarkan heading.
        ordering = ["heading"]
        # Heading yang sama hanya boleh sekali per jenis.
        constraints = [
            models.UniqueConstraint(
                fields=["heading", "heading_type"], name="unique_authority_heading_type"
            )
        ]

    def __str__(self):
        return self.heading
