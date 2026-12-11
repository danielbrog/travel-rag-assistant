"""Stream pages out of a MediaWiki XML export (the Wikivoyage dump), one at a time.

Memory stays flat: each <page> is turned into a small Page and then cleared from the tree.
The dump is checksummed and comes from Wikimedia over HTTPS; Python's expat parser does not fetch
external entities and limits entity expansion, which is enough for this input (ADR 0011).
"""

import bz2
import re
import xml.etree.ElementTree as ET
from collections.abc import Container, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

MAIN_NAMESPACE = 0
_DATED_DUMP = re.compile(r"enwikivoyage-\d{8}-pages-articles\.xml\.bz2")
_REDIRECT_TEXT = re.compile(r"\s*#redirect\s*:?\s*\[\[([^\]|]+)", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class Page:
    title: str
    ns: int
    redirect: str | None  # target title for a redirect page, else None
    text: str
    timestamp: datetime | None


def newest_dump(raw_dir: Path) -> Path:
    """The newest dated dump in raw_dir (run the download command first)."""
    dumps = sorted(p for p in raw_dir.glob("*.xml.bz2") if _DATED_DUMP.fullmatch(p.name))
    if not dumps:
        raise FileNotFoundError(
            f"no dated dump in {raw_dir}: run python -m travel_guide.ingest.download"
        )
    return dumps[-1]


def _local(tag: str) -> str:
    return tag.rpartition("}")[2]  # "{http://www.mediawiki.org/xml/export-0.11/}page" -> "page"


def _page(elem: ET.Element) -> Page:
    title, ns, redirect, text, timestamp = "", None, None, "", None
    for child in elem:
        name = _local(child.tag)
        if name == "title":
            title = child.text or ""
        elif name == "ns":
            ns = int(child.text or "")
        elif name == "redirect":
            redirect = child.get("title")
        elif name == "revision":
            for field in child:
                field_name = _local(field.tag)
                if field_name == "timestamp" and field.text:
                    timestamp = datetime.fromisoformat(field.text)
                elif field_name == "text":
                    text = field.text or ""
    if ns is None:
        raise ValueError(f"page {title!r} has no <ns>")
    if redirect is None and (match := _REDIRECT_TEXT.match(text)):
        redirect = match.group(1).strip()
    return Page(title=title, ns=ns, redirect=redirect, text=text, timestamp=timestamp)


def iter_pages(path: Path, namespaces: Container[int] | None = (MAIN_NAMESPACE,)) -> Iterator[Page]:
    """Yield pages from a .xml or .xml.bz2 export; namespaces=None yields every namespace."""
    opener = bz2.open if path.suffix == ".bz2" else open
    with opener(path, "rb") as f:
        events = ET.iterparse(f, events=("start", "end"))
        _, root = next(events)
        for event, elem in events:
            if event == "end" and _local(elem.tag) == "page":
                page = _page(elem)
                root.clear()  # drop this page (and <siteinfo>) so memory stays flat
                if namespaces is None or page.ns in namespaces:
                    yield page
