# Migration untuk mengaktifkan ekstensi pg_trgm (fallback pencarian trigram).
from django.contrib.postgres.operations import TrigramExtension
from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("catalog", "0003_bibliographicrecord_catalog_bib_updated_idx"),
    ]

    operations = [
        # Aktifkan ekstensi trigram PostgreSQL untuk kemiripan judul/pengarang/subjek.
        TrigramExtension(),
    ]
