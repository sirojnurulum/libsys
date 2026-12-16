# LibSys Digital E-Book Collection Implementation Plan (Plan 3)

> **For agentic workers:** Use TDD (RED→GREEN) per task. Steps use checkbox tracking.

**Goal:** Add Phase 1 digital e-book collection: staff upload/manage private PDF/EPUB assets and in-library CIDR rules; patrons login from inside the library network can read streaming e-books with watermark, without any public/download URL.

**Architecture:** New Django app `digital` owning `AllowedNetwork` and `EbookAsset`. Files live in private local storage (`private_media/`, never routed publicly). Access check combines authenticated patron, in-library client IP (trusted-proxy aware), short-lived signed stream token, and inline-only FileResponse. PDF uses browser inline viewer; EPUB text is parsed server-side with stdlib zip/xml/html parser. Staff management is server-rendered Django templates + forms.

**Tech Stack:** Django 5.2, PostgreSQL, existing templates/CSS, qrcode already installed; stdlib `ipaddress`, `zipfile`, `xml.etree`, `html.parser`.

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md`

## Global Constraints

- UI/pesan Bahasa Indonesia; kode/identifier English.
- `EbookAsset.allow_download` default False and never expose a download endpoint; stream responses use `Content-Disposition: inline`, `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`.
- E-book access requires: logged-in patron (non-staff without Patron = 403), published asset, request client IP inside an active `AllowedNetwork` CIDR, and for stream endpoint a valid short-lived signed token bound to user+asset.
- No public URL for stored files; `MEDIA_URL` must not be routed.
- Client IP uses `REMOTE_ADDR`; only trust `X-Real-IP` when `REMOTE_ADDR` belongs to `TRUSTED_PROXY_CIDRS` (default loopback only).
- Every interactive HTML element needs stable `data-testid`; labels for inputs.
- TDD: test fails first, then minimal implementation; ruff clean; no commit/push unless explicitly requested.

## Review Focus

1. **Network bypass** — spoofed `X-Real-IP` from untrusted remote must be ignored; missing CIDR config must deny by default; stream endpoint must re-check network, not rely only on viewer page.
2. **Token/IDOR bypass** — tampered, expired, or other-user token must fail; non-patron staff must not read.
3. **Private file exposure** — `/media/`, `/private-media/` must 404; streaming response must never be attachment.
4. **Upload validation** — non PDF/EPUB extension rejected cleanly, private file saved, draft e-book not readable.
5. **EPUB/PDF safety** — malformed EPUB handled cleanly (no 500/XXE), HTML scripts stripped.

---

### Task 1: Models, Private Storage, CIDR Access Service

**Files:** `digital/__init__.py`, `digital/apps.py`, `digital/models.py`, `digital/access.py`, migration, `libsys/settings.py`, `.gitignore`, `tests/test_digital_access.py`.

- `AllowedNetwork`: label, cidr (CharField unique, validated with `ipaddress.ip_network(strict=False)`), is_active default True, timestamps.
- `EbookAsset`: title, author, publisher, publication_year null, isbn, description, category (umum/referensi/jurnal_ilmiah/anak), format (pdf/epub), file FileField(upload_to="ebooks/"), access_scope default `in_library_only` (only choice for now), allow_download BooleanField default False editable=False, is_published default False, uploaded_by FK User null SET_NULL, timestamps.
- Settings: `MEDIA_ROOT = BASE_DIR / "private_media"`, `MEDIA_URL = "/private-media/"` (not routed), `TRUSTED_PROXY_CIDRS = env("TRUSTED_PROXY_CIDRS", "127.0.0.1/32,::1/128")`, app `digital` in INSTALLED_APPS. `.gitignore` add `private_media/`.
- `digital/access.py`: `client_ip(request) -> str`, `is_in_library_network(ip: str) -> bool`, `patron_in_library(request) -> bool`. Default deny if no active networks. Tests: allowed/denied CIDR, default deny, trusted proxy X-Real-IP accepted, untrusted proxy spoof ignored.

### Task 2: Staff E-Book Management + Network Settings

**Files:** `digital/forms.py`, `digital/views.py`, `digital/urls.py`, templates `staff/ebook_list.html`, `staff/ebook_form.html`, `staff/network_list.html`, modify `core/roles.py`, `templates/staff/base.html`, `tests/test_digital_staff.py`.

- Permissions: Pustakawan gets all `digital` perms; Admin all. `staff_ebook_list` `/staf/ebook/` perm `digital.view_ebookasset`; create `/staf/ebook/baru/`, edit `/staf/ebook/<pk>/ubah/`, delete POST `/staf/ebook/<pk>/hapus/` (perms add/change/delete), network list/create/delete `/staf/ebook/jaringan/` (`digital.*_allowednetwork`). Nav link E-book gated.
- Upload form validates extension `.pdf` -> format pdf, `.epub` -> format epub (reject mismatch with Indonesian error), required title/file; save sets uploaded_by; audit log `ebook.create`/`ebook.update`/`ebook.delete` and `network.create`/`network.delete`.
- Tests: 403 without perm; Pustakawan/perm user can create PDF/EPUB, reject `.exe`, edit/publish, delete; network CIDR validation and create/delete.

### Task 3: Public E-Book Catalog + In-Library Reader + Watermark + Stream

**Files:** `digital/signing.py` (or access.py), `digital/views.py` append, `digital/urls.py`, `templates/ebook/list.html`, `detail.html`, `viewer.html`, modify `libsys/urls.py`, `templates/patrons/base.html`, `tests/test_digital_reader.py`.

- Public `/ebook/` list published assets; `/ebook/<pk>/` detail (published only else 404; unavailable message/outside network).
- `/ebook/<pk>/baca/` login required; must be Patron else 403; must be in library network else 403 with "E-book hanya dapat diakses dari komputer di dalam perpustakaan."; sets short-lived signed token (`django.core.signing.dumps({"ebook_id", "user_id"} salt="ebook-stream", max_age 300`) exposed to template; viewer shows watermark patron.member_no + full_name repeating; PDF iframe points to stream URL with `#toolbar=0&navpanes=0`; EPUB displays parsed chapters server-side.
- `/ebook/<pk>/stream/?token=...`: validates token, same user, network check, published; returns `FileResponse(open file)"rb")` with inline content type application/pdf or application/epub+zip, `Content-Disposition: inline; filename="..."`, `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff`. Invalid/tampered/expired/wrong-user -> 403. No download endpoint.
- EPUB parser `digital/epub.py`: stdlib zipfile+xml; parse container.xml -> opf -> spine -> xhtml text via HTMLParser skipping script/style; return list of chapter strings; malformed raises `EpubError` caught in viewer to show error message (no 500). Limit chapter/body sizes reasonably.
- Templates include testids (`ebook-list`, `ebook-detail`, `ebook-read-button`, `ebook-viewer`, `ebook-watermark`, `ebook-content`, `ebook-error`); nav E-book link on public nav.
- Tests: list/detail public; draft hidden; anonymous reader redirects `/masuk/`; patron outside CIDR 403; patron inside CIDR 200 viewer contains watermark and stream URL; staff non-patron 403; stream valid inline headers/bytes, invalid/wrong-user/tampered/expired token 403, outside network 403, public media URL 404; EPUB parser/viewer works and malformed EPUB handled.

### Task 4: Integration, Seed, Final Verification

- Update `seed_demo` to add demo ebook? Optional: create AllowedNetwork 127.0.0.0/8 only if none? Better not auto-add network to avoid weakening default; maybe seed adds loopback network for dev? Spec says default deny by admin. For dev `make seed` maybe add `127.0.0.0/8`; but could be security surprise. Keep seed not adding CIDR; document admin config.
- Run full suite, ruff, manage check, makemigrations check; fresh Code Reviewer subagent review; fix Critical/Important with TDD; report.
