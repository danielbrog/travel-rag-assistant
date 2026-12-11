"""Pick the Canadian articles out of the dump and print a summary to check against.

python -m travel_guide.ingest.canada [--dump PATH]

One pass over the dump builds the IsPartOf index; every article whose chain reaches Canada is
selected, with its region path and province. Writes nothing; the summary is for a person to read.
"""

import argparse
import io
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from travel_guide.config import get_settings
from travel_guide.ingest.dump import MAIN_NAMESPACE, Page, iter_pages, newest_dump
from travel_guide.ingest.regions import CANADA, PROVINCES, RegionIndex, fold, province_of

# Measured from the 2026-12-01 dump. A sanity range for a person, never a test assertion.
EXPECTED_ARTICLES = 1246
EXPECTED_TOLERANCE = 0.05
NO_PROVINCE_WARN_SHARE = 0.02
PROGRESS_EVERY = 20_000
_CANADIAN_WORDS = tuple(fold(w) for w in (CANADA, *PROVINCES))


@dataclass(frozen=True)
class Selected:
    region_path: list[str]
    province: str | None


@dataclass
class Selection:
    articles: dict[str, Selected] = field(default_factory=dict)
    pages: int = 0
    other_namespaces: int = 0
    redirects: int = 0
    main_articles: int = 0
    missing_parents: Counter[str] = field(default_factory=Counter)  # Canadian-looking only
    dropped_canadian_looking: list[str] = field(default_factory=list)


def _looks_canadian(title: str) -> bool:
    key = fold(title)
    return any(word in key for word in _CANADIAN_WORDS)


def select_canadian(pages: Iterable[Page]) -> Selection:
    """pages: every namespace (to count the others); only main-namespace pages are indexed."""
    selection = Selection()
    index = RegionIndex()
    for page in pages:
        selection.pages += 1
        if page.ns != MAIN_NAMESPACE:
            selection.other_namespaces += 1
        else:
            index.add(page)
    selection.redirects = len(index.redirects)
    selection.main_articles = len(index.articles)

    for title in sorted(index.articles):
        path = index.region_path(title)
        if path is not None:
            selection.articles[title] = Selected(path, province_of(path))
            continue
        parent = index.parents.get(title)
        if parent is not None and index.canonical(parent) not in index.articles:
            if _looks_canadian(title) or _looks_canadian(parent):
                selection.missing_parents[parent] += 1
        if _looks_canadian(title) or (parent is not None and _looks_canadian(parent)):
            selection.dropped_canadian_looking.append(f"{title} (IsPartOf: {parent or 'none'})")
    return selection


def format_summary(selection: Selection, dump_name: str | None = None) -> str:
    selected = selection.articles
    by_province = Counter(s.province for s in selected.values() if s.province)
    no_province = sorted(t for t, s in selected.items() if s.province is None)
    low = round(EXPECTED_ARTICLES * (1 - EXPECTED_TOLERANCE))
    high = round(EXPECTED_ARTICLES * (1 + EXPECTED_TOLERANCE))

    lines = [f"dump:                    {dump_name}"] if dump_name else []
    lines += [
        f"pages scanned:           {selection.pages}",
        f"  other namespaces:      {selection.other_namespaces}",
        f"  redirects:             {selection.redirects}",
        f"  articles:              {selection.main_articles}",
        f"Canadian articles:       {len(selected)}  (expected {low}-{high})",
        "",
        "articles by province:",
        *(f"  {name:<27}{by_province[name]:>6}" for name in PROVINCES),
        f"  {'(no province)':<27}{len(no_province):>6}",
    ]
    warnings = []
    if not low <= len(selected) <= high:
        warnings.append(f"Canadian article count {len(selected)} is outside {low}-{high}")
    if empty := [name for name in PROVINCES if by_province[name] == 0]:
        warnings.append(f"no articles for: {', '.join(empty)}")
    if selected and len(no_province) > NO_PROVINCE_WARN_SHARE * len(selected):
        warnings.append(f"{len(no_province)} articles have no province (over 2%)")

    lines += ["", "no province (Canada, super-regions, national pages expected):"]
    lines += [f"  {' > '.join(selected[t].region_path)}" for t in no_province[:40]]
    if selection.missing_parents:
        lines += ["", "missing IsPartOf targets (Canadian-looking):"]
        lines += [f"  {n:>4}  {t}" for t, n in selection.missing_parents.most_common(15)]
    if selection.dropped_canadian_looking:
        lines += ["", "dropped Canadian-looking pages (sample):"]
        lines += [f"  {t}" for t in selection.dropped_canadian_looking[:20]]
    lines += ["", *(f"WARNING: {w}" for w in warnings)] if warnings else ["", "no warnings"]
    return "\n".join(lines)


def _with_progress(pages: Iterator[Page]) -> Iterator[Page]:
    for count, page in enumerate(pages, start=1):
        if count % PROGRESS_EVERY == 0:
            print(f"  {count} pages...", file=sys.stderr)
        yield page


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dump", type=Path, help="dump file (default: newest in DATA_DIR/raw)")
    args = parser.parse_args(argv)
    # Titles hold any Unicode; a Windows console code page must not crash the summary.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")
    try:
        dump = args.dump or newest_dump(get_settings().data_dir / "raw")
        print(f"reading {dump}", file=sys.stderr)
        selection = select_canadian(_with_progress(iter_pages(dump, namespaces=None)))
    except (OSError, EOFError, ValueError, ET.ParseError) as exc:  # missing/truncated/bad dump
        print(f"selection failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(format_summary(selection, dump.name))
    return 0


if __name__ == "__main__":
    sys.exit(main())
