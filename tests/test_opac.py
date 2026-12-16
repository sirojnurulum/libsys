from datetime import date, timedelta

import pytest
from django.contrib.auth.models import User
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.models import Hold, Loan, LoanPolicy
from patrons.models import Patron


def make_patron(member_no="M001", *, opt_in=False):
    user = User.objects.create_user(
        username=member_no,
        password="rahasia123",
        email=f"{member_no.lower()}@example.id",
    )
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=f"Anggota {member_no}",
        email=f"{member_no.lower()}@example.id",
        category="general",
        membership_expires_at=date(2030, 12, 31),
        history_retention_opt_in=opt_in,
    )


def make_staff(username="staf"):
    return User.objects.create_user(username=username, password="rahasia123", is_staff=True)


@pytest.mark.django_db
def test_opac_search_public_and_filters(client):
    py = BibliographicRecord.objects.create(
        title="Pemrograman Python Modern", author="Budi", language="Indonesia"
    )
    Item.objects.create(bib=py, barcode="BC-PY", status="available")
    en = BibliographicRecord.objects.create(
        title="Python Cookbook", author="Alex", language="English"
    )
    Item.objects.create(bib=en, barcode="BC-EN", status="on_loan")

    response = client.get("/katalog/", {"q": "Python"})
    assert response.status_code == 200
    assert b"Pemrograman Python Modern" in response.content
    assert b"Python Cookbook" in response.content
    assert b'data-testid="opac-search-input"' in response.content
    assert b'data-testid="opac-search-submit-button"' in response.content

    only_available = client.get("/katalog/", {"q": "Python", "available": "1"})
    assert b"Pemrograman Python Modern" in only_available.content
    assert b"Python Cookbook" not in only_available.content

    only_indonesian = client.get("/katalog/", {"q": "Python", "language": "Indonesia"})
    assert b"Pemrograman Python Modern" in only_indonesian.content
    assert b"Python Cookbook" not in only_indonesian.content


@pytest.mark.django_db
def test_opac_search_facets_provide_options_and_filter(client):
    py = BibliographicRecord.objects.create(
        title="Pemrograman Python Modern",
        author="Budi",
        subjects="Python, Pemrograman; Komputer",
        publication_year=2024,
        language="Indonesia",
    )
    # Dua item bertipe sama untuk memastikan filter item_type tidak menggandakan record.
    Item.objects.create(bib=py, barcode="BC-F1", item_type="book", status="available")
    Item.objects.create(bib=py, barcode="BC-F2", item_type="book", status="available")
    net = BibliographicRecord.objects.create(
        title="Jaringan Komputer",
        author="Siti",
        subjects="Jaringan; Komputer, Jaringan",
        publication_year=2022,
        language="Indonesia",
    )
    Item.objects.create(bib=net, barcode="BC-F3", item_type="journal", status="available")
    hist = BibliographicRecord.objects.create(
        title="Sejarah Nusantara",
        author="Budi",
        publication_year=2020,
        language="Indonesia",
    )
    Item.objects.create(bib=hist, barcode="BC-F4", item_type="multimedia", status="on_loan")

    # Halaman katalog menampilkan semua elemen filter facet beserta testid-nya.
    response = client.get("/katalog/")
    assert response.status_code == 200
    for testid in (
        "opac-author-select",
        "opac-subject-select",
        "opac-year-select",
        "opac-item-type-select",
    ):
        assert f'data-testid="{testid}"'.encode() in response.content
    # Daftar opsi facet: pengarang unik terurut, subjek dipecah koma/titik koma & dedup, tahun menurun.
    assert sorted(response.context["authors"]) == ["Budi", "Siti"]
    assert response.context["subjects"] == ["Jaringan", "Komputer", "Pemrograman", "Python"]
    assert response.context["years"] == [2024, 2022, 2020]
    assert list(response.context["item_types"]) == list(Item.Type.choices)

    # Filter author memakai exact match.
    by_author = client.get("/katalog/", {"author": "Budi"})
    assert b"Pemrograman Python Modern" in by_author.content
    assert b"Sejarah Nusantara" in by_author.content
    assert b"Jaringan Komputer" not in by_author.content
    assert b'value="Budi" selected' in by_author.content

    # Filter subject memakai icontains (tidak peka huruf besar/kecil).
    by_subject = client.get("/katalog/", {"subject": "komputer"})
    assert b"Pemrograman Python Modern" in by_subject.content
    assert b"Jaringan Komputer" in by_subject.content
    assert b"Sejarah Nusantara" not in by_subject.content

    # Filter year memakai exact match.
    by_year = client.get("/katalog/", {"year": "2024"})
    assert b"Pemrograman Python Modern" in by_year.content
    assert b"Jaringan Komputer" not in by_year.content
    assert b"Sejarah Nusantara" not in by_year.content

    # Filter item_type hanya mengembalikan bib yang punya item bertipe tsb, tanpa duplikat.
    by_type = client.get("/katalog/", {"item_type": "book"})
    assert [r.pk for r in by_type.context["records"]] == [py.pk]
    assert b"Jaringan Komputer" not in by_type.content
    assert b"Sejarah Nusantara" not in by_type.content
    journal = client.get("/katalog/", {"item_type": "journal"})
    assert [r.pk for r in journal.context["records"]] == [net.pk]

    # Kombinasi beberapa filter sekaligus.
    combined = client.get(
        "/katalog/",
        {
            "q": "Python",
            "author": "Budi",
            "subject": "Pemrograman",
            "year": "2024",
            "item_type": "book",
            "language": "Indonesia",
            "available": "1",
        },
    )
    assert [r.pk for r in combined.context["records"]] == [py.pk]
    assert b"Jaringan Komputer" not in combined.content
    assert b"Sejarah Nusantara" not in combined.content


@pytest.mark.django_db
def test_opac_search_pagination_preserves_facet_filters(client):
    # Buat 25 record yang cocok filter agar hasil terbagi ke lebih dari satu halaman.
    for i in range(25):
        rec = BibliographicRecord.objects.create(
            title=f"Buku Seri {i:02d}",
            author="Penulis Banyak",
            publication_year=2024,
        )
        Item.objects.create(bib=rec, barcode=f"BC-PG-{i:02d}", item_type="book")

    page_one = client.get("/katalog/", {"author": "Penulis Banyak", "year": "2024"})
    assert page_one.status_code == 200
    assert page_one.context["page_obj"].has_next()
    # Tautan halaman berikutnya wajib membawa parameter facet yang aktif.
    content = page_one.content.decode()
    assert "page=2" in content
    assert "author=Penulis+Banyak" in content or "author=Penulis%20Banyak" in content
    assert "year=2024" in content

    page_two = client.get(
        "/katalog/", {"author": "Penulis Banyak", "year": "2024", "page": "2"}
    )
    assert page_two.status_code == 200
    assert len(page_two.context["records"]) == 5


@pytest.mark.django_db
def test_opac_detail_shows_metadata_and_status_and_missing_is_404(client):
    rec = BibliographicRecord.objects.create(
        title="Sejarah Nusantara", author="Rina", publisher="Pustaka", publication_year=2024
    )
    Item.objects.create(bib=rec, barcode="BC-1", status="available", location_code="RAK-A")

    response = client.get(f"/katalog/{rec.pk}/")
    assert response.status_code == 200
    assert b"Sejarah Nusantara" in response.content
    assert b"Tersedia" in response.content
    assert client.get("/katalog/999999/").status_code == 404


@pytest.mark.django_db
def test_member_login_and_account_access(client):
    patron = make_patron("M001")
    response = client.post(
        "/masuk/", {"username": "M001", "password": "rahasia123"}, follow=True
    )
    assert response.status_code == 200
    assert response.request["PATH_INFO"] == "/akun/"
    assert response.wsgi_request.user == patron.user

    staff = make_staff("staf1")
    client.force_login(staff)
    assert client.get("/akun/").status_code == 403


@pytest.mark.django_db
def test_account_history_privacy_and_active_loans(client):
    bib_active = BibliographicRecord.objects.create(title="Buku Aktif")
    item_active = Item.objects.create(bib=bib_active, barcode="BC-ACT", status="on_loan")
    bib_returned = BibliographicRecord.objects.create(title="Buku Lama Rahasia")
    item_returned = Item.objects.create(bib=bib_returned, barcode="BC-RET", status="available")

    patron = make_patron("M002", opt_in=False)
    now = timezone.now()
    Loan.objects.create(
        item=item_active,
        patron=patron,
        checked_out_at=now,
        due_at=timezone.localdate(now) + timedelta(days=7),
    )
    Loan.objects.create(
        item=item_returned,
        patron=patron,
        checked_out_at=now - timedelta(days=10),
        due_at=timezone.localdate(now) - timedelta(days=3),
        returned_at=now - timedelta(days=1),
    )
    client.force_login(patron.user)
    response = client.get("/akun/")
    assert response.status_code == 200
    assert b"Buku Aktif" in response.content
    assert b"Buku Lama Rahasia" not in response.content
    assert b'data-testid="renew-loan-button"' in response.content

    patron.history_retention_opt_in = True
    patron.save()
    opt_in_response = client.get("/akun/")
    assert b"Buku Lama Rahasia" in opt_in_response.content


@pytest.mark.django_db
def test_account_renew_post_extends_due_date_and_enforces_ownership(client):
    patron = make_patron("M003")
    other = make_patron("M004")
    LoanPolicy.objects.create(
        patron_category="general",
        item_type="book",
        loan_days=7,
        renewal_days=5,
        max_items=3,
        max_renewals=1,
    )
    bib = BibliographicRecord.objects.create(title="Buku Perpanjang")
    item = Item.objects.create(bib=bib, barcode="BC-REN", status="on_loan")
    now = timezone.now()
    today = timezone.localdate(now)
    loan = Loan.objects.create(
        item=item,
        patron=patron,
        checked_out_at=now,
        due_at=today + timedelta(days=2),
    )
    client.force_login(patron.user)
    assert client.get(f"/akun/pinjam/{loan.pk}/perpanjang/").status_code == 405

    response = client.post(f"/akun/pinjam/{loan.pk}/perpanjang/", follow=True)
    assert response.status_code == 200
    loan.refresh_from_db()
    assert loan.renewal_count == 1
    assert loan.due_at == today + timedelta(days=5)

    other_loan = Loan.objects.create(
        item=Item.objects.create(bib=bib, barcode="BC-OTH", status="on_loan"),
        patron=other,
        checked_out_at=now,
        due_at=today + timedelta(days=2),
    )
    assert client.post(f"/akun/pinjam/{other_loan.pk}/perpanjang/").status_code == 404


@pytest.mark.django_db
def test_reserve_from_opac_creates_hold_and_requires_login(client):
    bib = BibliographicRecord.objects.create(title="Buku Populer")
    patron = make_patron("M005")

    anon = client.post(f"/katalog/{bib.pk}/reservasi/")
    assert anon.status_code == 302
    assert "/masuk/" in anon.url

    client.force_login(patron.user)
    detail = client.get(f"/katalog/{bib.pk}/")
    assert b'data-testid="opac-reserve-button"' in detail.content
    response = client.post(f"/katalog/{bib.pk}/reservasi/", follow=True)
    assert response.status_code == 200
    holds = Hold.objects.filter(bib=bib, patron=patron, status="pending")
    assert holds.count() == 1
    assert holds.first().position == 1

    duplicate = client.post(f"/katalog/{bib.pk}/reservasi/", follow=True)
    assert duplicate.status_code == 200
    assert b"reservasi" in duplicate.content.lower()
    assert Hold.objects.filter(bib=bib, patron=patron).count() == 1


@pytest.mark.django_db
def test_public_pages_have_accessibility_basics_and_logout(client):
    response = client.get("/katalog/")
    assert b'lang="id"' in response.content
    assert b"Lewati ke konten" in response.content
    assert b"/masuk/" in response.content
    assert client.post("/keluar/").status_code in (302, 405)


@pytest.mark.django_db
def test_account_formats_fine_amount_in_rupiah(client):
    from circulation.models import Fine

    patron = make_patron("M006")
    Fine.objects.create(
        patron=patron, amount_cents=4000, reason="late", assessed_at=timezone.now()
    )
    client.force_login(patron.user)
    response = client.get("/akun/")
    content = response.content.decode()
    assert "Rp 40" in content
    assert "Rp 4000" not in content
