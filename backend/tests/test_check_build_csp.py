"""Tests for scripts/check_build_csp.py: a built index.html holds nothing the CSP blocks."""

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CHECK = REPO_ROOT / "scripts" / "check_build_csp.py"

# The shape of a real production build with critical-CSS inlining off.
CLEAN_PAGE = """<!doctype html>
<html lang="en">
<head>
  <base href="/">
  <link rel="icon" type="image/svg+xml" href="favicon.svg">
  <link rel="stylesheet" href="styles-ABC123.css">
  <link rel="modulepreload" href="chunk-DEF456.js">
</head>
<body>
  <app-root></app-root>
  <script src="main-GHI789.js" type="module"></script>
</body>
</html>
"""


def run_check(tmp_path: Path, html: str) -> subprocess.CompletedProcess[str]:
    page = tmp_path / "index.html"
    page.write_text(html, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-I", str(CHECK), str(page)],
        capture_output=True,
        text=True,
        timeout=60,
    )


def page_with(head: str = "", body: str = "") -> str:
    return CLEAN_PAGE.replace("</head>", f"{head}\n</head>").replace("</body>", f"{body}\n</body>")


def test_clean_build_passes(tmp_path):
    result = run_check(tmp_path, CLEAN_PAGE)

    assert result.returncode == 0
    assert result.stdout.strip() == "CLEAN"


def test_inline_script_is_flagged_with_its_line(tmp_path):
    result = run_check(tmp_path, page_with(body="<script>alert(1)</script>"))

    assert result.returncode == 1
    assert "index.html:13  inline <script>" in result.stdout


def test_script_with_empty_src_counts_as_inline(tmp_path):
    result = run_check(tmp_path, page_with(body='<script src=""></script>'))

    assert result.returncode == 1
    assert "inline <script>" in result.stdout


def test_critical_css_inlining_reports_style_script_and_handler(tmp_path):
    # What Angular writes with inlineCritical on (older builds used the onload form).
    head = (
        "<style>body{margin:0}</style>\n"
        '<link rel="stylesheet" href="styles.css" media="print" onload="this.media=\'all\'">'
    )
    body = "<script>document.querySelectorAll('link[data-beasties-media]')</script>"

    result = run_check(tmp_path, page_with(head=head, body=body))

    assert result.returncode == 1
    assert "<style> element" in result.stdout
    assert "event handler attribute onload=" in result.stdout
    assert "inline <script>" in result.stdout
    assert "3 problem(s)" in result.stdout


def test_event_handler_on_any_element_is_flagged(tmp_path):
    result = run_check(tmp_path, page_with(body='<button onclick="go()">Go</button>'))

    assert result.returncode == 1
    assert "event handler attribute onclick=" in result.stdout


def test_javascript_url_is_flagged(tmp_path):
    result = run_check(tmp_path, page_with(body='<a href=" JavaScript:go()">Go</a>'))

    assert result.returncode == 1
    assert "javascript: URL in href" in result.stdout


def test_script_from_another_host_is_flagged(tmp_path):
    result = run_check(tmp_path, page_with(body='<script src="https://cdn.example/x.js"></script>'))

    assert result.returncode == 1
    assert "<script> from another host: https://cdn.example/x.js" in result.stdout


def test_stylesheet_from_another_host_is_flagged(tmp_path):
    result = run_check(tmp_path, page_with(head='<link rel="stylesheet" href="//fonts.example/c">'))

    assert result.returncode == 1
    assert "<link> loads from another host: //fonts.example/c" in result.stdout


def test_data_url_icon_is_flagged(tmp_path):
    result = run_check(tmp_path, page_with(head='<link rel="shortcut icon" href="data:,x">'))

    assert result.returncode == 1
    assert "<link> loads from another host: data:,x" in result.stdout


def test_links_that_load_nothing_stay_clean(tmp_path):
    head = '<link rel="canonical" href="https://travel.example/">'
    body = '<a href="https://en.wikivoyage.org/wiki/Canada">Wikivoyage</a>'

    result = run_check(tmp_path, page_with(head=head, body=body))

    assert result.returncode == 0
    assert result.stdout.strip() == "CLEAN"


def test_missing_file_fails_and_names_it(tmp_path):
    missing = tmp_path / "nowhere" / "index.html"

    result = subprocess.run(
        [sys.executable, "-I", str(CHECK), str(missing)],
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 2
    assert "index.html" in result.stderr
