"""The website (docs/, published with GitHub Pages) keeps to its design tokens."""

import re
import subprocess
import sys
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"


def test_token_css_is_built_from_tokens_json():
    r = subprocess.run([sys.executable, str(DOCS / "build_tokens.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


def test_site_css_takes_its_colours_from_the_tokens():
    css = (DOCS / "assets" / "site.css").read_text("utf-8")
    assert not re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", css)
    used = set(re.findall(r"var\(--([\w-]+)\)", css + (DOCS / "index.html").read_text("utf-8")))
    defined = set(re.findall(r"--([\w-]+):", (DOCS / "assets" / "tokens.css").read_text("utf-8")))
    assert used <= defined, used - defined


def test_the_pages_offer_the_current_version():
    from wikiai import __version__
    versions = (DOCS / "assets" / "versions.js").read_text("utf-8")
    listed = re.findall(r"\{ v: '([\d.]+)', date: '(\d{4}-\d\d-\d\d)'", versions)
    assert listed and listed[0][0] == __version__, "add the new version at the top of docs/assets/versions.js"
    assert listed == sorted(listed, key=lambda x: tuple(map(int, x[0].split("."))), reverse=True)
    assert f'class="js-version">{__version__}<' in (DOCS / "index.html").read_text("utf-8")
    assert f"v={__version__}" in (DOCS / "download.html").read_text("utf-8")


def test_every_page_links_the_others():
    pages = ["index.html", "download.html", "thanks.html", "install-mac.html", "install-windows.html"]
    for name in pages:
        html = (DOCS / name).read_text("utf-8")
        assert 'href="./"' in html and 'href="download.html"' in html and 'href="install-mac.html"' in html, name
        for css in ("assets/tokens.css", "assets/site.css"):
            assert css in html, (name, css)
