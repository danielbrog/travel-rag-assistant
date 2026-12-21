"""Check a built index.html for scripts, stylesheets and inline code the site's CSP would block.

Follows the CSP in infra/cdn.tf (ADR 0018): scripts only from this site, nothing inline.
It fails on an inline <script>, an on...= event handler, a javascript: URL, and a script or
loading <link> from another host. It doesn't check images, frames or other tags the page
doesn't use. It also fails on any <style> element, though the CSP allows inline styles: a
<style> in index.html means Angular's critical-CSS inlining is back, and the inline script
that comes with it would leave the page unstyled. Stricter than the CSP on purpose.

Usage: python -I scripts/check_build_csp.py frontend/dist/travel-guide/browser/index.html
Exit codes: 0 clean, 1 problems found, 2 bad arguments or unreadable file.
"""

import re
import sys
from html.parser import HTMLParser
from pathlib import Path

# <link rel> values that make the browser fetch the target (anything else is metadata).
LOADING_RELS = {"stylesheet", "preload", "modulepreload", "icon"}
SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:")


def is_external(url: str) -> bool:
    """True for an absolute URL (http:, https:, data:, ...) or a protocol-relative //host."""
    value = url.strip().lower()
    return value.startswith("//") or SCHEME.match(value) is not None


class _Finder(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.problems: list[tuple[int, str]] = []

    def _add(self, message: str) -> None:
        self.problems.append((self.getpos()[0], message))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {name: value or "" for name, value in attrs}
        src = values.get("src", "").strip()
        if tag == "script":
            if not src:
                self._add("inline <script> (the CSP allows scripts from files only)")
            elif is_external(src):
                self._add(f"<script> from another host: {src}")
        if tag == "style":
            self._add("<style> element (critical-CSS inlining must stay off)")
        if tag == "link":
            rels = set(values.get("rel", "").lower().split())
            href = values.get("href", "")
            if rels & LOADING_RELS and is_external(href):
                self._add(f"<link> loads from another host: {href}")
        for name, value in values.items():
            if name.startswith("on"):
                self._add(f"event handler attribute {name}=")
            if name in ("href", "src", "action") and value.strip().lower().startswith(
                "javascript:"
            ):
                self._add(f"javascript: URL in {name}")


def find_problems(html: str) -> list[tuple[int, str]]:
    """Return (line, message) for each thing in the page the CSP would block."""
    finder = _Finder()
    finder.feed(html)
    finder.close()
    return finder.problems


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: check_build_csp.py PATH/TO/index.html", file=sys.stderr)
        return 2
    path = Path(argv[1])
    try:
        html = path.read_text(encoding="utf-8")
    except OSError as error:
        print(f"cannot read {path}: {error.strerror}", file=sys.stderr)
        return 2
    problems = find_problems(html)
    for line, message in problems:
        print(f"{path}:{line}  {message}")
    if problems:
        print(f"{len(problems)} problem(s): the CSP in infra/cdn.tf would block these")
        return 1
    print("CLEAN")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
