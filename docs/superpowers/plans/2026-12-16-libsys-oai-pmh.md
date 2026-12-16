# LibSys OAI-PMH / Dublin Core Implementation Plan (Plan 9)

**Goal:** Menyediakan endpoint OAI-PMH 2.0 sederhana (`oai_dc`) untuk memanen metadata katalog LibSys.

**Scope:** App `oai`, endpoint `/oai/` (GET/POST), verb Identify, ListMetadataFormats, ListSets (noSetHierarchy), ListIdentifiers, ListRecords, GetRecord; filter `from`/`until`; paginasi `resumptionToken` bertanda tangan; error OAI standar; pengujian TDD.

**Tech Stack:** Django 5.2, Python stdlib `xml.etree.ElementTree`, `django.core.signing`.

**Aturan:** TDD RED→GREEN; Bahasa Indonesia untuk pesan error; kode/identifier English; tanpa commit/push kecuali diminta; pertahankan komentar Bahasa Indonesia yang ada.
