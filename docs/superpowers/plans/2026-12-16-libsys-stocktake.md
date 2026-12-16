# LibSys Stock Opname Implementation Plan (Plan 6)

**Goal:** Add scanner-friendly stock taking (stock opname) to the core catalog: snapshot expected items per session, scan barcodes, record unexpected items, and complete a session with missing/unexpected discrepancies.

**Architecture:** New `StocktakeSession` and `StocktakeEntry` models in `catalog`, service functions in `catalog/stocktake.py`, permission-gated staff views/templates. Uses existing `Item`/`BibliographicRecord`, audit log, and `staff_permission_required`.

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md` (Phase 2: stock opname with scanner).

## Tasks
1. Models + migration + permission `catalog.can_stocktake`, roles update.
2. Services: create session snapshot (optional location filter), scan barcode (expected/duplicate/unexpected/closed), complete, summary, audit.
3. Staff views/templates: list, create, detail+scan, complete; nav link gated by permission.
4. Tests TDD, full verification, fresh review fixes.

## Out of scope
Barcode hardware integration, offline stocktake app, automatic status mutation of items (missing/lost) during this plan, Excel export.
