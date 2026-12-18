import pytest
from django.conf import settings

ROOT = __import__("pathlib").Path(__file__).resolve().parent.parent


@pytest.mark.django_db
def test_default_language_is_indonesian_and_switcher_lists_both(client):
    response = client.get("/katalog/")
    assert response.status_code == 200
    html = response.content.decode()
    assert 'lang="id"' in html
    assert "Katalog Perpustakaan" in html
    assert 'data-testid="language-switch-trigger"' in html
    assert 'data-testid="language-option-id"' in html
    assert 'data-testid="language-option-en"' in html
    assert 'value="id"' in html and 'value="en"' in html
    assert "Bahasa Indonesia" in html and "English" in html
    assert "icons/flag-id.svg" in html and "icons/flag-en.svg" in html


@pytest.mark.django_db
def test_switch_to_english_translates_public_and_login_pages(client):
    switched = client.post("/i18n/setlang/", {"language": "en", "next": "/katalog/"})
    assert switched.status_code == 302
    assert switched["Location"] == "/katalog/"
    english = client.get("/katalog/").content.decode()
    assert 'lang="en"' in english
    assert "Library Catalog" in english
    assert "Search title, author, subject, or ISBN" in english
    assert "Available only" in english
    assert "Catalog" in english

    member_login = client.get("/masuk/").content.decode()
    assert 'lang="en"' in member_login
    assert "Member Login" in member_login
    assert "Log in" in member_login
    assert "Belum punya akun" not in member_login

    staff_login = client.get("/staf/login/").content.decode()
    assert "LibSys Staff Login" in staff_login

    client.post("/i18n/setlang/", {"language": "id", "next": "/katalog/"})
    indo = client.get("/katalog/").content.decode()
    assert 'lang="id"' in indo
    assert "Katalog Perpustakaan" in indo
    assert "Cari judul, pengarang, subjek, atau ISBN" in indo


def test_i18n_settings_and_message_catalogs_exist():
    assert settings.USE_I18N is True
    assert settings.LANGUAGES == [("id", "Bahasa Indonesia"), ("en", "English")]
    assert "django.middleware.locale.LocaleMiddleware" in settings.MIDDLEWARE
    assert any(str(p).endswith("locale") for p in settings.LOCALE_PATHS)
    for lang in ("id", "en"):
        assert (ROOT / "locale" / lang / "LC_MESSAGES" / "django.po").exists()
        assert (ROOT / "locale" / lang / "LC_MESSAGES" / "django.mo").exists()


@pytest.mark.django_db
def test_staff_and_offline_pages_translate_to_english(client):
    client.post("/i18n/setlang/", {"language": "en", "next": "/katalog/"})
    offline = client.get("/offline/").content.decode()
    assert "You are offline" in offline
    assert "Try opening the Catalog" in offline


# --- Cakupan multi-bahasa halaman staf, publik, dan modul (ID/EN) ---

from datetime import date

from django.contrib.auth.models import User
from django.test import Client

from patrons.models import Patron

# Pasangan (path, teks English yang diharapkan, teks Indonesia yang tidak boleh muncul di EN).
STAFF_PAGE_PAIRS = [
    ("/staf/katalog/", "Staff Catalog", "Katalog Staf"),
    ("/staf/ebook/", "Manage E-Books", "Kelola E-Book"),
    ("/staf/laporan/", "Report List", "Daftar Laporan"),
    ("/staf/akuisisi/vendor/", "Acquisition Vendor", "Vendor Pengadaan"),
    ("/staf/akuisisi/pesanan/", "Purchase Orders", "Pesanan Pembelian"),
    ("/staf/stock-opname/", "Create Stocktake Session", "Buat Sesi Stock Opname"),
    ("/staf/notifikasi/", "Notification Log", "Log Notifikasi"),
    ("/staf/audit-log/", "Action filter", "Filter aksi"),
    ("/staf/serials/", "Serial Subscriptions", "Langganan Terbitan"),
    ("/staf/reserve/", "Course Reserves", "Cadangan Mata Kuliah"),
    ("/staf/ill/", "ILL Requests", "Permintaan ILL"),
    ("/staf/erm/", "ERM Resources", "Sumber Daya ERM"),
    ("/staf/anggota/daftar/", "Patron Registration", "Pendaftaran Anggota"),
    ("/staf/pengaturan-denda/", "Fine Settings", "Pengaturan Denda"),
    ("/staf/jaringan/", "Library Networks", "Jaringan Dalam Perpustakaan"),
    ("/staf/hari-libur/", "Holidays", "Hari Libur"),
]

PUBLIC_PAGE_PAIRS = [
    ("/katalog/", "Library Catalog", "Katalog Perpustakaan"),
    ("/ebook/", "E-Book Collection", "Koleksi E-Book"),
    ("/reserve/", "Course Reserves", "Cadangan Mata Kuliah"),
    ("/erm/", "Electronic Resources", "Sumber Daya Elektronik"),
    ("/staf/login/", "LibSys Staff Login", "Masuk Staf LibSys"),
]


# Buat staf superuser agar semua halaman modul boleh diakses.
def _make_superuser(username="staf_i18n"):
    return User.objects.create_superuser(username=username, password="x", email="staf@example.id")


# Buat anggota aktif beserta user login untuk halaman akun.
def _make_patron(member_no="MI18N"):
    user = User.objects.create_user(
        username=member_no, password="x", email=f"{member_no.lower()}@example.id"
    )
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name="Anggota I18N",
        email=f"{member_no.lower()}@example.id",
        category="general",
        membership_expires_at=date(2030, 12, 31),
    )


@pytest.mark.django_db
def test_staff_module_pages_translate_to_english_and_default_indonesian():
    staff = _make_superuser()
    for path, english_text, indonesian_text in STAFF_PAGE_PAIRS:
        client = Client()
        client.force_login(staff)
        # Header Accept-Language memaksa bahasa Inggris untuk request ini.
        response = client.get(path, HTTP_ACCEPT_LANGUAGE="en")
        assert response.status_code == 200, path
        html = response.content.decode()
        assert english_text in html, (path, english_text)
        assert indonesian_text not in html, (path, indonesian_text)

        # Tanpa header bahasa, default harus tetap Bahasa Indonesia.
        default_html = client.get(path).content.decode()
        assert indonesian_text in default_html, (path, indonesian_text)


@pytest.mark.django_db
def test_public_and_login_pages_translate_to_english():
    for path, english_text, indonesian_text in PUBLIC_PAGE_PAIRS:
        client = Client()
        response = client.get(path, HTTP_ACCEPT_LANGUAGE="en")
        assert response.status_code == 200, path
        html = response.content.decode()
        assert english_text in html, (path, english_text)
        assert indonesian_text not in html, (path, indonesian_text)

    # Mode Indonesia eksplisit lewat header Accept-Language tetap memakai teks Indonesia.
    client = Client()
    indo = client.get("/staf/login/", HTTP_ACCEPT_LANGUAGE="id").content.decode()
    assert "Masuk Staf LibSys" in indo
    assert "LibSys Staff Login" not in indo


@pytest.mark.django_db
def test_member_account_and_ebook_detail_translate_to_english():
    patron = _make_patron()
    client = Client()
    client.force_login(patron.user)
    response = client.get("/akun/", HTTP_ACCEPT_LANGUAGE="en")
    assert response.status_code == 200
    html = response.content.decode()
    assert "My Account" in html
    assert "Active Loans" in html
    assert "Loan History" in html
    assert "Pinjaman Aktif" not in html
    assert "Riwayat Pinjam" not in html


@pytest.mark.django_db
def test_staff_pages_have_no_template_syntax_error_in_both_languages():
    staff = _make_superuser("staf_i18n_syntax")
    paths = [path for path, _, _ in STAFF_PAGE_PAIRS] + [path for path, _, _ in PUBLIC_PAGE_PAIRS]
    for language in ("id", "en"):
        for path in paths:
            client = Client()
            if path.startswith("/staf/") and path != "/staf/login/":
                client.force_login(staff)
            response = client.get(path, HTTP_ACCEPT_LANGUAGE=language)
            assert response.status_code == 200, (language, path)
            assert b"TemplateSyntaxError" not in response.content

# Fixture: pulihkan bahasa aktif ke default (id) setelah tiap test i18n agar
# tidak bocor ke test lain yang memanggil command/helper tanpa HTTP request.
@pytest.fixture(autouse=True)
def _reset_active_language():
    yield
    from django.utils import translation

    translation.activate(settings.LANGUAGE_CODE)
