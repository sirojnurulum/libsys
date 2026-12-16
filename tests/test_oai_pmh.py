import time
from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from xml.etree import ElementTree as ET

import pytest
from django.core import signing
from django.test import override_settings

from catalog.models import BibliographicRecord

OAI = "http://www.openarchives.org/OAI/2.0/"
OAI_DC = "http://www.openarchives.org/OAI/2.0/oai_dc/"
DC = "http://purl.org/dc/elements/1.1/"


def parse(response):
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/xml")
    return ET.fromstring(response.content)


def error_code(root):
    err = root.find(f"{{{OAI}}}error")
    return err.attrib.get("code") if err is not None else None


def make_bib(title="Buku OAI", **kwargs):
    defaults = {"author": "Penulis", "publisher": "Pustaka", "publication_year": 2025,
                "language": "Indonesia", "isbn": "978-1", "subjects": "sains, teknologi",
                "summary": "Ringkasan buku."}
    defaults.update(kwargs)
    return BibliographicRecord.objects.create(title=title, **defaults)


@pytest.mark.django_db
def test_identify_metadata_formats_and_errors(client):
    make_bib()
    root = parse(client.get("/oai/", {"verb": "Identify"}))
    assert root.tag == f"{{{OAI}}}OAI-PMH"
    assert root.find(f"{{{OAI}}}responseDate") is not None
    identify = root.find(f"{{{OAI}}}Identify")
    assert identify.findtext(f"{{{OAI}}}protocolVersion") == "2.0"
    assert identify.findtext(f"{{{OAI}}}deletedRecord") == "no"
    assert identify.findtext(f"{{{OAI}}}granularity") == "YYYY-MM-DDThh:mm:ssZ"
    assert identify.findtext(f"{{{OAI}}}baseURL").endswith("/oai/")

    formats = parse(client.get("/oai/", {"verb": "ListMetadataFormats"}))
    prefix = formats.findtext(f"{{{OAI}}}ListMetadataFormats/{{{OAI}}}metadataFormat/{{{OAI}}}metadataPrefix")
    assert prefix == "oai_dc"

    sets = parse(client.get("/oai/", {"verb": "ListSets"}))
    assert error_code(sets) == "noSetHierarchy"

    bad = parse(client.get("/oai/", {"verb": "TidakAda"}))
    assert error_code(bad) == "badVerb"
    missing = parse(client.get("/oai/"))
    assert error_code(missing) == "badVerb"
    post = parse(client.post("/oai/", {"verb": "Identify"}))
    assert post.find(f"{{{OAI}}}Identify") is not None


@pytest.mark.django_db
@override_settings(OAI_PAGE_SIZE=1, OAI_REPOSITORY_NAME="Perpus Uji", OAI_ADMIN_EMAIL="oai@example.id")
def test_list_records_dublin_core_and_resumption_token(client):
    b1 = make_bib("Buku Satu", isbn="978-111")
    b2 = make_bib("Buku Dua", author="Penulis Dua", language="Inggris", isbn="978-222")
    base_time = datetime(2026, 12, 16, 1, 0, tzinfo=UTC)
    BibliographicRecord.objects.filter(pk=b1.pk).update(updated_at=base_time)
    BibliographicRecord.objects.filter(pk=b2.pk).update(updated_at=base_time + timedelta(hours=1))

    first = parse(client.get("/oai/", {"verb": "ListRecords", "metadataPrefix": "oai_dc"}))
    records = first.findall(f"{{{OAI}}}ListRecords/{{{OAI}}}record")
    assert len(records) == 1
    header = records[0].find(f"{{{OAI}}}header")
    assert header.findtext(f"{{{OAI}}}identifier") == f"oai:libsys:bib:{b1.pk}"
    assert header.findtext(f"{{{OAI}}}datestamp") == "2026-12-16T01:00:00Z"
    dc = records[0].find(f"{{{OAI}}}metadata/{{{OAI_DC}}}dc")
    assert dc.findtext(f"{{{DC}}}title") == "Buku Satu"
    assert "978-111" in " ".join(x.text or "" for x in dc.findall(f"{{{DC}}}identifier"))
    token = first.findtext(f"{{{OAI}}}ListRecords/{{{OAI}}}resumptionToken")
    assert token

    second = parse(client.get("/oai/", {"verb": "ListRecords", "resumptionToken": token}))
    records2 = second.findall(f"{{{OAI}}}ListRecords/{{{OAI}}}record")
    assert len(records2) == 1
    assert records2[0].findtext(f"{{{OAI}}}header/{{{OAI}}}identifier") == f"oai:libsys:bib:{b2.pk}"
    last_token = second.find(f"{{{OAI}}}ListRecords/{{{OAI}}}resumptionToken")
    assert last_token is not None and not (last_token.text or "")

    tampered = parse(client.get("/oai/", {"verb": "ListRecords", "resumptionToken": token + "x"}))
    assert error_code(tampered) == "badResumptionToken"

    missing_prefix = parse(client.get("/oai/", {"verb": "ListRecords"}))
    assert error_code(missing_prefix) == "badArgument"
    wrong_prefix = parse(client.get("/oai/", {"verb": "ListRecords", "metadataPrefix": "marc21"}))
    assert error_code(wrong_prefix) == "cannotDisseminateFormat"


@pytest.mark.django_db
def test_from_until_filter_and_empty_list(client):
    b1 = make_bib("Lama")
    b2 = make_bib("Baru")
    BibliographicRecord.objects.filter(pk=b1.pk).update(
        updated_at=datetime(2026, 1, 1, 0, 0, tzinfo=UTC)
    )
    BibliographicRecord.objects.filter(pk=b2.pk).update(
        updated_at=datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    )
    result = parse(client.get("/oai/", {
        "verb": "ListIdentifiers", "metadataPrefix": "oai_dc",
        "from": "2026-05-01", "until": "2026-06-01",
    }))
    ids = [h.findtext(f"{{{OAI}}}identifier") for h in result.findall(f"{{{OAI}}}ListIdentifiers/{{{OAI}}}header")]
    assert ids == [f"oai:libsys:bib:{b2.pk}"]

    empty = parse(client.get("/oai/", {
        "verb": "ListIdentifiers", "metadataPrefix": "oai_dc", "from": "2030-01-01",
    }))
    assert error_code(empty) == "noRecordsMatch"
    invalid = parse(client.get("/oai/", {
        "verb": "ListRecords", "metadataPrefix": "oai_dc", "from": "bukan-tanggal",
    }))
    assert error_code(invalid) == "badArgument"


@pytest.mark.django_db
def test_get_record_escapes_xml_and_validates_identifier(client):
    bib = make_bib('Judul <A> & "B"')
    ident = f"oai:libsys:bib:{bib.pk}"
    root = parse(client.get("/oai/", {
        "verb": "GetRecord", "identifier": ident, "metadataPrefix": "oai_dc",
    }))
    record = root.find(f"{{{OAI}}}GetRecord/{{{OAI}}}record")
    assert record is not None
    dc = record.find(f"{{{OAI}}}metadata/{{{OAI_DC}}}dc")
    assert dc.findtext(f"{{{DC}}}title") == 'Judul <A> & "B"'
    assert dc.findtext(f"{{{DC}}}creator") == "Penulis"

    missing_id = parse(client.get("/oai/", {"verb": "GetRecord", "metadataPrefix": "oai_dc"}))
    assert error_code(missing_id) == "badArgument"
    unknown = parse(client.get("/oai/", {
        "verb": "GetRecord", "identifier": "oai:libsys:bib:99999", "metadataPrefix": "oai_dc",
    }))
    assert error_code(unknown) == "idDoesNotExist"
    malformed = parse(client.get("/oai/", {
        "verb": "GetRecord", "identifier": "bukan-identifier", "metadataPrefix": "oai_dc",
    }))
    assert error_code(malformed) == "idDoesNotExist"
    bad_prefix = parse(client.get("/oai/", {
        "verb": "GetRecord", "identifier": ident, "metadataPrefix": "marc21",
    }))
    assert error_code(bad_prefix) == "cannotDisseminateFormat"


@pytest.mark.django_db
def test_get_record_checks_identifier_before_metadata_prefix(client):
    missing_identifier = parse(client.get("/oai/", {
        "verb": "GetRecord", "metadataPrefix": "marc21",
    }))
    assert error_code(missing_identifier) == "badArgument"
    missing_both = parse(client.get("/oai/", {"verb": "GetRecord"}))
    assert error_code(missing_both) == "badArgument"


@pytest.mark.django_db
def test_error_request_has_no_attributes_for_bad_verb_and_bad_argument(client):
    bad_verb = parse(client.get("/oai/", {"verb": "TidakAda"}))
    assert error_code(bad_verb) == "badVerb"
    assert bad_verb.find(f"{{{OAI}}}request").attrib == {}

    bad_arg = parse(
        client.get("/oai/", {"verb": "ListRecords", "metadataPrefix": "oai_dc", "from": "bukan"})
    )
    assert error_code(bad_arg) == "badArgument"
    assert bad_arg.find(f"{{{OAI}}}request").attrib == {}

    ok = parse(client.get("/oai/", {"verb": "Identify"}))
    assert ok.find(f"{{{OAI}}}request").attrib.get("verb") == "Identify"


@pytest.mark.django_db
@override_settings(OAI_PAGE_SIZE=1)
def test_argument_validation_duplicates_illegal_and_exclusive_token(client):
    make_bib("Satu")
    make_bib("Dua")
    dup_verb = parse(client.get("/oai/?verb=Identify&verb=ListRecords"))
    assert error_code(dup_verb) == "badVerb"
    assert dup_verb.find(f"{{{OAI}}}request").attrib == {}

    illegal = parse(client.get("/oai/", {"verb": "Identify", "foo": "bar"}))
    assert error_code(illegal) == "badArgument"
    from_only = parse(client.get("/oai/", {"verb": "Identify", "from": "2026-01-01"}))
    assert error_code(from_only) == "badArgument"
    dup_arg = parse(client.get("/oai/?verb=ListRecords&metadataPrefix=oai_dc&metadataPrefix=oai_dc"))
    assert error_code(dup_arg) == "badArgument"

    first = parse(client.get("/oai/", {"verb": "ListRecords", "metadataPrefix": "oai_dc"}))
    token = first.findtext(f"{{{OAI}}}ListRecords/{{{OAI}}}resumptionToken")
    assert token
    extra = parse(client.get("/oai/", {
        "verb": "ListRecords", "resumptionToken": token, "metadataPrefix": "oai_dc",
    }))
    assert error_code(extra) == "badArgument"
    empty_token = parse(client.get("/oai/", {"verb": "ListRecords", "resumptionToken": ""}))
    assert error_code(empty_token) == "badResumptionToken"


@pytest.mark.django_db
def test_strict_dates_granularity_and_from_after_until(client):
    make_bib()
    reversed_range = parse(client.get("/oai/", {
        "verb": "ListRecords", "metadataPrefix": "oai_dc",
        "from": "2026-06-01", "until": "2026-01-01",
    }))
    assert error_code(reversed_range) == "badArgument"
    mixed = parse(client.get("/oai/", {
        "verb": "ListRecords", "metadataPrefix": "oai_dc",
        "from": "2026-01-01", "until": "2026-06-01T00:00:00Z",
    }))
    assert error_code(mixed) == "badArgument"
    offset = parse(client.get("/oai/", {
        "verb": "ListRecords", "metadataPrefix": "oai_dc",
        "from": "2026-01-01T00:00:00+07:00",
    }))
    assert error_code(offset) == "badArgument"
    spaced = parse(client.get("/oai/", {
        "verb": "ListRecords", "metadataPrefix": "oai_dc",
        "from": "2026-01-01 00:00:00",
    }))
    assert error_code(spaced) == "badArgument"


@pytest.mark.django_db
def test_xml_control_chars_are_stripped_from_metadata(client):
    bib = make_bib("Judul\x0bAman", summary="Isi\x0cok")
    root = parse(client.get("/oai/", {
        "verb": "GetRecord",
        "identifier": f"oai:libsys:bib:{bib.pk}",
        "metadataPrefix": "oai_dc",
    }))
    dc = root.find(f"{{{OAI}}}GetRecord/{{{OAI}}}record/{{{OAI}}}metadata/{{{OAI_DC}}}dc")
    assert dc.findtext(f"{{{DC}}}title") == "JudulAman"
    assert dc.findtext(f"{{{DC}}}description") == "Isiok"


@pytest.mark.django_db
def test_very_long_identifier_returns_xml_id_does_not_exist(client):
    identifier = "oai:libsys:bib:" + "9" * 5000
    response = client.get("/oai/", {
        "verb": "GetRecord", "identifier": identifier, "metadataPrefix": "oai_dc",
    })
    root = parse(response)
    assert error_code(root) == "idDoesNotExist"


@pytest.mark.django_db
def test_identify_default_admin_email_valid_and_oai_app_installed(client):
    from django.apps import apps

    assert apps.is_installed("oai")
    make_bib()
    root = parse(client.get("/oai/", {"verb": "Identify"}))
    emails = [e.text or "" for e in root.findall(f"{{{OAI}}}Identify/{{{OAI}}}adminEmail")]
    assert emails
    for email in emails:
        local, _, domain = email.partition("@")
        assert local and domain and "." in domain and " " not in email


@pytest.mark.django_db
@override_settings(OAI_PAGE_SIZE=2)
def test_keyset_pagination_stable_and_empty_final_token(client):
    created = [make_bib(f"Buku {i}") for i in range(5)]
    base_time = datetime(2026, 12, 16, 1, 0, tzinfo=UTC)
    for i, bib in enumerate(created):
        BibliographicRecord.objects.filter(pk=bib.pk).update(
            updated_at=base_time + timedelta(minutes=i)
        )
    first = parse(client.get("/oai/", {"verb": "ListRecords", "metadataPrefix": "oai_dc"}))
    ids_first = [h.findtext(f"{{{OAI}}}identifier") for h in first.findall(f"{{{OAI}}}ListRecords/{{{OAI}}}record/{{{OAI}}}header")]
    assert ids_first == [f"oai:libsys:bib:{created[0].pk}", f"oai:libsys:bib:{created[1].pk}"]
    token = first.findtext(f"{{{OAI}}}ListRecords/{{{OAI}}}resumptionToken")

    # Edit record yang sudah lewat cursor; record setelah cursor tidak boleh terlewat.
    BibliographicRecord.objects.filter(pk=created[0].pk).update(
        updated_at=base_time + timedelta(minutes=10)
    )
    second = parse(client.get("/oai/", {"verb": "ListRecords", "resumptionToken": token}))
    ids_second = [h.findtext(f"{{{OAI}}}identifier") for h in second.findall(f"{{{OAI}}}ListRecords/{{{OAI}}}record/{{{OAI}}}header")]
    assert f"oai:libsys:bib:{created[2].pk}" in ids_second
    assert f"oai:libsys:bib:{created[3].pk}" in ids_second
    token2 = second.findtext(f"{{{OAI}}}ListRecords/{{{OAI}}}resumptionToken")
    assert token2
    last = parse(client.get("/oai/", {"verb": "ListRecords", "resumptionToken": token2}))
    last_token = last.find(f"{{{OAI}}}ListRecords/{{{OAI}}}resumptionToken")
    assert last_token is not None
    assert not (last_token.text or "")


@pytest.mark.django_db
@override_settings(OAI_PAGE_SIZE=1)
def test_empty_continuation_returns_bad_resumption_token(client):
    make_bib("Satu")
    second = make_bib("Dua")
    first = parse(client.get("/oai/", {"verb": "ListRecords", "metadataPrefix": "oai_dc"}))
    token = first.findtext(f"{{{OAI}}}ListRecords/{{{OAI}}}resumptionToken")
    BibliographicRecord.objects.filter(pk=second.pk).delete()
    response = parse(client.get("/oai/", {"verb": "ListRecords", "resumptionToken": token}))
    assert error_code(response) == "badResumptionToken"


@pytest.mark.django_db
def test_set_argument_returns_no_set_hierarchy(client):
    make_bib()
    root = parse(client.get("/oai/", {
        "verb": "ListRecords", "metadataPrefix": "oai_dc", "set": "sains",
    }))
    assert error_code(root) == "noSetHierarchy"


@pytest.mark.django_db
@override_settings(OAI_PAGE_SIZE=1)
def test_expired_resumption_token_is_rejected(client):
    make_bib("Satu")
    make_bib("Dua")
    old_epoch = time.time() - 90000
    with patch("django.core.signing.time.time", return_value=old_epoch):
        token = signing.dumps(
            {
                "verb": "ListRecords",
                "metadataPrefix": "oai_dc",
                "from": "",
                "until": "",
                "set": "",
                "last_updated": datetime(2026, 1, 1, tzinfo=UTC).isoformat(),
                "last_id": 1,
            },
            salt="oai-pmh-token",
        )
    response = parse(client.get("/oai/", {"verb": "ListRecords", "resumptionToken": token}))
    assert error_code(response) == "badResumptionToken"
