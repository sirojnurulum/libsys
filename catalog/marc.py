# Utilitas MARC21 ISO 2709 untuk impor/ekspor bibliografi (stdlib saja).
import re
from dataclasses import dataclass, field
from typing import Any

# Karakter kontrol format ISO 2709.
FIELD_TERMINATOR = 0x1E
RECORD_TERMINATOR = 0x1D
SUBFIELD_DELIMITER = 0x1F

# Leader default 24 karakter untuk record baru.
DEFAULT_LEADER = "00000nam a2200000 a 4500"

# Pemetaan kode bahasa MARC 041 $a -> nama bahasa yang dipakai OPAC.
LANGUAGE_MAP = {
    "ind": "Indonesia",
    "eng": "English",
    "ara": "Arabic",
}
# Pemetaan balik nama bahasa (lowercase) -> kode MARC.
LANGUAGE_REVERSE = {
    "indonesia": "ind",
    "english": "eng",
    "arabic": "ara",
}


# Error khusus parsing/encoding MARC; kode default "invalid_marc".
class MarcError(ValueError):
    def __init__(self, code: str = "invalid_marc"):
        self.code = code
        super().__init__(code)


# Representasi satu record MARC21 bibliografi.
@dataclass
class MarcRecord:
    # Leader 24 karakter; boleh kosong saat dibuat manual.
    leader: str = ""
    # Field kontrol (001-009) tanpa indikator/subfield: tag -> nilai.
    control_fields: dict[str, str] = field(default_factory=dict)
    # Field data: (tag, ind1, ind2, [(kode_subfield, nilai), ...]).
    data_fields: list[tuple[str, str, str, list[tuple[str, str]]]] = field(default_factory=list)


# Decode bytes MARC ke teks; fallback latin-1 bila bukan UTF-8 valid.
def _decode(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


# Ambil byte dengan batas aman; di luar batas dianggap MARC tidak valid.
def _require_bounds(condition: bool) -> None:
    if not condition:
        raise MarcError("invalid_marc")


# Parse leader + directory menjadi satu MarcRecord dari potongan bytes record.
def _parse_record(record: bytes) -> MarcRecord:
    _require_bounds(len(record) >= 24)
    leader = record[:24].decode("ascii", errors="replace")
    _require_bounds(record[-1] == RECORD_TERMINATOR)
    length_text = record[0:5].decode("ascii", errors="replace")
    base_text = record[12:17].decode("ascii", errors="replace")
    _require_bounds(length_text.isdigit() and base_text.isdigit())
    length = int(length_text)
    base = int(base_text)
    _require_bounds(length == len(record))
    _require_bounds(24 < base <= length)
    # Byte sebelum base address wajib field terminator penutup directory.
    _require_bounds(record[base - 1] == FIELD_TERMINATOR)
    directory = record[24 : base - 1]
    _require_bounds(len(directory) % 12 == 0)

    record_obj = MarcRecord(leader=leader)
    for pos in range(0, len(directory), 12):
        entry = directory[pos : pos + 12]
        tag = entry[0:3].decode("ascii", errors="replace")
        len_text = entry[3:7].decode("ascii", errors="replace")
        start_text = entry[7:12].decode("ascii", errors="replace")
        _require_bounds(len_text.isdigit() and start_text.isdigit())
        _require_bounds(tag.isdigit())
        field_len = int(len_text)
        start = int(start_text)
        _require_bounds(field_len > 0)
        start_abs = base + start
        end_abs = start_abs + field_len
        _require_bounds(end_abs <= length)
        raw_field = record[start_abs:end_abs]
        _require_bounds(raw_field[-1] == FIELD_TERMINATOR)
        content = raw_field[:-1]
        tag_num = int(tag)
        if tag_num < 10:
            # Field kontrol 001-009: nilai langsung tanpa indikator/subfield.
            record_obj.control_fields[tag] = _decode(content)
            continue
        _require_bounds(len(content) >= 2)
        ind1 = chr(content[0])
        ind2 = chr(content[1])
        subfields: list[tuple[str, str]] = []
        # Pisahkan subfield berdasarkan delimiter 0x1F; potongan pertama diabaikan.
        chunks = content[2:].split(bytes([SUBFIELD_DELIMITER]))
        if chunks and chunks[0]:
            # Data sebelum delimiter pertama tidak valid sebagai subfield.
            raise MarcError("invalid_marc")
        for chunk in chunks[1:]:
            _require_bounds(len(chunk) >= 1)
            code = chr(chunk[0])
            value = _decode(chunk[1:])
            subfields.append((code, value))
        record_obj.data_fields.append((tag, ind1, ind2, subfields))
    return record_obj


# Parse bytes file MARC menjadi daftar MarcRecord.
def parse_marc(data: bytes) -> list[MarcRecord]:
    if not isinstance(data, (bytes, bytearray)):
        raise MarcError("invalid_marc")
    data = bytes(data)
    _require_bounds(len(data) >= 24)
    records: list[MarcRecord] = []
    offset = 0
    while offset < len(data):
        _require_bounds(offset + 24 <= len(data))
        length_text = data[offset : offset + 5].decode("ascii", errors="replace")
        _require_bounds(length_text.isdigit())
        length = int(length_text)
        _require_bounds(length >= 24 and offset + length <= len(data))
        record_bytes = data[offset : offset + length]
        records.append(_parse_record(record_bytes))
        offset += length
    return records


# Encode satu MarcRecord menjadi bytes ISO 2709.
def encode_marc(record: MarcRecord) -> bytes:
    # Susun semua field berurutan berdasarkan tag (stabil untuk tag ganda).
    entries: list[tuple[str, bytes]] = []
    control_items = list(record.control_fields.items())
    data_items = [(tag, ind1, ind2, subs) for tag, ind1, ind2, subs in record.data_fields]
    combined: list[tuple[str, int, tuple[str, Any]]] = []
    for index, (tag, value) in enumerate(control_items):
        combined.append((tag, index, ("control", value)))
    offset_index = len(control_items)
    for index, item in enumerate(data_items):
        combined.append((item[0], offset_index + index, ("data", item)))
    combined.sort(key=lambda entry: (entry[0], entry[1]))

    for tag, _order, _payload in combined:
        if len(tag) != 3 or not tag.isdigit():
            raise MarcError("invalid_marc")
        kind, payload = _payload
        if kind == "control":
            field_bytes = payload.encode("utf-8")
        else:
            _tag, ind1, ind2, subfields = payload
            # Indikator wajib 1 karakter masing-masing; default spasi bila kosong.
            i1 = (ind1 or " ")[0]
            i2 = (ind2 or " ")[0]
            parts = [i1.encode("ascii", errors="replace"), i2.encode("ascii", errors="replace")]
            for code, value in subfields:
                if len(code) != 1:
                    raise MarcError("invalid_marc")
                parts.append(bytes([SUBFIELD_DELIMITER]))
                parts.append(code.encode("ascii", errors="replace"))
                parts.append(value.encode("utf-8"))
            field_bytes = b"".join(parts)
        entries.append((tag, field_bytes + bytes([FIELD_TERMINATOR])))

    directory_parts: list[bytes] = []
    data_parts: list[bytes] = []
    data_start = 0
    for tag, field_bytes in entries:
        field_len = len(field_bytes)
        if field_len > 9999 or data_start > 99999:
            raise MarcError("invalid_marc")
        directory_parts.append(
            f"{tag}{field_len:04d}{data_start:05d}".encode("ascii")
        )
        data_parts.append(field_bytes)
        data_start += field_len

    base_address = 24 + 12 * len(entries) + 1
    total_length = base_address + data_start + 1
    if total_length > 99999 or base_address > 99999:
        raise MarcError("invalid_marc")

    # Pakai leader record bila valid 24 karakter; selain itu leader default.
    leader = record.leader if record.leader and len(record.leader) == 24 else DEFAULT_LEADER
    leader_bytes = list(leader.encode("ascii", errors="replace"))
    leader_bytes[0:5] = list(f"{total_length:05d}".encode("ascii"))
    leader_bytes[12:17] = list(f"{base_address:05d}".encode("ascii"))
    leader_str = bytes(leader_bytes).decode("ascii")

    return (
        leader_str.encode("ascii")
        + b"".join(directory_parts)
        + bytes([FIELD_TERMINATOR])
        + b"".join(data_parts)
        + bytes([RECORD_TERMINATOR])
    )


# Ambil daftar field data dengan tag tertentu.
def _fields_by_tag(record: MarcRecord, tag: str):
    return [item for item in record.data_fields if item[0] == tag]


# Ambil nilai subfield pertama dengan kode tertentu dari sebuah field data.
def _first_subfield(field_item, code: str) -> str:
    _tag, _i1, _i2, subfields = field_item
    for sub_code, value in subfields:
        if sub_code == code:
            return value.strip()
    return ""


# Ambil semua nilai subfield dengan kode tertentu untuk satu tag.
def _all_subfield(record: MarcRecord, tag: str, code: str) -> list[str]:
    results = []
    for item in _fields_by_tag(record, tag):
        value = _first_subfield(item, code)
        if value:
            results.append(value)
    return results


# Ambil subfield pertama dari tag pertama yang tersedia.
def _first_of(record: MarcRecord, tags: list[str], code: str) -> str:
    for tag in tags:
        for item in _fields_by_tag(record, tag):
            value = _first_subfield(item, code)
            if value:
                return value
    return ""


# Konversi MarcRecord menjadi dict field BibliographicRecord.
def to_bib_fields(record: MarcRecord) -> dict:
    # Judul: gabungan 245 $a dan $b, buang tanda baca pemisah di akhir.
    title_parts = []
    for item in _fields_by_tag(record, "245"):
        part_a = _first_subfield(item, "a")
        part_b = _first_subfield(item, "b")
        if part_a:
            title_parts.append(part_a)
        if part_b:
            title_parts.append(part_b)
    title = " ".join(part for part in title_parts if part).strip().rstrip(" /:;")

    # Pengarang: 100 $a, fallback ke 700 pertama.
    author = _first_of(record, ["100"], "a") or _first_of(record, ["700"], "a")

    # Penerbit: 264 $b, fallback ke 260 $b.
    publisher = _first_of(record, ["264", "260"], "b").rstrip(" ,:;/")

    # Tahun: cari 4 digit dari $c pada 264 lalu 260.
    raw_year = _first_of(record, ["264", "260"], "c")
    match = re.search(r"(?<!\d)(\d{4})(?!\d)", raw_year)
    publication_year = int(match.group(1)) if match else None

    # Bahasa: kode 041 $a dipetakan ke nama; kode tak dikenal disimpan apa adanya.
    raw_language = _first_of(record, ["041"], "a")
    language = LANGUAGE_MAP.get(raw_language.lower(), raw_language) if raw_language else ""

    # ISBN: 020 $a tanpa qualifier dalam kurung dan tanpa spasi.
    raw_isbn = _first_of(record, ["020"], "a")
    isbn = re.split(r"[(\[]", raw_isbn, maxsplit=1)[0]
    isbn = "".join(isbn.split())

    # DDC: 082 $a.
    ddc = _first_of(record, ["082"], "a").rstrip(" /:;")

    # Subjek: semua 650 $a digabung dengan "; ".
    subjects = "; ".join(_all_subfield(record, "650", "a"))

    # Ringkasan: 520 $a.
    summary = " ".join(_all_subfield(record, "520", "a"))

    return {
        "title": title,
        "author": author,
        "publisher": publisher,
        "publication_year": publication_year,
        "language": language,
        "isbn": isbn,
        "ddc": ddc,
        "subjects": subjects,
        "summary": summary,
    }


# Ambil nilai field dari instance model maupun mapping/dict.
def _bib_value(bib, name: str, default: Any = ""):
    if isinstance(bib, dict):
        return bib.get(name, default)
    if hasattr(bib, "get") and not hasattr(bib, name):
        return bib.get(name, default)
    return getattr(bib, name, default)


# Konversi BibliographicRecord menjadi MarcRecord siap diekspor.
def from_bib(bib) -> MarcRecord:
    title = (_bib_value(bib, "title") or "").strip()
    author = (_bib_value(bib, "author") or "").strip()
    publisher = (_bib_value(bib, "publisher") or "").strip()
    year = _bib_value(bib, "publication_year", None)
    language = (_bib_value(bib, "language") or "").strip()
    isbn = (_bib_value(bib, "isbn") or "").strip()
    subjects_raw = (_bib_value(bib, "subjects") or "").strip()
    ddc = (_bib_value(bib, "ddc") or "").strip()
    summary = (_bib_value(bib, "summary") or "").strip()
    pk = _bib_value(bib, "pk", None)

    control_fields: dict[str, str] = {}
    if pk is not None:
        control_fields["001"] = str(pk)

    data_fields: list[tuple[str, str, str, list[tuple[str, str]]]] = []
    if isbn:
        data_fields.append(("020", " ", " ", [("a", isbn)]))
    if language:
        code = LANGUAGE_REVERSE.get(language.lower(), language)
        data_fields.append(("041", " ", " ", [("a", code)]))
    if ddc:
        data_fields.append(("082", "0", "0", [("a", ddc)]))
    if author:
        data_fields.append(("100", "1", " ", [("a", author)]))
    if title:
        # Indikator 1 judul utama ditambah pengarang (100), 0 tanpa pengarang.
        data_fields.append(("245", "0" if author else "1", "0", [("a", title)]))
    if publisher or year is not None:
        subs: list[tuple[str, str]] = []
        if publisher:
            subs.append(("b", publisher))
        if year is not None:
            subs.append(("c", str(year)))
        data_fields.append(("264", " ", "1", subs))
    if summary:
        data_fields.append(("520", " ", " ", [("a", summary)]))
    if subjects_raw:
        for part in re.split(r"[,;]", subjects_raw):
            cleaned = part.strip()
            if cleaned:
                data_fields.append(("650", " ", "0", [("a", cleaned)]))

    return MarcRecord(
        leader=DEFAULT_LEADER,
        control_fields=control_fields,
        data_fields=data_fields,
    )
