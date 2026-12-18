import re
from datetime import UTC, date, datetime, time, timedelta
from xml.etree import ElementTree as ET

from django.conf import settings
from django.core import signing
from django.db.models import Q
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from catalog.models import BibliographicRecord

# Namespace XML standar OAI-PMH 2.0 dan Dublin Core.
OAI_NS = "http://www.openarchives.org/OAI/2.0/"
OAI_DC_NS = "http://www.openarchives.org/OAI/2.0/oai_dc/"
DC_NS = "http://purl.org/dc/elements/1.1/"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"

# Daftarkan prefix namespace agar output XML memakai prefix yang standar.
ET.register_namespace("", OAI_NS)
ET.register_namespace("oai_dc", OAI_DC_NS)
ET.register_namespace("dc", DC_NS)
ET.register_namespace("xsi", XSI_NS)

# Salt dan masa berlaku token resumption (24 jam).
TOKEN_SALT = "oai-pmh-token"
TOKEN_MAX_AGE = 86400

# Daftar verb OAI-PMH yang didukung.
VALID_VERBS = {
    "Identify",
    "ListMetadataFormats",
    "ListSets",
    "ListIdentifiers",
    "ListRecords",
    "GetRecord",
}

# Argumen yang diizinkan untuk setiap verb (whitelist validasi request).
VERB_ARGS = {
    "Identify": set(),
    "ListMetadataFormats": {"identifier"},
    "ListSets": set(),
    "ListIdentifiers": {"metadataPrefix", "from", "until", "set", "resumptionToken"},
    "ListRecords": {"metadataPrefix", "from", "until", "set", "resumptionToken"},
    "GetRecord": {"identifier", "metadataPrefix"},
}

# Pola tanggal resmi OAI-PMH (granularitas harian dan detik UTC).
_DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
_DATETIME_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class OAIError(Exception):
    # Error protokol OAI dengan kode error standar dan pesan opsional.
    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        super().__init__(code)


def _clean_xml_text(value) -> str:
    # Hapus karakter kontrol yang tidak valid di XML 1.0 agar response well-formed.
    text = str(value)
    cleaned = []
    for char in text:
        codepoint = ord(char)
        if (
            codepoint in (0x09, 0x0A, 0x0D)
            or 0x20 <= codepoint <= 0xD7FF
            or 0xE000 <= codepoint <= 0xFFFD
            or 0x10000 <= codepoint <= 0x10FFFF
        ):
            cleaned.append(char)
    return "".join(cleaned)


def _format_datestamp(value) -> str:
    # Format datestamp OAI: UTC dengan presisi detik dan akhiran Z.
    if value is None:
        return "1970-01-01T00:00:00Z"
    if timezone.is_naive(value):
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_date_arg(value: str, label: str) -> tuple[datetime, str]:
    # Validasi ketat hanya dua format resmi: YYYY-MM-DD atau YYYY-MM-DDThh:mm:ssZ.
    text = value.strip()
    if _DATE_RE.fullmatch(text):
        try:
            day = date.fromisoformat(text)
        except ValueError as exc:
            raise OAIError("badArgument", _("Format %(label)s tidak valid.") % {"label": label}) from exc
        return datetime.combine(day, time.min, tzinfo=UTC), "day"
    if _DATETIME_RE.fullmatch(text):
        try:
            parsed = datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        except ValueError as exc:
            raise OAIError("badArgument", _("Format %(label)s tidak valid.") % {"label": label}) from exc
        return parsed, "second"
    raise OAIError("badArgument", _("Format %(label)s tidak valid.") % {"label": label})


def _parse_bounds(from_raw: str, until_raw: str):
    # Parse from/until, validasi granularitas sama dan from <= until.
    if not from_raw and not until_raw:
        return None, None
    from_dt = from_granularity = None
    until_dt = until_granularity = None
    if from_raw:
        from_dt, from_granularity = _parse_date_arg(from_raw, "from")
    if until_raw:
        until_dt, until_granularity = _parse_date_arg(until_raw, "until")
    if from_dt is not None and until_dt is not None:
        if from_granularity != until_granularity:
            raise OAIError("badArgument", _("Granularitas from dan until harus sama."))
        if from_dt > until_dt:
            raise OAIError("badArgument", _("from harus kurang dari atau sama dengan until."))
    start = from_dt
    end_exclusive = None
    if until_dt is not None:
        if until_granularity == "day":
            end_exclusive = until_dt + timedelta(days=1)
        else:
            # Sertakan seluruh mikrodetik pada detik until.
            end_exclusive = until_dt + timedelta(seconds=1)
    return start, end_exclusive


def _base_url(request) -> str:
    # URL dasar endpoint OAI-PMH untuk elemen request/baseURL.
    return request.build_absolute_uri(reverse("oai_pmh"))


def _new_root(request, now, params, *, include_attrs: bool = True):
    # Bangun elemen root OAI-PMH dengan responseDate dan request.
    root = ET.Element(
        f"{{{OAI_NS}}}OAI-PMH",
        {
            f"{{{XSI_NS}}}schemaLocation": (
                f"{OAI_NS} http://www.openarchives.org/OAI/2.0/OAI-PMH.xsd"
            )
        },
    )
    ET.SubElement(root, f"{{{OAI_NS}}}responseDate").text = _format_datestamp(now)
    attrs = {}
    if include_attrs:
        # Echo argumen request yang valid ke atribut <request>.
        for key in (
            "verb",
            "identifier",
            "metadataPrefix",
            "from",
            "until",
            "set",
            "resumptionToken",
        ):
            value = params.get(key)
            if value:
                attrs[key] = str(value)
    req = ET.SubElement(root, f"{{{OAI_NS}}}request", attrs)
    req.text = _base_url(request)
    return root


def _error_root(request, now, params, code: str, detail: str = ""):
    # Untuk badVerb/badArgument, <request> wajib tanpa atribut sesuai spec.
    include_attrs = code not in ("badVerb", "badArgument")
    root = _new_root(request, now, params, include_attrs=include_attrs)
    err = ET.SubElement(root, f"{{{OAI_NS}}}error", {"code": code})
    if detail:
        err.text = _clean_xml_text(detail)
    return root


def _xml_response(root) -> HttpResponse:
    # Serialisasi XML dan kirim dengan content-type yang benar.
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    return HttpResponse(data, content_type="text/xml; charset=utf-8")


def _dc_element(metadata_parent):
    # Elemen <oai_dc:dc> dengan schemaLocation Dublin Core.
    return ET.SubElement(
        metadata_parent,
        f"{{{OAI_DC_NS}}}dc",
        {
            f"{{{XSI_NS}}}schemaLocation": (
                f"{OAI_DC_NS} http://www.openarchives.org/OAI/2.0/oai_dc.xsd"
            )
        },
    )


def _add_dc(dc, name: str, value) -> None:
    # Tambahkan satu elemen Dublin Core; lewati nilai kosong.
    if value is None:
        return
    text = _clean_xml_text(value).strip()
    if not text:
        return
    ET.SubElement(dc, f"{{{DC_NS}}}{name}").text = text


def _metadata_for(bib: BibliographicRecord) -> ET.Element:
    # Bangun metadata Dublin Core dari BibliographicRecord.
    metadata = ET.Element(f"{{{OAI_NS}}}metadata")
    dc = _dc_element(metadata)
    _add_dc(dc, "title", bib.title)
    _add_dc(dc, "creator", bib.author)
    _add_dc(dc, "publisher", bib.publisher)
    _add_dc(dc, "date", bib.publication_year)
    _add_dc(dc, "language", bib.language)
    if bib.subjects:
        for subject in re.split(r"[,;]", bib.subjects):
            _add_dc(dc, "subject", subject)
    _add_dc(dc, "description", bib.summary)
    if bib.isbn:
        _add_dc(dc, "identifier", f"urn:isbn:{bib.isbn}")
    _add_dc(dc, "identifier", f"oai:libsys:bib:{bib.pk}")
    return metadata


def _record_element(bib: BibliographicRecord, *, with_metadata: bool) -> ET.Element:
    # Bangun <record> berisi header dan (opsional) metadata.
    record = ET.Element(f"{{{OAI_NS}}}record")
    header = ET.SubElement(record, f"{{{OAI_NS}}}header")
    ET.SubElement(header, f"{{{OAI_NS}}}identifier").text = f"oai:libsys:bib:{bib.pk}"
    ET.SubElement(header, f"{{{OAI_NS}}}datestamp").text = _format_datestamp(bib.updated_at)
    if with_metadata:
        record.append(_metadata_for(bib))
    return record


def _parse_identifier(identifier: str) -> int:
    # Batasi 18 digit ASCII agar int() aman dan identifier Unicode ditolak.
    match = re.fullmatch(r"oai:libsys:bib:([0-9]{1,18})", identifier or "")
    if not match:
        raise OAIError("idDoesNotExist", _("Identifier tidak dikenal."))
    return int(match.group(1))


def _validate_prefix(params) -> None:
    # metadataPrefix wajib ada dan hanya oai_dc yang didukung.
    prefix = params.get("metadataPrefix", "")
    if not prefix:
        raise OAIError("badArgument", _("metadataPrefix wajib diisi."))
    if prefix != "oai_dc":
        raise OAIError("cannotDisseminateFormat", _("Format metadata tidak didukung."))


def _validate_request(params) -> str:
    # Validasi verb, argumen duplikat, argumen ilegal, dan aturan resumptionToken.
    values = params.getlist("verb") if hasattr(params, "getlist") else [params.get("verb", "")]
    if len(values) != 1 or values[0] not in VALID_VERBS:
        raise OAIError("badVerb", _("Verb tidak valid atau tidak ada."))
    verb = values[0]
    allowed = VERB_ARGS[verb]
    for key in params:
        if key == "verb":
            continue
        key_values = (
            params.getlist(key) if hasattr(params, "getlist") else [params.get(key)]
        )
        if len(key_values) > 1:
            raise OAIError("badArgument", _("Argumen %(key)s duplikat.") % {"key": key})
        if key not in allowed:
            raise OAIError("badArgument", _("Argumen %(key)s tidak dikenal untuk %(verb)s.") % {"key": key, "verb": verb})
    if "resumptionToken" in params:
        if not params.get("resumptionToken"):
            raise OAIError("badResumptionToken", _("Token tidak valid."))
        extra = set(params.keys()) - {"verb", "resumptionToken"}
        if extra:
            raise OAIError("badArgument", _("resumptionToken tidak boleh digabung argumen lain."))
    return verb


def _page_size() -> int:
    # Ambil ukuran halaman OAI dengan fallback aman 1..1000.
    try:
        value = int(getattr(settings, "OAI_PAGE_SIZE", 50))
    except (TypeError, ValueError):
        return 50
    return max(1, min(1000, value))


def _list_records(request, root, now, params, *, verb: str, with_metadata: bool):
    # Implementasi ListIdentifiers/ListRecords dengan keyset pagination stabil.
    token = params.get("resumptionToken", "")
    from_raw = params.get("from", "")
    until_raw = params.get("until", "")
    set_raw = params.get("set", "")
    had_token = bool(token)
    cursor_time = last_id = None
    if had_token:
        try:
            payload = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
        except signing.BadSignature as exc:
            raise OAIError("badResumptionToken", _("Token tidak valid.")) from exc
        if (
            not isinstance(payload, dict)
            or payload.get("verb") != verb
            or payload.get("metadataPrefix") != "oai_dc"
        ):
            raise OAIError("badResumptionToken", _("Token tidak valid."))
        from_raw = payload.get("from", "")
        until_raw = payload.get("until", "")
        set_raw = payload.get("set", "")
        try:
            cursor_time = datetime.fromisoformat(payload["last_updated"])
            last_id = int(payload["last_id"])
        except (KeyError, TypeError, ValueError) as exc:
            raise OAIError("badResumptionToken", _("Token tidak valid.")) from exc
        if timezone.is_naive(cursor_time):
            cursor_time = cursor_time.replace(tzinfo=UTC)
    else:
        _validate_prefix(params)
        if set_raw:
            raise OAIError("noSetHierarchy", _("Set tidak didukung."))
    start, end_exclusive = _parse_bounds(from_raw, until_raw)

    # Urutan stabil (updated_at, id) dan filter tanggal inklusif penuh.
    queryset = BibliographicRecord.objects.all().order_by("updated_at", "id")
    if start is not None:
        queryset = queryset.filter(updated_at__gte=start)
    if end_exclusive is not None:
        queryset = queryset.filter(updated_at__lt=end_exclusive)
    if had_token:
        # Keyset: lanjutkan setelah pasangan (updated_at, id) terakhir.
        queryset = queryset.filter(
            Q(updated_at__gt=cursor_time)
            | Q(updated_at=cursor_time, id__gt=last_id)
        )

    page_size = _page_size()
    rows = list(queryset[: page_size + 1])
    if not rows:
        if had_token:
            raise OAIError("badResumptionToken", _("Token tidak valid atau data berubah."))
        raise OAIError("noRecordsMatch", _("Tidak ada data yang cocok."))
    has_more = len(rows) > page_size
    page_rows = rows[:page_size]

    container = ET.SubElement(root, f"{{{OAI_NS}}}{verb}")
    for bib in page_rows:
        record_el = _record_element(bib, with_metadata=with_metadata)
        if with_metadata:
            container.append(record_el)
        else:
            # Header selalu dibuat oleh _record_element; pastikan tidak None.
            header_el = record_el.find(f"{{{OAI_NS}}}header")
            assert header_el is not None
            container.append(header_el)
    if has_more:
        last = page_rows[-1]
        next_token = signing.dumps(
            {
                "verb": verb,
                "metadataPrefix": "oai_dc",
                "from": from_raw,
                "until": until_raw,
                "set": set_raw,
                "last_updated": last.updated_at.astimezone(UTC).isoformat(),
                "last_id": last.pk,
            },
            salt=TOKEN_SALT,
        )
        ET.SubElement(container, f"{{{OAI_NS}}}resumptionToken").text = next_token
    elif had_token:
        # Halaman terakhir yang melengkapi daftar wajib punya token kosong.
        ET.SubElement(container, f"{{{OAI_NS}}}resumptionToken")
    return root


def _admin_emails() -> list[str]:
    # Dukung beberapa email dipisah koma dan fallback ke email valid.
    raw = str(getattr(settings, "OAI_ADMIN_EMAIL", "admin@example.org"))
    emails = [part.strip() for part in raw.split(",") if part.strip()]
    valid = [email for email in emails if _EMAIL_RE.fullmatch(email)]
    return valid or ["admin@example.org"]


@csrf_exempt
@require_http_methods(["GET", "POST"])
def oai_view(request):
    # Endpoint utama OAI-PMH: dispatch berdasarkan verb dan tangani error XML.
    params = request.POST if request.method == "POST" else request.GET
    now = timezone.now()
    try:
        verb = _validate_request(params)
        root = _new_root(request, now, params)
        base_url = _base_url(request)

        if verb == "Identify":
            # Informasi repositori.
            identify = ET.SubElement(root, f"{{{OAI_NS}}}Identify")
            ET.SubElement(identify, f"{{{OAI_NS}}}repositoryName").text = _clean_xml_text(
                getattr(settings, "OAI_REPOSITORY_NAME", "LibSys Library")
            )
            ET.SubElement(identify, f"{{{OAI_NS}}}baseURL").text = base_url
            ET.SubElement(identify, f"{{{OAI_NS}}}protocolVersion").text = "2.0"
            for email in _admin_emails():
                ET.SubElement(identify, f"{{{OAI_NS}}}adminEmail").text = email
            earliest = (
                BibliographicRecord.objects.order_by("updated_at", "id")
                .values_list("updated_at", flat=True)
                .first()
            )
            ET.SubElement(identify, f"{{{OAI_NS}}}earliestDatestamp").text = _format_datestamp(
                earliest
            )
            ET.SubElement(identify, f"{{{OAI_NS}}}deletedRecord").text = "no"
            ET.SubElement(identify, f"{{{OAI_NS}}}granularity").text = "YYYY-MM-DDThh:mm:ssZ"
            return _xml_response(root)

        if verb == "ListMetadataFormats":
            # Format metadata yang didukung (oai_dc).
            if "identifier" in params:
                identifier = params.get("identifier", "")
                if not identifier:
                    raise OAIError("badArgument", _("identifier tidak boleh kosong."))
                pk = _parse_identifier(identifier)
                if not BibliographicRecord.objects.filter(pk=pk).exists():
                    raise OAIError("idDoesNotExist", _("Identifier tidak dikenal."))
            formats = ET.SubElement(root, f"{{{OAI_NS}}}ListMetadataFormats")
            fmt = ET.SubElement(formats, f"{{{OAI_NS}}}metadataFormat")
            ET.SubElement(fmt, f"{{{OAI_NS}}}metadataPrefix").text = "oai_dc"
            ET.SubElement(fmt, f"{{{OAI_NS}}}schema").text = (
                "http://www.openarchives.org/OAI/2.0/oai_dc.xsd"
            )
            ET.SubElement(fmt, f"{{{OAI_NS}}}metadataNamespace").text = OAI_DC_NS
            return _xml_response(root)

        if verb == "ListSets":
            raise OAIError("noSetHierarchy", _("Repositori ini belum mendukung set."))

        if verb == "GetRecord":
            # identifier wajib diperiksa sebelum validasi metadataPrefix.
            identifier = params.get("identifier", "")
            if not identifier:
                raise OAIError("badArgument", _("identifier wajib diisi."))
            _validate_prefix(params)
            pk = _parse_identifier(identifier)
            bib = BibliographicRecord.objects.filter(pk=pk).first()
            if bib is None:
                raise OAIError("idDoesNotExist", _("Identifier tidak dikenal."))
            container = ET.SubElement(root, f"{{{OAI_NS}}}GetRecord")
            container.append(_record_element(bib, with_metadata=True))
            return _xml_response(root)

        if verb == "ListIdentifiers":
            _list_records(request, root, now, params, verb=verb, with_metadata=False)
            return _xml_response(root)

        if verb == "ListRecords":
            _list_records(request, root, now, params, verb=verb, with_metadata=True)
            return _xml_response(root)

    except OAIError as exc:
        return _xml_response(_error_root(request, now, params, exc.code, exc.detail))
    return _xml_response(
        _error_root(request, now, params, "badVerb", _("Verb tidak valid atau tidak ada."))
    )
