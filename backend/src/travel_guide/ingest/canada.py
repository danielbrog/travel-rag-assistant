"""Pick the Canadian articles out of the dump and print a summary to check against.

python -m travel_guide.ingest.canada [--dump PATH]

One pass over the dump builds the IsPartOf index; every article whose chain reaches Canada is
selected, with its region path and province. Pages with no such chain are also selected when they
are Canada-wide topics ({{PartOfTopic|topic|Canada}}) or listed in LISTED_PAGES (ADR 0011).
Writes nothing; the summary is for a person to read.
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
from travel_guide.ingest.regions import (
    CANADA,
    RegionIndex,
    canada_wide_path,
    normalize_title,
    province_in_title,
    province_of,
)
from travel_guide.vocabulary import PROVINCES, fold

# Counts from the last dump checked by hand, shown next to new counts for comparison: articles
# here, articles and listings in parse.py. Update all three together after checking a new dump.
REFERENCE_DUMP, REFERENCE_ARTICLES, REFERENCE_LISTINGS = "2026-12-01", 1263, 26164
PROGRESS_EVERY = 20_000
# Canadian pages that no template ties to Canada (itineraries link only to "North America
# itineraries"), with their province, or None when national or spanning several provinces.
LISTED_PAGES: dict[str, str | None] = {
    "Across Canada by train": None,
    "Palaeontology in Canada": None,
    "Quebec Route 389": "Quebec",
    "Trans Canada Trail": None,
    "Trans-Canada Highway": None,
    "Windsor-Quebec corridor": None,  # Ontario and Quebec
}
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
    canada_wide: list[str] = field(default_factory=list)  # selected without an IsPartOf chain
    listed_missing: list[str] = field(default_factory=list)  # LISTED_PAGES not in the dump


def _looks_canadian(title: str) -> bool:
    key = fold(title)
    return any(word in key for word in _CANADIAN_WORDS)


def select_canadian(
    pages: Iterable[Page], listed: dict[str, str | None] = LISTED_PAGES
) -> Selection:
    """pages: every namespace (to count the others); only main-namespace pages are indexed."""
    listed = {normalize_title(title): province for title, province in listed.items()}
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
        if path is None:  # no chain to Canada: a Canada-wide topic or a listed page?
            if CANADA in index.topic_places.get(title, []):
                path = canada_wide_path(title, province_in_title(title))
            elif title in listed:
                path = canada_wide_path(title, listed[title])
            if path is not None:
                selection.canada_wide.append(title)
        if path is not None:
            selection.articles[title] = Selected(path, province_of(path))
            continue
        parent = index.parents.get(title)
        if parent is not None and index.canonical(parent) not in index.articles:
            if _looks_canadian(title) or _looks_canadian(parent):
                selection.missing_parents[parent] += 1
        if _looks_canadian(title) or (parent is not None and _looks_canadian(parent)):
            places = index.topic_places.get(title)
            if parent is None and places:
                why = f"PartOfTopic: {', '.join(places)}"
            else:
                why = f"IsPartOf: {parent or 'none'}"
            selection.dropped_canadian_looking.append(f"{title} ({why})")
    selection.listed_missing = [t for t in listed if t not in index.articles]
    return selection


def format_summary(selection: Selection, dump_name: str | None = None) -> str:
    selected = selection.articles
    by_province = Counter(s.province for s in selected.values() if s.province)
    no_province = sorted(t for t, s in selected.items() if s.province is None)

    lines = [f"dump:                    {dump_name}"] if dump_name else []
    lines += [
        f"pages scanned:           {selection.pages}",
        f"  other namespaces:      {selection.other_namespaces}",
        f"  redirects:             {selection.redirects}",
        f"  articles:              {selection.main_articles}",
        f"Canadian articles:       {len(selected)}  ({REFERENCE_DUMP} dump: {REFERENCE_ARTICLES})",
        "",
        "articles by province:",
        *(f"  {name:<27}{by_province[name]:>6}" for name in PROVINCES),
        f"  {'(no province)':<27}{len(no_province):>6}",
    ]

    lines += ["", "no province (Canada, super-regions, national pages expected):"]
    lines += [f"  {' > '.join(selected[t].region_path)}" for t in no_province[:40]]
    if selection.canada_wide:
        lines += ["", "Canada-wide pages (no IsPartOf chain; topics and LISTED_PAGES):"]
        lines += [f"  {' > '.join(selected[t].region_path)}" for t in selection.canada_wide]
    if selection.missing_parents:
        lines += ["", "missing IsPartOf targets (Canadian-looking):"]
        lines += [f"  {n:>4}  {t}" for t, n in selection.missing_parents.most_common(15)]
    if selection.dropped_canadian_looking:
        lines += ["", "dropped Canadian-looking pages (sample):"]
        lines += [f"  {t}" for t in selection.dropped_canadian_looking[:20]]
    if selection.listed_missing:
        lines += [
            "",
            f"WARNING: LISTED_PAGES not in the dump: {', '.join(selection.listed_missing)}",
        ]
    # A province or territory with no articles means the selection broke.
    if empty := [name for name in PROVINCES if by_province[name] == 0]:
        lines += ["", f"WARNING: no articles for: {', '.join(empty)}"]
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
