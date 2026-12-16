# LibSys Core ILS Implementation Plan (Plan 1)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the first working core of LibSys: Django foundation, audit/RBAC, catalog, staff-registered patrons, data-driven circulation with admin fine settings and privacy anonymization, and public OPAC/patron account.

**Architecture:** Modular Django monolith (`core`, `catalog`, `patrons`, `circulation`) with server-rendered templates. All business rules live in service functions and pure rule functions, not views. PostgreSQL is required. This plan produces testable software on its own; later plans add Excel/QR, reports, notifications, digital e-books, kiosk, and Docker deployment.

**Tech Stack:** Python 3.12+, Django 5.2 LTS, PostgreSQL 16, psycopg 3, Django Templates + HTMX + Tailwind CSS (local compiled CSS, no CDN), pytest + pytest-django + factory_boy + Hypothesis, ruff, pyright/mypy.

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md`

## Global Constraints

- UI copy and labels in **Bahasa Indonesia**; code, comments, identifiers in English.
- Money is stored as integer cents (`*_cents`), never float. Forms display/accept whole rupiah and convert ×100.
- Store timestamps in UTC (`USE_TZ=True`); display in `Asia/Jakarta` (`TIME_ZONE="Asia/Jakarta"`); business date uses `timezone.localdate(now)`.
- Bibliographic record and physical `Item` are separate models.
- Loan rules and fine rates are data-driven via `LoanPolicy`; never hardcode them in views/templates.
- Checkout/check-in accept an idempotency key; duplicate key must not create a second transaction.
- Fine formula: `min(cap, max(0, overdue_days - grace_days) * daily_rate_cents * multiplier)`; `cap == 0` means no cap.
- Due date counts `loan_days` open (non-holiday) days after checkout date.
- Patron registration is staff-only; no self-registration.
- Reading history is exposed only when `Patron.history_retention_opt_in` is true.
- Returned loan with no unpaid fine for a non-opt-in patron must have `patron` set to `NULL`.
- Staff actions on critical data (`patron.register`, fine policy change, restriction, payment, checkout, check-in, renewal) must write `AuditLog`.
- Every interactive HTML element needs a stable `data-testid`; form inputs need labels.
- Repo rule: **do not run `git commit` or `git push` unless the user explicitly asks.** Task checkpoints are tests, not commits.
- Do not run destructive/mutating SQL against non-test databases. Tests use the local test database only.

## Review Focus

1. **Duplicate/retried scan** — same idempotency key must return the original loan and never create a duplicate loan or fine (tests in Task 6 and Task 8).
2. **Timezone and holiday boundary** — late/on-time decision and due date use `Asia/Jakarta` business dates and skip holidays, not UTC timestamps (tests in Task 5).
3. **Privacy leak after return** — non-opt-in patron's returned loan with no unpaid fine must lose its patron link; a patron with opt-in keeps history; paying a previously unpaid fine anonymizes then (tests in Task 8 and Task 10).
4. **Concurrent/duplicate checkout of one item** — database partial unique constraint + row lock must prevent two open loans for the same item (tests in Task 5 and Task 6).
5. **Money/cap/grace/multiplier edge values** — zero grace, zero cap, large days and multiplier produce exact integer cents, never negative or over cap when cap > 0 (Hypothesis test in Task 5).

---

### Task 1: Project Scaffold, Settings, Base Template, Health Check

**Files:**
- Create: `requirements.txt`, `requirements-dev.txt`, `pyproject.toml`, `.env.example`, `.gitignore`, `docker-compose.yml`, `manage.py`
- Create: `libsys/__init__.py`, `libsys/settings.py`, `libsys/urls.py`, `libsys/wsgi.py`, `libsys/asgi.py`
- Create: `core/__init__.py`, `core/apps.py`, `core/views.py`, `core/migrations/__init__.py`
- Create: `templates/base.html`, `static/css/app.css`
- Create: `tests/__init__.py`, `tests/conftest.py`, `tests/test_health.py`

**Interfaces:**
- Consumes: nothing.
- Produces: Django project `libsys`, app `core`, `core.views.healthz(request) -> JsonResponse`, setting `STAFF_LOGIN_URL = "/staf/login/"`, setting `HOLD_SHELF_DAYS` (env `HOLD_SHELF_DAYS`, default `3`), test fixture convention `pytest` from repo root.

- [ ] **Step 1: Create scaffold and configuration.**

`requirements.txt`:
```text
Django>=5.2,<6.0
psycopg[binary]>=3.2
```
`requirements-dev.txt`:
```text
-r requirements.txt
pytest
pytest-django
factory_boy
hypothesis
ruff
pyright
```
`pyproject.toml` sets `DJANGO_SETTINGS_MODULE = "libsys.settings"` under `[tool.pytest.ini_options]`, ruff `line-length = 100`, `target-version = "py312"`, and pyright `typeCheckingMode = "basic"`.
`docker-compose.yml` defines a local `postgres:16` service with database/user/password `libsys` and port `5432`.
`settings.py` reads env vars with a tiny helper `env(name: str, default: str | None = None) -> str`; defaults DB host `localhost`, port `5432`, DB/user/password `libsys`. Set `TIME_ZONE = "Asia/Jakarta"`, `USE_TZ = True`, `LANGUAGE_CODE = "id"`, `STATICFILES_DIRS = [BASE_DIR / "static"]`, `TEMPLATES[0]["DIRS"] = [BASE_DIR / "templates"]`, `LOGIN_URL = "/masuk/"`, `LOGIN_REDIRECT_URL = "/akun/"`, `STAFF_LOGIN_URL = "/staf/login/"`, `HOLD_SHELF_DAYS = int(env("HOLD_SHELF_DAYS", "3"))`.
Use local `static/css/app.css` (Tailwind standalone CLI build output); no CDN links.
`.gitignore` must ignore `.env`, `__pycache__/`, `.pytest_cache/`, `.venv/`, `db.sqlite3`, `staticfiles/`.

- [ ] **Step 2: Add health view, URL, and base template.**

`core/views.py`:
```python
def healthz(request):
    return JsonResponse({"status": "ok"})
```
Wire `/healthz/` in `libsys/urls.py` and include Django admin at `/admin/` for now. `templates/base.html` loads `{% static 'css/app.css' %}`, has `lang="id"`, skip link, and `{% block content %}`.

- [ ] **Step 3: Write failing test.**

```python
# tests/test_health.py
import pytest

@pytest.mark.django_db
def test_healthz_returns_ok(client):
    response = client.get("/healthz/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
```
`tests/conftest.py` can stay empty initially.

- [ ] **Step 4: Run test to verify it fails then passes.**

Run: `pytest tests/test_health.py -v`
Expected before wiring: FAIL (`404 != 200`). After implementation: PASS.
Also run: `python manage.py check` → `System check identified no issues`.

---

### Task 2: Audit Log, Roles/RBAC, Staff Guard and Staff Base

**Files:**
- Create: `core/models.py`, `core/audit.py`, `core/roles.py`, `core/decorators.py`
- Create: `core/management/__init__.py`, `core/management/commands/__init__.py`, `core/management/commands/setup_roles.py`
- Create: `core/migrations/0001_initial.py`
- Create: `templates/staff/base.html`, `templates/registration/login.html`
- Create: `tests/test_core.py`
- Modify: `libsys/settings.py` (register `core` in `INSTALLED_APPS`), `core/views.py`, `libsys/urls.py`

**Interfaces:**
- Consumes: Django auth User/Groups/Permissions.
- Produces: `core.models.AuditLog`; `core.audit.log_action(*, actor, action: str, entity, metadata: dict | None = None) -> AuditLog`; `core.roles.ensure_roles() -> dict[str, Group]`; `core.decorators.staff_required` and `core.decorators.staff_permission_required(perm: str)`; staff login `/staf/login/`, staff home `/staf/`; group names `Admin`, `Pustakawan`, `Petugas Sirkulasi`, `Petugas Kiosk`, `Anggota`.

- [ ] **Step 1: Define AuditLog model and helper.**

```python
class AuditLog(models.Model):
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=100)
    entity_type = models.CharField(max_length=100)
    entity_id = models.CharField(max_length=64)
    metadata = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)
```
`log_action` sets `entity_type = f"{entity._meta.app_label}.{entity._meta.model_name}"`, `entity_id = str(entity.pk)`, creates the row. Never log secrets/passwords.

- [ ] **Step 2: Define roles and staff guards.**

`ensure_roles()` uses `Group.objects.get_or_create` and `Permission.objects.get(codename=...)`, clears then sets permissions for each known group so reruns are idempotent. Mapping:
- `Admin`: all permissions across project apps/models.
- `Pustakawan`: catalog CRUD, patron add/change/view, audit view.
- `Petugas Sirkulasi`: circulation CRUD, patron view, catalog view, audit view.
- `Petugas Kiosk`: audit view only (kiosk permissions added in kiosk plan).
- `Anggota`: no staff model permissions.
`setup_roles` management command calls `ensure_roles()`.

`staff_required`: anonymous → redirect to `settings.STAFF_LOGIN_URL` with `next`; authenticated non-staff → raise `PermissionDenied` (403). `staff_permission_required(perm)` wraps `staff_required` plus `user.has_perm(perm)` else 403.

Staff home `/staf/` uses `staff_required`, renders `templates/staff/base.html` with nav placeholders for later modules. Staff login uses `LoginView` `template_name="registration/login.html"`, redirects to `/staf/`.

- [ ] **Step 3: Write tests.**

`tests/test_core.py` covers:
```python
def test_log_action_records_entity_and_metadata(django_user_model):
    user = django_user_model.objects.create_user("staff", password="x")
    obj = django_user_model.objects.create_user("target", password="x")
    entry = log_action(actor=user, action="user.update", entity=obj, metadata={"field": "email"})
    assert entry.actor == user
    assert entry.action == "user.update"
    assert entry.entity_type == "auth.user"
    assert entry.entity_id == str(obj.pk)
    assert entry.metadata == {"field": "email"}

def test_ensure_roles_is_idempotent_and_maps_admin():
    ensure_roles(); ensure_roles()
    assert Group.objects.filter(name="Admin").count() == 1
    assert Group.objects.get(name="Admin").permissions.count() > 0
```
Also test anonymous `/staf/` redirects to `/staf/login/`, authenticated non-staff gets 403, staff gets 200; `staff_permission_required("core.view_auditlog")` denies staff without permission and allows user with it.

- [ ] **Step 4: Run tests.**

Run: `pytest tests/test_core.py -v` → PASS. `python manage.py makemigrations --check --dry-run` → no changes.

---

### Task 3: Catalog Models, Full-Text Search, Admin

**Files:**
- Create: `catalog/__init__.py`, `catalog/apps.py`, `catalog/models.py`, `catalog/search.py`, `catalog/admin.py`, `catalog/migrations/__init__.py`, `catalog/migrations/0001_initial.py`
- Create: `tests/test_catalog.py`
- Modify: `libsys/settings.py`, `core/roles.py` if permission codenames differ

**Interfaces:**
- Consumes: `core.audit.log_action`.
- Produces: `catalog.models.BibliographicRecord`, `catalog.models.Item`, `catalog.search.search_records(query: str) -> QuerySet[BibliographicRecord]`. `Item.Status` values `available`, `on_loan`, `on_hold_shelf`, `in_transit`, `missing`, `lost`, `damaged`, `processing`. `Item.Type` values `book`, `journal`, `multimedia`.

- [ ] **Step 1: Define models.**

`BibliographicRecord`: `title` (max 255), `author` (max 255, blank), `publisher` (blank), `publication_year` (PositiveSmallIntegerField null/blank), `language` (max 32, blank), `isbn` (max 32, blank, db_index), `subjects` (TextField blank), `ddc` (max 32, blank), `summary` (TextField blank), `cover_url` (URLField blank), `metadata` (JSONField default dict), `search_vector` (`SearchVectorField(null=True, editable=False)`), `created_at`, `updated_at`.
Index: `GinIndex(fields=["search_vector"], name="catalog_bib_search_gin")`.
`Item`: `bib` FK related_name `items`, `barcode` unique, `item_type` choices default `book`, `location_code` (blank), `condition` choices `good`/`fair`/`damaged` default `good`, `status` choices default `available`, `replacement_price_cents` PositiveIntegerField null/blank, `created_at`, `updated_at`.
`BibliographicRecord.save()` updates `search_vector` using PostgreSQL `SearchVector("title", weight="A") + SearchVector("author", weight="B") + SearchVector("subjects") + SearchVector("isbn")`; use `SearchVector(..., config="simple")`.

- [ ] **Step 2: Implement search helper and admin.**

`search_records(query)` strips query; empty → `BibliographicRecord.objects.none()`; otherwise `SearchQuery(query, config="simple")`, filter `search_vector=query`, `order_by("-created_at")` (deterministic enough; add `id` tiebreaker only if needed).
Register both models in Django Admin; `Item` as inline on `BibliographicRecord`; list/search filters for staff usability.

- [ ] **Step 3: Write tests.**

```python
def test_search_records_finds_title_and_ignores_empty_query():
    rec = BibliographicRecord.objects.create(title="Pemrograman Python Modern", author="Budi")
    assert list(search_records("Python")) == [rec]
    assert list(search_records("   ")) == []

def test_item_barcode_unique_and_status_choices():
    rec = BibliographicRecord.objects.create(title="Buku")
    Item.objects.create(bib=rec, barcode="BC-001", item_type="book", status="available")
    with pytest.raises(IntegrityError):
        Item.objects.create(bib=rec, barcode="BC-001")
```
Use `transaction.atomic()` around the duplicate insert in the test.

- [ ] **Step 4: Run tests.**

Run: `pytest tests/test_catalog.py -v` → PASS.

---

### Task 4: Patrons, Manual Restrictions, Staff Registration, Member Login

**Files:**
- Create: `patrons/__init__.py`, `patrons/apps.py`, `patrons/models.py`, `patrons/services.py`, `patrons/forms.py`, `patrons/views.py`, `patrons/urls.py`, `patrons/migrations/__init__.py`, `patrons/migrations/0001_initial.py`
- Create: `templates/patrons/login.html`, `templates/patrons/staff_register.html`
- Create: `tests/test_patrons.py`
- Modify: `libsys/settings.py`, `libsys/urls.py`, `templates/staff/base.html`

**Interfaces:**
- Consumes: `log_action`, `staff_permission_required`.
- Produces: `Patron` (fields: `user` OneToOne auth User `PROTECT` related_name `patron`, `member_no` unique, `full_name`, `email`, `phone`, `category`, `is_active`, `membership_expires_at`, `history_retention_opt_in` default false, timestamps; method `has_active_restriction(on: date) -> bool`); `PatronRestriction` (`patron` related_name `restrictions`, `reason`, `created_by`, `created_at`, `expires_at` null, `revoked_by` null, `revoked_at` null); `Patron.Category` values `general`, `student`, `teacher`; `PatronError(Exception)` with `.code`; `register_patron(*, member_no, full_name, email, phone, category, membership_expires_at, actor, initial_password, history_retention_opt_in=False) -> Patron`; URLs `/masuk/`, `/keluar/`, `/staf/anggota/daftar/`.

- [ ] **Step 1: Define patron models.**

`PatronRestriction` has `related_name="restrictions"` on patron. `has_active_restriction(on)` returns True when any restriction has `revoked_at is None` and (`expires_at is None or expires_at >= on`). `Patron.Category` TextChoices values `general="general"`, `student="student"`, `teacher="teacher"` (labels Indonesian: Umum, Pelajar/Mahasiswa, Guru/Dosen).

- [ ] **Step 2: Implement staff registration service and form/view.**

`register_patron` runs in `transaction.atomic()`: validate `member_no` unique (auth User username and Patron.member_no) and email unique (case-insensitive User email and Patron email); create `User(username=member_no, email=email, is_staff=False, is_active=True)`, `set_password(initial_password)`, create `Patron`, call `log_action(actor=actor, action="patron.register", entity=patron)`. Raise `PatronError(code="duplicate_member_no"|"duplicate_email")` on collisions.
Staff registration view at `/staf/anggota/daftar/` requires `staff_permission_required("patrons.add_patron")`, GET/POST form fields matching service, password input required; success redirects to `/staf/` (or renders success with member_no) and template has `data-testid`s for inputs and submit.

- [ ] **Step 3: Implement member login by member number or email.**

`MemberLoginForm(AuthenticationForm)` accepts `username` label "Nomor anggota atau email", `password`. In `clean()`, resolve identifier to a non-staff active `User` where `username__iexact=identifier` OR `email__iexact=identifier`; if none, raise validation error (`invalid_login`); call `authenticate(self.request, username=resolved.username, password=password)`; if None raise invalid. Use `LoginView` with `form_class=MemberLoginForm`, `template_name="patrons/login.html"`, `redirect_authenticated_user=True`; logout via Django `LogoutView` at `/keluar/` (POST form with CSRF in templates). URLs names `member_login`, `member_logout`; wire in `libsys/urls.py`. Add `django.contrib.auth.backends.ModelBackend` default only.

- [ ] **Step 4: Write tests.**

```python
@pytest.mark.django_db
def test_register_patron_creates_login_and_audit(django_user_model):
    staff = django_user_model.objects.create_user("staf", password="x", is_staff=True)
    patron = register_patron(member_no="M001", full_name="Siti", email="siti@example.id",
        phone="0812", category="general", membership_expires_at=date(2027, 12, 31),
        actor=staff, initial_password="rahasia123")
    assert patron.user.username == "M001"
    assert patron.user.check_password("rahasia123")
    assert AuditLog.objects.filter(action="patron.register", entity_id=str(patron.pk)).exists()

def test_register_duplicate_member_no_raises(...): ...
```
Add tests: login with `M001` and with `siti@example.id` reaches `/akun/` (use a temporary simple `/akun/` view or test redirect status 302 in Task 11? To keep Task 4 testable, define account URL only in Task 11; instead test `client.login`/POST `/masuk/` returns 302 and `_auth_user_id` in session; login wrong password stays 200 with error). Staff registration view requires permission and creates patron; active restriction helper checks expired/revoked/active windows.

- [ ] **Step 5: Run tests.**

Run: `pytest tests/test_patrons.py -v` → PASS.

---

### Task 5: Circulation Models and Pure Rule Functions (Hypothesis)

**Files:**
- Create: `circulation/__init__.py`, `circulation/apps.py`, `circulation/models.py`, `circulation/rules.py`, `circulation/migrations/__init__.py`, `circulation/migrations/0001_initial.py`
- Create: `tests/test_circulation_rules.py`
- Modify: `libsys/settings.py`

**Interfaces:**
- Consumes: `Patron`, `Item`.
- Produces: `LoanPolicy`, `Holiday`, `Loan`, `Hold`, `Fine`, `Payment`; `circulation.rules.calculate_due_date(checkout_date: date, loan_days: int, holidays: set[date]) -> date`; `circulation.rules.compute_late_fine(due_date: date, returned_date: date, policy: LoanPolicy) -> int`.

- [ ] **Step 1: Define models.**

`LoanPolicy`: `patron_category` (choices matching Patron.Category), `item_type` (choices matching Item.Type), `loan_days` PositiveSmallIntegerField, `renewal_days` PositiveSmallIntegerField, `max_items` PositiveSmallIntegerField, `max_renewals` PositiveSmallIntegerField default 0, `fine_per_day_cents` PositiveIntegerField default 0, `fine_multiplier` PositiveSmallIntegerField default 1, `fine_grace_days` PositiveSmallIntegerField default 0, `fine_cap_cents` PositiveIntegerField default 0, `block_fine_threshold_cents` PositiveIntegerField default 0, `block_overdue_count` PositiveSmallIntegerField default 0, `replacement_price_cents` PositiveIntegerField default 0, `block_renew_on_hold` BooleanField default True, timestamps. UniqueConstraint on `(patron_category, item_type)` named `unique_policy_by_category_and_type`. `Meta.permissions = [("can_adjust_fines", "Can adjust fine settings")]`. Validate non-negative via Positive* fields; require `fine_multiplier >= 1` via `MinValueValidator(1)` and migration check constraint optional; `loan_days >= 1`.
`Holiday`: `date` unique, `name`.
`Loan`: `item` FK related_name `loans`, `patron` FK nullable `SET_NULL` related_name `loans`, `checked_out_at` DateTimeField, `due_at` DateField, `returned_at` DateTimeField null blank, `renewal_count` PositiveSmallIntegerField default 0, `checkout_idempotency_key` CharField(max_length=64, unique=True, null=True, blank=True), `return_idempotency_key` CharField(max_length=64, unique=True, null=True, blank=True), timestamps. Property `is_open`. Add `UniqueConstraint(fields=["item"], condition=Q(returned_at__isnull=True), name="one_open_loan_per_item")`.
`Hold`: `bib` FK related_name `holds`, `patron` FK related_name `holds`, `pickup_item` FK Item null blank related_name `pickup_holds`, `status` choices `pending`/`ready`/`fulfilled`/`cancelled`/`expired` default `pending`, `position` PositiveIntegerField, `expires_at` DateField null blank, `fulfilled_loan` OneToOneField Loan null blank `SET_NULL` related_name `fulfilled_hold`, timestamps.
`Fine`: `patron` FK related_name `fines`, `loan` FK Loan null blank related_name `fines`, `reason` choices `late`/`lost`/`damaged`/`manual`, `amount_cents` PositiveIntegerField, `assessed_at` DateTimeField, `paid_at` DateTimeField null blank. Property `outstanding_cents` = `0 if self.paid_at else self.amount_cents`.
`Payment`: `fine` OneToOneField Fine related_name `payment` `PROTECT`, `amount_cents`, `received_by` FK auth User null `SET_NULL`, `created_at`.

- [ ] **Step 2: Implement pure rules.**

`calculate_due_date`: start at `checkout_date`, advance day by day; count days not in `holidays`; return date when count reaches `loan_days`. Raise `ValueError` if `loan_days < 1`.
`compute_late_fine`: `days = max(0, (returned_date - due_date).days)`; `chargeable = max(0, days - policy.fine_grace_days)`; `raw = chargeable * policy.fine_per_day_cents * policy.fine_multiplier`; `return min(policy.fine_cap_cents, raw) if policy.fine_cap_cents > 0 else raw`.

- [ ] **Step 3: Write property tests.**

```python
@given(days=st.integers(min_value=-10, max_value=400), rate=st.integers(0, 100000), mult=st.integers(1, 10),
       grace=st.integers(0, 30), cap=st.integers(0, 10_000_000))
def test_compute_late_fine_properties(days, rate, mult, grace, cap):
    # use SimpleNamespace/unsaved LoanPolicy; returned_date = due_date + days
    # assert result >= 0; if cap > 0 assert result <= cap; result == expected formula
```
Also deterministic tests: returned on due date → 0; grace completely absorbs; holiday due date skipped (e.g., checkout Fri, loan_days=1, Mon holiday → due Tue, where Sat/Sun count as open days because they are not in Holiday table). Test partial unique constraint: inserting second open Loan for same item raises `IntegrityError`; after setting first `returned_at`, inserting a new open Loan succeeds.

- [ ] **Step 4: Run tests.**

Run: `pytest tests/test_circulation_rules.py -v` → PASS.

---

### Task 6: Idempotent Checkout Service and Staff Scan View

**Files:**
- Create: `circulation/services.py`, `circulation/views.py`, `templates/staff/circulation_checkout.html`
- Create: `tests/test_checkout.py`
- Modify: `libsys/urls.py`, `templates/staff/base.html`, `core/roles.py`

**Interfaces:**
- Consumes: `calculate_due_date`, models, `log_action`.
- Produces: `CirculationError(Exception)` with `.code`; `checkout_item(*, item_id: int, member_no: str, actor, idempotency_key: str, now: datetime | None = None) -> Loan`; URL `/staf/sirkulasi/pinjam/` (`name="staff_checkout"`), permission `circulation.add_loan`.

- [ ] **Step 1: Implement `checkout_item`.**

Behavior in order:
1. If a `Loan` already exists with `checkout_idempotency_key == idempotency_key`, return it unchanged.
2. Enter `transaction.atomic()`; lock the `Item` with `select_for_update()` (lookup by id; raise `CirculationError("item_not_found")`).
3. Find patron by `member_no` (with `select_for_update` on Patron); missing → `patron_not_found`.
4. Membership: `patron.is_active` else `patron_inactive`; `patron.membership_expires_at >= today` else `patron_expired`; `patron.has_active_restriction(today)` else `patron_restricted`.
5. Find `LoanPolicy` by `(patron.category, item.item_type)`; missing → `policy_missing`.
6. Blocking: sum `Fine.amount_cents` for `patron` with `paid_at__isnull=True`; if threshold > 0 and sum >= threshold → `fines_blocked`. Count open loans of patron with `due_at < today`; if `block_overdue_count > 0` and count > `block_overdue_count` → `overdue_blocked`.
7. Count open loans of patron; if `>= policy.max_items` → `max_items`.
8. Item must have `status == available` else `item_unavailable`.
9. Check `Hold` with `pickup_item=item`, `status=ready`: if exists for another patron → `item_on_hold`; if for same patron → set hold `status=fulfilled`, `fulfilled_loan=loan` after creating loan.
10. Create `Loan` with `checked_out_at=now or timezone.now()`, `due_at=calculate_due_date(today, policy.loan_days, set(Holiday dates))`, `checkout_idempotency_key=idempotency_key`, `patron=patron`, `item=item`; set `item.status = on_loan`; fulfill matching hold if any; `log_action(actor=actor, action="loan.checkout", entity=loan)`.
Return the loan. Use UTC-aware `now`; if `now` naive, treat as `timezone.make_aware` in tests or require aware (`timezone.is_naive` → raise `ValueError`).

- [ ] **Step 2: Add staff scan view and template.**

`staff_checkout` requires `staff_required` + `circulation.add_loan`; GET shows form with hidden `idempotency_key = uuid4()` and `data-testid`s (`checkout-member-input`, `checkout-barcode-input`, `checkout-submit-button`); POST resolves item by barcode (`Item.objects.get(barcode=...)`, missing → error message), calls `checkout_item` inside `transaction.atomic()`; catches `CirculationError` and shows Indonesian message mapped by code; success shows loan due date. Template extends `templates/staff/base.html`.

- [ ] **Step 3: Write tests.**

Cover:
```python
def test_checkout_is_idempotent(...):
    loan1 = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1")
    loan2 = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1")
    assert loan2.pk == loan1.pk
    assert Loan.objects.filter(item=item, returned_at__isnull=True).count() == 1

def test_checkout_blocks_when_unpaid_fines_reach_threshold(...):
    Fine.objects.create(patron=patron, amount_cents=policy.block_fine_threshold_cents, reason="manual", assessed_at=timezone.now())
    with pytest.raises(CirculationError) as exc:
        checkout_item(...)
    assert exc.value.code == "fines_blocked"
```
Also test active restriction → `patron_restricted`; expired/inactive patron; max items; item not available; due date respects Holiday; audit row created; second different key on same item raises `item_unavailable`; view permission and success. Use `timezone.make_aware(datetime(...))` fixtures.

- [ ] **Step 4: Run tests.**

Run: `pytest tests/test_checkout.py -v` → PASS.

---

### Task 7: Holds Queue and Renewal Services

**Files:**
- Modify: `circulation/services.py`, `tests/test_holds_renewals.py` (create)
- Modify: `core/roles.py` if needed

**Interfaces:**
- Consumes: `Loan`, `Hold`, `LoanPolicy`, `Holiday`, `calculate_due_date`.
- Produces: `place_hold(*, bib_id: int, patron, now: datetime | None = None) -> Hold`; `renew_loan(*, loan_id: int, actor, now: datetime | None = None) -> Loan`. Errors via `CirculationError`.

- [ ] **Step 1: Implement holds.**

`place_hold`: lock patron row; validate `is_active`, not expired, no active restriction; reject existing hold for same `bib` and patron with status in `("pending","ready")` → `duplicate_hold`; reject missing bib → `bib_not_found`; position = `(max existing position among holds for bib with status in ("pending","ready")) or 0) + 1`; create pending hold. Use UTC-aware `now` if supplied for timestamps; no clock dependency beyond `created_at`.
Add `checkout` ready-hold fulfillment already in Task 6; no extra query needed.

- [ ] **Step 2: Implement renewal.**

`renew_loan`: atomic lock loan + item; if `loan.returned_at` not null → `loan_returned`; today = local date; if `today > loan.due_at` → `loan_overdue`; find policy `(patron.category, item.item_type)`, `policy_missing`; if `loan.renewal_count >= policy.max_renewals` → `renewal_limit`; if patron inactive/expired/restricted → same codes; if `policy.block_renew_on_hold` and exists `Hold.objects.filter(bib=loan.item.bib, status__in=("pending","ready")).exclude(patron=loan.patron)` → `renew_blocked_hold`; set `due_at = calculate_due_date(today, policy.renewal_days, holidays)`, increment `renewal_count`, save, `log_action(actor, "loan.renew", loan)`. If `loan.patron is None` → `patron_missing`.

- [ ] **Step 3: Write tests.**

Test queue positions: two holds on same bib get positions 1 then 2; duplicate active hold rejected; expired/inactive/restricted patron rejected. Renewal tests: increments count and extends due date skipping holiday; fails after `max_renewals`; fails overdue; fails when another patron's hold exists and `block_renew_on_hold=True`, succeeds if same patron only or flag false; audit row. Use `freeze`-less explicit `now` timestamps.

- [ ] **Step 4: Run tests.**

Run: `pytest tests/test_holds_renewals.py -v` → PASS.

---

### Task 8: Idempotent Check-in, Late Fine, Hold Shelf, Privacy Anonymization

**Files:**
- Modify: `circulation/services.py`, `circulation/views.py`, `libsys/urls.py`, `templates/staff/base.html`
- Create: `templates/staff/circulation_checkin.html`, `tests/test_checkin.py`

**Interfaces:**
- Consumes: Task 6 `CirculationError`, models, `compute_late_fine`, `log_action`.
- Produces: `CheckinResult` dataclass (`loan: Loan`, `fine: Fine | None`); `checkin_item(*, item_id: int, actor, idempotency_key: str, now: datetime | None = None) -> CheckinResult`; URL `/staf/sirkulasi/kembali/` (`name="staff_checkin"`), permission `circulation.change_loan`.

- [ ] **Step 1: Implement `checkin_item`.**

1. If `Loan.objects.filter(return_idempotency_key=idempotency_key).exists()`, return `CheckinResult(loan=that_loan, fine=that_loan.fines.first())` without changes.
2. `transaction.atomic()`: lock item; find open loan `Loan.objects.select_for_update().select_related("patron").filter(item=item, returned_at__isnull=True).first()`; if none → `CirculationError("no_open_loan")`.
3. `now = now or timezone.now()`, `today = timezone.localdate(now)`; lock patron if not null.
4. Compute fine using policy for patron category + item type and holiday not relevant; `policy_missing` if patron present and no policy; if patron null, fine 0. `fine_amount = compute_late_fine(loan.due_at, today, policy)` with `returned_date=today`. Note: fine days are calendar days late; grace/cap/multiplier from policy.
5. Set `loan.returned_at = now`, `loan.return_idempotency_key = idempotency_key`. If fine_amount > 0 create `Fine(patron=patron, loan=loan, reason="late", amount_cents=fine_amount, assessed_at=now)`. If fine_amount == 0 no Fine row.
6. Item status: find next pending hold for `item.bib` ordered by `position, id` with `select_for_update`; if exists set hold `status="ready"`, `pickup_item=item`, `expires_at = today + timedelta(days=settings.HOLD_SHELF_DAYS)` and item `status=on_hold_shelf`; else item `status=available`.
7. Privacy: if `loan.patron is not None` and `not patron.history_retention_opt_in` and fine_amount == 0 (no unpaid fine on this loan): `loan.patron = None`. (If a fine exists unpaid, keep link until `settle_fine`; Task 10 sets linker null after payment.)
8. Save loan/item/hold, `log_action(actor=actor, action="loan.checkin", entity=loan, metadata={"fine_cents": fine_amount})`.
Return `CheckinResult`.

- [ ] **Step 2: Add staff check-in view/template.**

`staff_checkin`: form barcode + hidden idempotency_key (`data-testid`s `checkin-barcode-input`, `checkin-submit-button`), POST resolves barcode → item id, calls `checkin_item`, renders fine/status message; catches `CirculationError`; requires staff + `circulation.change_loan`. Add link in staff nav.

- [ ] **Step 3: Write tests.**

Cover:
- On-time return sets `returned_at`, item `available`, no Fine, loan patron anonymized for non-opt-in (patron None) and loan row still exists with item/dates (aggregate stats preserved).
- Patron opt-in true keeps patron link after on-time return.
- Late return creates `Fine` with exact cents and leaves patron link while unpaid even if non-opt-in; item available.
- Pending hold: return marks hold `ready`, item `on_hold_shelf`, `pickup_item=item`, `expires_at=today+3 days` (override `settings.HOLD_SHELF_DAYS=3` via `settings` fixture).
- Duplicate check-in with same `idempotency_key` returns same loan, no new fine, no state change (including after item was re-loaned; check key path before locking/status).
- Check-in without open loan raises `no_open_loan`.
- Audit action contains `fine_cents`.

- [ ] **Step 4: Run tests.**

Run: `pytest tests/test_checkin.py -v` → PASS.

---

### Task 9: Staff Fine Settings Page (Rupiah Fields, Multiplier, Audit)

**Files:**
- Create: `circulation/forms.py`, `templates/staff/fine_policy_list.html`, `templates/staff/fine_policy_form.html`
- Create: `tests/test_fine_settings.py`
- Modify: `circulation/views.py`, `libsys/urls.py`, `templates/staff/base.html`

**Interfaces:**
- Consumes: `LoanPolicy`, `log_action`, `staff_permission_required`, `can_adjust_fines`.
- Produces: `FinePolicyForm(forms.ModelForm)`; URLs `/staf/pengaturan-denda/` (`name="fine_policy_list"`) and `/staf/pengaturan-denda/baru/` + `/staf/pengaturan-denda/<int:pk>/ubah/` (`name="fine_policy_edit"`) for create/update; permission `circulation.can_adjust_fines`.

- [ ] **Step 1: Implement rupiah form mapping.**

`FinePolicyForm` includes model fields: `patron_category`, `item_type`, `loan_days`, `renewal_days`, `max_items`, `max_renewals`, `fine_multiplier`, `fine_grace_days`, `block_overdue_count`, `block_renew_on_hold`, and extra form fields `fine_per_day_rupiah`, `fine_cap_rupiah`, `block_fine_threshold_rupiah`, `replacement_price_rupiah` (`IntegerField(min_value=0)`).
`__init__`: set initial rupiah values from instance cents divided by 100 (integer `cents // 100`; cents always multiples of 100 from this UI). `clean`: validate `fine_multiplier >= 1`, `loan_days >= 1`, `max_items >= 1`; map rupiah ×100 into model fields in `save()` via `instance.fine_per_day_cents = ...` after validating no duplicate `(patron_category, item_type)` excluding self; raise `ValidationError` on duplicate with Indonesian message.
Form widgets have `data-testid` attributes: `fine-daily-rate-input`, `fine-multiplier-input`, `fine-grace-input`, `fine-cap-input`, `fine-threshold-input`, `fine-overdue-count-input`, `fine-replacement-input`, `fine-policy-submit-button`.

- [ ] **Step 2: Implement list/edit views.**

List view requires `staff_required` + `staff_permission_required("circulation.can_adjust_fines")`; shows all policies with human-readable category/type, rupiah formatting (e.g. `Rp 1.000`), edit link, and "Tambah kebijakan" link. Edit view create/update; on successful save `log_action(actor=request.user, action="loanpolicy.create"|"loanpolicy.update", entity=policy, metadata={"changed": form.changed_data})`; success redirects to list with Indonesian success message. Unauthorized staff gets 403 via guard (not silently redirected). Add nav link "Pengaturan Denda" only when user has perm (check in template or context).

- [ ] **Step 3: Write tests.**

Test with staff user having `can_adjust_fines` permission (via `ensure_roles()` + group or `user.user_permissions.add`):
```python
def test_fine_policy_form_converts_rupiah_to_cents(...):
    response = client.post("/staf/pengaturan-denda/baru/", {
        "patron_category": "general", "item_type": "book",
        "loan_days": 7, "renewal_days": 3, "max_items": 3, "max_renewals": 1,
        "fine_per_day_rupiah": 1000, "fine_multiplier": 2, "fine_grace_days": 1,
        "fine_cap_rupiah": 50000, "block_fine_threshold_rupiah": 25000,
        "block_overdue_count": 2, "replacement_price_rupiah": 100000,
    })
    assert response.status_code == 302
    p = LoanPolicy.objects.get(patron_category="general", item_type="book")
    assert p.fine_per_day_cents == 100000 and p.fine_multiplier == 2
    assert p.fine_cap_cents == 5000000 and p.block_fine_threshold_cents == 2500000
```
Also test GET list shows seeded policy and rupiah, update writes audit metadata, invalid multiplier 0 rejected, duplicate pair rejected, staff lacking `can_adjust_fines` gets 403 on GET/POST.

- [ ] **Step 4: Run tests.**

Run: `pytest tests/test_fine_settings.py -v` → PASS.

---

### Task 10: Manual Restrictions, Full Fine Settlement, Staff Patron Detail

**Files:**
- Modify: `circulation/services.py` (add restriction/payment services), `circulation/views.py`, `patrons/views.py`, `libsys/urls.py`, `templates/staff/base.html`
- Create: `templates/staff/patron_detail.html`, `tests/test_restrictions_payments.py`

**Interfaces:**
- Consumes: `PatronRestriction`, `Fine`, `Payment`, `log_action`.
- Produces: `add_restriction(*, patron_id: int, reason: str, actor, expires_at: date | None = None) -> PatronRestriction`; `revoke_restriction(*, restriction_id: int, actor, now: datetime | None = None) -> PatronRestriction`; `settle_fine(*, fine_id: int, actor, now: datetime | None = None) -> Payment`; staff patron detail URL `/staf/anggota/<str:member_no>/` (`name="staff_patron_detail"`), permissions `patrons.view_patron` for detail and `circulation.change_fine`? Use `circulation.can_adjust_fines` for restriction/payment actions? Keep: restriction actions require `patrons.change_patron`; settlement requires `circulation.change_fine`. Tests grant appropriate perms or Admin group.

- [ ] **Step 1: Implement services.**

`add_restriction`: atomic, ensure patron exists (`patron_not_found`), reason non-empty else `restriction_reason_required`, create restriction with `created_by=actor`, log `restriction.add` metadata reason/expires_at. `revoke_restriction`: lock, if already revoked return unchanged; set `revoked_at=now or timezone.now()`, `revoked_by=actor`, log `restriction.revoke`. `settle_fine`: atomic lock fine; if `fine.paid_at` not null raise `CirculationError("fine_already_paid")`; if `fine.amount_cents <= 0` raise `CirculationError("invalid_fine_amount")`; create `Payment(fine=fine, amount_cents=fine.amount_cents, received_by=actor)`, set `fine.paid_at = now`, log `fine.settle` metadata amount. If `fine.loan and fine.loan.returned_at and not fine.patron.history_retention_opt_in` and no other unpaid fine on that loan (a loan has at most one fine in this phase): set `loan.patron = None`. Return payment.

- [ ] **Step 2: Implement staff patron detail view/template.**

GET shows patron identity/category/expiry/opt-in, active loans with due dates, outstanding fines with "Lunasi" POST button (`data-testid="settle-fine-button"`), active restrictions with "Cabut" POST button, and add-restriction form (reason, optional expires_at date, `data-testid="restriction-reason-input"`, `restriction-submit-button`). POST actions use distinct `action` values or separate URLs; keep simple: `/staf/anggota/<member_no>/restriksi/tambah/`, `/staf/anggota/<member_no>/restriksi/<int:pk>/cabut/`, `/staf/anggota/<member_no>/denda/<int:pk>/lunasi/`; each requires staff + permission, calls service, redirects back. Messages in Indonesian. Do not expose other patrons' data; staff-only.

- [ ] **Step 3: Write tests.**

Cover:
- Add active restriction blocks checkout (`patron_restricted`); expired/revoked restriction does not block; audit rows created.
- `settle_fine` creates Payment, sets `paid_at`, is idempotent by raising `fine_already_paid` on second call, and anonymizes returned non-opt-in loan (`loan.patron is None`) while opt-in patron keeps link.
- After settling blocking fine, checkout succeeds; before settlement it fails `fines_blocked`.
- Patron detail view requires staff permissions, shows active loan/fines/restrictions, POST actions work and redirect; unauthorized staff 403.

- [ ] **Step 4: Run tests.**

Run: `pytest tests/test_restrictions_payments.py -v` → PASS.

---

### Task 11: Public OPAC Search/Facets/Detail and Patron Account

**Files:**
- Modify: `catalog/views.py` (create), `catalog/urls.py` (create), `patrons/views.py`, `patrons/urls.py` (modify), `libsys/urls.py`
- Create: `templates/opac/search.html`, `templates/opac/detail.html`, `templates/patrons/account.html`, `templates/patrons/base.html`
- Create: `tests/test_opac.py`

**Interfaces:**
- Consumes: `search_records`, `BibliographicRecord`, `Item`, `Loan`, `Hold`, `place_hold`, `renew_loan`, `timezone`.
- Produces: URLs `/katalog/` (`name="opac_search"`), `/katalog/<int:pk>/` (`name="opac_detail"`), `/akun/` (`name="member_account"`), `/akun/katalog/<int:bib_id>/reservasi/` (`name="account_reserve"`), `/akun/pinjam/<int:loan_id>/perpanjang/` (`name="account_renew"`).

- [ ] **Step 1: Implement public OPAC views/templates.**

`opac_search(request)`: public (no login). Query params: `q` (search text), `language`, `available` (`"1"`). Base queryset `BibliographicRecord.objects.annotate(available_count=Count("items", filter=Q(items__status=Item.Status.AVAILABLE)))`; apply `search_records(q)` if q stripped non-empty (merge via `queryset.filter(pk__in=search_records(q).values("pk"))`), filter `language` if given, filter `available_count__gt=0` if available == "1". Context includes `records`, `languages = BibliographicRecord.objects.exclude(language="").values_list("language", flat=True).distinct().order_by("language")`, current params. Template has accessible search form (`name="q"`, `data-testid="opac-search-input"`, `opac-search-submit-button`), language/availability selects with `data-testid`s, results with title/author/year/available count, links to detail. Display Indonesian labels ("Ketersediaan: N eksemplar").
`opac_detail(request, pk)` public: record metadata + items grouped/list showing location and availability status (do not need to show barcodes; show "Tersedia" when available else status label); link back to search. Use `get_object_or_404`.

- [ ] **Step 2: Add `/akun/` placeholder in Task 4-compatible form and implement account page/actions.**

`member_account` is `login_required`; gets `patron = getattr(request.user, "patron", None)`; if None raise `PermissionDenied` (staff should use `/staf/`); active loans = `Loan.objects.filter(patron=patron, returned_at__isnull=True).select_related("item__bib").order_by("due_at")`; history = `Loan.objects.filter(patron=patron, returned_at__isnull=False).select_related("item__bib").order_by("-returned_at")` only when `patron.history_retention_opt_in` else `Loan.objects.none()`; outstanding fines = `Fine.objects.filter(patron=patron, paid_at__isnull=True)`; active holds = `Hold.objects.filter(patron=patron, status__in=("pending","ready")).select_related("bib")`. Template `templates/patrons/account.html` shows member info, active loans with due date and renew POST form button (`data-testid="renew-loan-{loan.id}"` static? use `data-testid="renew-loan-button"` per spec list? Avoid dynamic if not stable; use constant `renew-loan-button` inside each form, okay), history section only when opt-in true (and "Riwayat tidak disimpan" note otherwise), fines, holds, search link. For each hold, if status ready show expiry.
`account_renew(request, loan_id)`: POST only (`require_POST`), login_required, 404 if loan not owned by patron or not open; call `renew_loan(loan_id=loan_id, actor=request.user, now=timezone.now())`; catch `CirculationError` → messages.error (Indonesian) then redirect `/akun/`; success message; tests use follow redirect.
`account_reserve(request, bib_id)`: POST only, login_required, patron lookup; call `place_hold(bib_id=bib_id, patron=patron)`; catch error message; redirect `/akun/`. Add "Reservasi" POST button on `opac_detail` for logged-in patron? Optional; at least account holds + detail page can include form when user has patron; test service/views via POST direct. To make flow usable, include on detail `opac_detail` context `can_reserve` and a form to `/katalog/<pk>/reservasi/`? Simpler add URL `/katalog/<int:bib_id>/reservasi/` same `account_reserve` `name="opac_reserve"`; template shows button `data-testid="opac-reserve-button"` if authenticated patron. Keep one URL `/akun/katalog/<int:bib_id>/reservasi/` and have account/hold link? Users can reserve from detail; add URL `/katalog/<int:bib_id>/reservasi/` mapped to same view name `opac_reserve` (or use single path and form action). To keep interface above, add `/katalog/<int:bib_id>/reservasi/` (`name="opac_reserve"`) pointing to same view; include in urls and templates; tests can POST detail action. Update Interfaces accordingly: include `opac_reserve`.

- [ ] **Step 3: Write tests.**

Cover:
- Public `/katalog/?q=Python` returns 200 and contains record title; no login needed; `available=1` excludes record with no available items; `language=Indonesia` filters; detail shows metadata and status; missing detail 404.
- Patron login reaches `/akun/` 200; staff user hitting `/akun/` gets 403 (or redirect) — assert PermissionDenied/403.
- History: create returned loan for opt-in false patron; `/akun/` response does not contain record title and does not list it; set opt_in true and returned loan visible. Active loan visible in both.
- POST `account_renew` calls renewal (renewal_count increments, due_at extends), non-owner loan returns 404, GET returns 405.
- POST `opac_reserve`/`account_reserve` creates pending hold; duplicate shows error message and no second hold; anonymous redirected to login.
- Templates include `data-testid` attributes and base HTML has skip link/lang id.

- [ ] **Step 4: Run tests.**

Run: `pytest tests/test_opac.py -v` → PASS.

---

## Final Verification Checklist

- [ ] `pytest -q` all tests pass.
- [ ] `ruff check .` passes.
- [ ] `python manage.py check` passes.
- [ ] `python manage.py makemigrations --check --dry-run` reports no missing migrations.
- [ ] `python manage.py setup_roles` succeeds on a fresh test/dev database.
- [ ] Manual smoke via Playwright later (after `opac` UI stable): staff login, create patron, create policy via fine settings page, checkout, OPAC search, account history privacy, check-in, fine settlement, hold/renewal. (This plan's automated coverage is Django test client; add Playwright in a follow-up test/ops plan.)

## Out of Scope for This Plan (Next Plans)

- Excel import/export, QR cards, printed labels, cover handling (`catalog`/`patrons` follow-up).
- Reports, scheduled notifications, WhatsApp gateway.
- E-books/digital collection and in-library CIDR access control.
- Kiosk workstations, sessions, agent, floor map.
- Docker Compose production deployment, Nginx, backups, Sentry, CI workflow files, seed/demo management command, Playwright E2E setup.
- Phase 2+ features (PC booking, e-book lending, OAI-PMH, MARC21, acquisitions, serials, SSO, SIP2, etc.).

These follow-up plans should be written after core ILS is implemented and verified, each producing independently testable software.
