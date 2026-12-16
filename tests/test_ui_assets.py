from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.django_db
def test_base_template_references_existing_favicon(client):
    response = client.get("/katalog/")
    assert response.status_code == 200
    html = response.content.decode()
    assert 'rel="icon"' in html
    assert "icons/favicon.svg" in html
    icon = ROOT / "static" / "icons" / "favicon.svg"
    assert icon.exists()
    assert "<svg" in icon.read_text()


def test_app_css_defines_design_system():
    css = (ROOT / "static" / "css" / "app.css").read_text()
    for token in ["--color-primary", "--radius", "--shadow", "@media", "[hidden]", ".language-switcher", "#offline-banner", ".ebook-watermark"]:
        assert token in css
    for selector in ["button", "input", "table", "section", "header", "nav"]:
        assert selector in css


def test_language_flag_assets_exist():
    for code in ("id", "en"):
        flag = ROOT / "static" / "icons" / f"flag-{code}.svg"
        assert flag.exists()
        assert "<svg" in flag.read_text()
