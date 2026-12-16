# Layanan pencarian metadata buku berdasarkan ISBN (Open Library + fallback Google Books).
# Hanya memakai pustaka standar Python (urllib.request) tanpa dependency tambahan.
import json
import re
import urllib.error
import urllib.request
from email.message import Message

# Header User-Agent dikirim agar layanan publik mengenali asal request.
USER_AGENT = "LibSys-ISBN-Import/1.0 (+https://libsys.local)"
# URL sumber utama (Open Library) dan fallback (Google Books).
OPEN_LIBRARY_URL = "https://openlibrary.org/isbn/{isbn}.json"
GOOGLE_BOOKS_URL = "https://www.googleapis.com/books/v1/volumes?q=isbn:{isbn}"


# Exception layanan dengan kode alasan stabil: invalid_isbn, not_found, lookup_failed.
class IsbnLookupError(Exception):
    def __init__(self, code: str):
        # Simpan kode agar view bisa memetakan pesan error Bahasa Indonesia.
        self.code = code
        super().__init__(code)


# Normalisasi ISBN: buang spasi/tanda hubung, uppercase X, lalu validasi panjang & checksum.
def normalize_isbn(value) -> str:
    # Nilai kosong/None dianggap ISBN tidak valid.
    if value is None:
        raise IsbnLookupError("invalid_isbn")
    # Bersihkan seluruh spasi dan tanda hubung; huruf x kecil menjadi X.
    cleaned = re.sub(r"[\s-]+", "", str(value)).upper()
    if len(cleaned) == 10:
        # ISBN-10: 9 digit pertama angka, karakter terakhir angka atau X.
        if not re.fullmatch(r"\d{9}[\dX]", cleaned):
            raise IsbnLookupError("invalid_isbn")
        # Checksum ISBN-10: bobot 10..1, X bernilai 10, total harus habis dibagi 11.
        total = sum((10 - idx) * int(ch) for idx, ch in enumerate(cleaned[:9]))
        total += 10 if cleaned[9] == "X" else int(cleaned[9])
        if total % 11 != 0:
            raise IsbnLookupError("invalid_isbn")
        return cleaned
    if len(cleaned) == 13:
        # ISBN-13 harus seluruhnya angka (tidak boleh X).
        if not cleaned.isdigit():
            raise IsbnLookupError("invalid_isbn")
        # Checksum ISBN-13: bobot bergantian 1,3; total harus habis dibagi 10.
        total = sum(
            (1 if idx % 2 == 0 else 3) * int(ch) for idx, ch in enumerate(cleaned)
        )
        if total % 10 != 0:
            raise IsbnLookupError("invalid_isbn")
        return cleaned
    raise IsbnLookupError("invalid_isbn")


# Ambil nilai pertama bila data berbentuk daftar; selain itu kembalikan apa adanya.
def _first_value(value):
    if isinstance(value, (list, tuple)):
        return value[0] if value else ""
    return value


# Ubah nilai apa pun menjadi teks bersih; dict diambil value/name-nya.
def _as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("value", "name"):
            if value.get(key):
                return str(value[key]).strip()
        return ""
    if isinstance(value, (list, tuple)):
        return ", ".join(part for part in (_as_text(item) for item in value) if part)
    return str(value).strip()


# Gabungkan daftar nilai menjadi teks dipisah koma; extract_key mengambil segmen terakhir key.
def _join_list(value, *, extract_key: bool = False) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, (list, tuple, set)):
        return _as_text(value)
    parts = []
    for item in value:
        if isinstance(item, dict):
            text = item.get("name") or item.get("value")
            # Open Library sering hanya memberi key, mis. /languages/ind -> ambil "ind".
            if not text and extract_key and item.get("key"):
                text = str(item["key"]).rstrip("/").rsplit("/", 1)[-1]
            text = _as_text(text)
        else:
            text = _as_text(item)
        if text:
            parts.append(text)
    return ", ".join(parts)


# Ambil deskripsi yang bisa berupa string atau dict {"value": "..."}.
def _extract_description(value) -> str:
    if isinstance(value, dict):
        return _as_text(value.get("value") or value.get("name"))
    return _as_text(value)


# Ambil 4 digit tahun dari tanggal terbit (mis. "January 15, 2021" atau "2019-05-01").
def _parse_year(value):
    if value is None:
        return None
    match = re.search(r"(?<!\d)(\d{4})(?!\d)", str(value))
    if not match:
        return None
    year = int(match.group(1))
    return year if year > 0 else None


# Ambil nama pengarang Open Library: authors[].name dulu, fallback author_name/by_statement.
def _open_library_authors(data: dict) -> str:
    authors = data.get("authors")
    names = []
    if isinstance(authors, (list, tuple)):
        for item in authors:
            text = (
                _as_text(item.get("name") or item.get("value"))
                if isinstance(item, dict)
                else _as_text(item)
            )
            if text:
                names.append(text)
    elif authors:
        text = _as_text(authors)
        if text:
            names.append(text)
    if names:
        return ", ".join(names)
    # Bila entri authors hanya berisi key (tanpa nama), pakai author_name atau by_statement.
    fallback = _join_list(data.get("author_name"))
    return fallback or _as_text(data.get("by_statement"))


# Ambil bahasa Open Library dari daftar {"key": "/languages/ind"} atau field language.
def _open_library_languages(data: dict) -> str:
    languages = data.get("languages")
    if languages:
        text = _join_list(languages, extract_key=True)
        if text:
            return text
    return _as_text(data.get("language"))


# Cari kandidat ISBN pada response berdasarkan urutan key, fallback ke ISBN input ternormalisasi.
def _extract_isbn(source: dict, normalized: str, keys) -> str:
    for key in keys:
        raw = _first_value(source.get(key))
        text = _as_text(raw)
        if not text:
            continue
        try:
            return normalize_isbn(text)
        except IsbnLookupError:
            continue
    return normalized


# Parse payload JSON Open Library menjadi dict metadata standar; None bila judul kosong.
def _parse_open_library(data, normalized: str):
    if not isinstance(data, dict):
        return None
    title = _as_text(data.get("title"))
    if not title:
        return None
    publisher = _join_list(data.get("publishers")) or _as_text(data.get("publisher"))
    return {
        "title": title,
        "author": _open_library_authors(data),
        "publisher": publisher,
        "publication_year": _parse_year(data.get("publish_date") or data.get("publish_year")),
        "language": _open_library_languages(data),
        "isbn": _extract_isbn(data, normalized, ("isbn", "isbn_13", "isbn_10")),
        "subjects": _join_list(data.get("subjects")),
        "summary": _extract_description(data.get("description")),
    }


# Parse payload JSON Google Books (items[0].volumeInfo); None bila item/judul kosong.
def _parse_google_books(data, normalized: str):
    if not isinstance(data, dict):
        return None
    items = data.get("items")
    if not isinstance(items, list) or not items:
        return None
    first = items[0]
    if not isinstance(first, dict):
        return None
    info = first.get("volumeInfo")
    if not isinstance(info, dict):
        return None
    title = _as_text(info.get("title"))
    if not title:
        return None
    # ISBN Google Books ada di industryIdentifiers; utamakan ISBN_13 lalu ISBN_10.
    isbn = normalized
    identifiers = info.get("industryIdentifiers")
    if isinstance(identifiers, list):
        for wanted in ("ISBN_13", "ISBN_10"):
            found = None
            for item in identifiers:
                if not isinstance(item, dict):
                    continue
                if str(item.get("type", "")).upper() != wanted:
                    continue
                try:
                    found = normalize_isbn(item.get("identifier"))
                except IsbnLookupError:
                    continue
                break
            if found:
                isbn = found
                break
    return {
        "title": title,
        "author": _join_list(info.get("authors")),
        "publisher": _as_text(info.get("publisher")),
        "publication_year": _parse_year(info.get("publishedDate")),
        "language": _as_text(info.get("language")),
        "isbn": isbn,
        "subjects": _join_list(info.get("categories")),
        "summary": _extract_description(info.get("description")),
    }


# Opener default yang membaca urllib.request.urlopen saat runtime (mudah di-monkeypatch).
def _default_opener(*args, **kwargs):
    return urllib.request.urlopen(*args, **kwargs)


# Ambil dan decode JSON dari URL memakai opener yang diinjeksi.
def _fetch_json(opener, url: str, timeout: int):
    request = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
    )
    with opener(request, timeout=timeout) as response:
        # Sebagian respons palsu/klien bisa mengisi status >= 400 tanpa raise.
        status = getattr(response, "status", None)
        if isinstance(status, int) and status >= 400:
            raise urllib.error.HTTPError(url, status, f"HTTP {status}", Message(), None)
        raw = response.read()
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    return json.loads(raw)


# Cari metadata ISBN: coba Open Library dulu, lalu fallback Google Books.
def lookup_isbn(isbn, *, opener=_default_opener, timeout=5):
    # Normalisasi & validasi dulu; ISBN tidak valid langsung ditolak tanpa akses jaringan.
    normalized = normalize_isbn(isbn)
    # opener=None tetap diterima agar pemanggil bisa memakai fungsi urlopen standar.
    open_fn = opener or _default_opener
    had_technical_error = False
    sources = (
        (OPEN_LIBRARY_URL.format(isbn=normalized), _parse_open_library),
        (GOOGLE_BOOKS_URL.format(isbn=normalized), _parse_google_books),
    )
    for url, parser in sources:
        try:
            data = _fetch_json(open_fn, url, timeout)
            result = parser(data, normalized)
        except (
            urllib.error.HTTPError,
            urllib.error.URLError,
            TimeoutError,
            OSError,
            ValueError,
            KeyError,
            TypeError,
        ) as exc:
            # 404 berarti sumber tidak punya data (lanjut fallback); error lain dihitung gagal teknis.
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 404:
                continue
            had_technical_error = True
            continue
        if result is not None:
            return result
    # Bila ada gangguan jaringan/JSON, laporkan lookup_failed; jika murni kosong, not_found.
    if had_technical_error:
        raise IsbnLookupError("lookup_failed")
    raise IsbnLookupError("not_found")
