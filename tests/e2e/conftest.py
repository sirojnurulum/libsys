import logging
import os
from pathlib import Path

# Izinkan ORM sinkron Django di dalam proses greenlet Playwright sync.
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

import pytest
from playwright.sync_api import sync_playwright

ARTIFACT_DIR = Path(__file__).resolve().parents[2] / "playwright" / "screenshots"


@pytest.fixture(scope="session")
def browser():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture
def page(browser, request):
    context = browser.new_context(viewport={"width": 1280, "height": 900}, locale="id-ID")
    page = context.new_page()
    request.node._e2e_page = page
    try:
        yield page
    finally:
        context.close()


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when == "call" and report.failed:
        page = getattr(item, "_e2e_page", None)
        if page is not None:
            ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
            try:
                page.screenshot(path=str(ARTIFACT_DIR / f"{item.name}.png"), full_page=True)
            except Exception as exc:  # noqa: BLE001
                logging.getLogger(__name__).warning("Gagal mengambil screenshot: %s", exc)
