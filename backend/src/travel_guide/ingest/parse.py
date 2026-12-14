"""Parse the Canadian articles in the dump into data/processed/articles.jsonl (ADR 0012).

python -m travel_guide.ingest.parse [--dump PATH] [--out PATH]

Pass 1 selects the Canadian articles (ADR 0011); pass 2 parses only those. Any error stops the
run and names the article: the parser accepts any wikitext, so an error is a bug to fix, and
skipping the article would leave a silent hole in the guide.
"""

import argparse
import io
import os
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import get_args

from travel_guide.config import get_settings
from travel_guide.ingest.canada import (
    REFERENCE_ARTICLES,
    REFERENCE_DUMP,
    REFERENCE_LISTINGS,
    select_canadian,
)
from travel_guide.ingest.dump import iter_pages, newest_dump
from travel_guide.ingest.models import Article
from travel_guide.ingest.regions import normalize_title
from travel_guide.ingest.wikitext import parse_article
from travel_guide.vocabulary import ListingType


def parse_dump(dump: Path) -> list[Article]:
    print("selecting Canadian articles...", file=sys.stderr)
    selected = select_canadian(iter_pages(dump, namespaces=None)).articles
    print(f"parsing {len(selected)} articles...", file=sys.stderr)
    articles = []
    for page in iter_pages(dump):
        title = normalize_title(page.title)
        if page.redirect is not None or title not in selected:
            continue
        try:
            articles.append(parse_article(page, title, selected[title]))
        except Exception as exc:  # name the article, whatever went wrong
            raise ValueError(f"cannot parse article {title!r}: {exc}") from exc
    return articles


def write_articles(path: Path, articles: list[Article]) -> None:
    """One article per line; written to a temporary file first so a crash never leaves half."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        f.writelines(article.model_dump_json() + "\n" for article in articles)
    os.replace(tmp, path)


def format_summary(articles: list[Article], dump_name: str | None = None) -> str:
    listings = [listing for a in articles for s in a.sections for listing in s.listings]
    by_type = Counter(listing.type for listing in listings)
    article_types = Counter(a.article_type or "(none)" for a in articles)
    qualities = Counter(a.article_quality or "(none)" for a in articles)
    lines = [f"dump:          {dump_name}"] if dump_name else []
    lines += [
        f"articles:      {len(articles)}  ({REFERENCE_DUMP} dump: {REFERENCE_ARTICLES})",
        f"sections:      {sum(len(a.sections) for a in articles)}",
        f"listings:      {len(listings)}  ({REFERENCE_DUMP} dump: {REFERENCE_LISTINGS})",
        *(f"  {t:<12}{by_type[t]:>6}" for t in get_args(ListingType)),
        "with coordinates: "
        f"{sum(a.lat is not None for a in articles)} articles, "
        f"{sum(listing.lat is not None for listing in listings)} listings",
        "article types:     " + ", ".join(f"{t} {n}" for t, n in article_types.most_common()),
        "article quality:   " + ", ".join(f"{q} {n}" for q, n in qualities.most_common()),
    ]
    # Every listing type is common in Canada; one with none means the parser broke.
    if empty := [t for t in get_args(ListingType) if by_type[t] == 0]:
        lines += ["", f"WARNING: no listings of type: {', '.join(empty)}"]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dump", type=Path, help="dump file (default: newest in DATA_DIR/raw)")
    parser.add_argument("--out", type=Path, help="default: DATA_DIR/processed/articles.jsonl")
    args = parser.parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")
    data_dir = get_settings().data_dir
    out = args.out or data_dir / "processed" / "articles.jsonl"
    try:
        dump = args.dump or newest_dump(data_dir / "raw")
        articles = parse_dump(dump)
        write_articles(out, articles)
    except (OSError, EOFError, ValueError, ET.ParseError) as exc:
        print(f"parse failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(format_summary(articles, dump.name))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
