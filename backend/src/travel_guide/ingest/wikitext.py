"""Turn one article's wikitext into an Article: metadata, sections and listings (ADR 0012).

Text is rendered node by node: templates are dropped unless a rule below keeps their text,
links keep their visible words, and list markers, comments, maps and file links disappear.
"""

import math
import re
from collections.abc import Iterable
from typing import get_args
from urllib.parse import quote

import mwparserfromhell as mw
from mwparserfromhell.nodes import (
    ExternalLink,
    Heading,
    HTMLEntity,
    Node,
    Tag,
    Template,
    Text,
    Wikilink,
)

from travel_guide.ingest.canada import Selected
from travel_guide.ingest.dump import Page
from travel_guide.ingest.models import Article, Listing, ListingType, Section

SOURCE_BASE = "https://en.wikivoyage.org/wiki/"
LISTING_TYPES = set(get_args(ListingType))
# Template redirects to {{Listing}} in the dump's Template namespace (2026-12-01), and
# {{event}}, which takes the same fields.
LISTING_ALIASES = {"learn": "listing", "vcard": "listing", "event": "listing"}
LISTING_NAMES = LISTING_TYPES | LISTING_ALIASES.keys()
LISTING_FIELDS = (
    "name",
    "alt",
    "address",
    "directions",
    "phone",
    "tollfree",
    "url",
    "hours",
    "price",
    "checkin",
    "checkout",
    "content",
)
# Inline templates whose text is kept: name -> (parameter, suffix); no parameter means fixed
# text. Metric only: the imperial figures Wikivoyage shows are computed. Every other template
# (maps, banners, navigation, dead-link tags, climate charts, fare look-ups) is dropped.
INLINE_TEMPLATES = {
    "marker": ("name", ""),
    "km": ("1", " km"),
    "km2": ("1", " km²"),
    "m": ("1", " m"),
    "ft": ("1", " ft"),
    "acre": ("1", " acres"),
    "c": ("1", " °C"),
    "iata": ("1", ""),
    "phone": ("1", ""),
    "unesco": (None, "UNESCO World Heritage Site"),
}
# Map data, footnotes and image lists: not prose. Other tags keep their contents.
DROPPED_TAGS = {"mapframe", "maplink", "ref", "gallery", "imagemap"}
DROPPED_LINKS = ("file:", "image:", "category:")
_STATUS = re.compile(r"(outline|usable|useable|informative|guide|star)(\w+)")
# Status template redirects in the dump: {{Informativecity}} and {{Useablecity}} -> {{Usablecity}}.
QUALITY_ALIASES = {"informative": "usable", "useable": "usable"}
_REGION_NAME = re.compile(r"region(\d+)name")


def _name(template: Template) -> str:
    """{{ See }}, {{eat\\n|...}} and {{Mapgroup-item}} -> "see", "eat", "mapgroup-item"."""
    return " ".join(template.name.strip_code().replace("_", " ").split()).lower()


def _param(template: Template, *names: str) -> mw.wikicode.Wikicode | None:
    for name in names:
        if template.has(name) and template.get(name).value.strip():
            return template.get(name).value
    return None


def _render(nodes: Iterable[Node]) -> str:
    out = []
    for node in nodes:
        if isinstance(node, Text):
            out.append(node.value)
        elif isinstance(node, HTMLEntity):
            out.append(node.normalize())
        elif isinstance(node, Wikilink):
            title = node.title.strip_code().strip()
            if not title.lower().lstrip(":").startswith(DROPPED_LINKS):
                # [[Page#Section]] with no display text shows as just "Page"
                out.append(
                    _render(node.text.nodes)
                    if node.text
                    else title.split("#")[0] or title.lstrip("#")
                )
        elif isinstance(node, ExternalLink):
            shown = node.title if node.title else None if node.brackets else node.url
            out.append(_render(shown.nodes) if shown else "")
        elif isinstance(node, Template):
            out.append(_template_text(node))
        elif isinstance(node, Tag):
            out.append(_tag_text(node))
        # Comments, headings, {{{arguments}}} and anything else render as nothing.
    return "".join(out)


def _inline(code: mw.wikicode.Wikicode | None) -> str:
    return " ".join(_render(code.nodes).split()) if code is not None else ""


def _tag_text(tag: Tag) -> str:
    name = tag.tag.strip().lower()
    if name == "br":
        return "\n"
    if name in DROPPED_TAGS or tag.contents is None:  # also list markers: * # : ;
        return ""
    if name == "table":
        return "\n" + "\n".join(_table_rows(tag)) + "\n"
    return _render(tag.contents.nodes)


def _table_rows(table: Tag) -> Iterable[str]:
    """One line per row, cells joined by " | "; cells before the first |- make their own row."""
    row: list[str] = []
    for node in table.contents.nodes:
        name = node.tag.strip() if isinstance(node, Tag) else ""
        if name in ("td", "th"):
            row.append(_inline(node.contents))
        elif name == "tr":
            if row:
                yield " | ".join(row)
            row = [
                _inline(cell.contents)
                for cell in node.contents.nodes
                if isinstance(cell, Tag) and cell.tag.strip() in ("td", "th")
            ]
    if row:
        yield " | ".join(row)


def _template_text(template: Template) -> str:
    name = _name(template)
    if name in INLINE_TEMPLATES:
        param, suffix = INLINE_TEMPLATES[name]
        if param is None:
            return suffix
        value = _inline(_param(template, param))
        return value + suffix if value else ""
    if name == "convert":  # {{convert|5|km|mi}} -> "5 km"; {{convert|3|to|6|ft}} -> "3 to 6 ft"
        parts = [_inline(_param(template, str(n))) for n in range(1, 5)]
        if _number(parts[2]) is not None:
            return " ".join(p for p in parts if p)
        return " ".join(p for p in parts[:2] if p)
    if name == "regionlist":
        return "\n" + "\n".join(_regions(template)) + "\n"
    if name == "mapgroup-item":  # a destination on a region page: "Sept-Îles: The largest city..."
        place, content = _inline(_param(template, "name")), _inline(_param(template, "content"))
        return "\n" + ": ".join(p for p in (place, content) if p) + "\n"
    if name == "ili":  # inline list item
        return "\n" + _inline(_param(template, "1")) + "\n"
    if name == "infobox":  # {{infobox|title|text}}: a titled aside
        title, text = _inline(_param(template, "1")), _inline(_param(template, "2"))
        return "\n" + ": ".join(p for p in (title, text) if p) + "\n"
    return ""


def _regions(template: Template) -> Iterable[str]:
    """{{Regionlist|region1name=...|region1description=...|region1items=...}} -> one line each."""
    numbers = sorted(
        {int(m[1]) for p in template.params if (m := _REGION_NAME.fullmatch(p.name.strip()))}
    )
    for n in numbers:
        name = _inline(_param(template, f"region{n}name"))
        if not name:
            continue
        description = _inline(_param(template, f"region{n}description"))
        items = _inline(_param(template, f"region{n}items"))
        yield name + (f": {description}" if description else "") + (f" ({items})" if items else "")


def _number(value: str) -> float | None:
    try:
        number = float(value)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _coords(template: Template, lat_names, lon_names) -> tuple[float | None, float | None]:
    """Both coordinates or neither: a value that is missing, "NA" or out of range drops the pair."""
    lat = _number(str(_param(template, *lat_names) or "").strip())
    lon = _number(str(_param(template, *lon_names) or "").strip())
    if lat is None or lon is None or abs(lat) > 90 or abs(lon) > 180:
        return None, None
    return lat, lon


def _listing(template: Template, name: str) -> Listing:
    listing_type = LISTING_ALIASES.get(name, name)
    if listing_type == "listing":  # {{listing|type=eat}} is an eat listing; anything else stays
        declared = _inline(_param(template, "type")).lower()
        listing_type = declared if declared in LISTING_TYPES else "listing"
    fields = {f: _inline(_param(template, f)) or None for f in LISTING_FIELDS}
    if fields["url"] and not fields["url"].lower().startswith(("http://", "https://")):
        fields["url"] = None
    lat, lon = _coords(template, ("lat", "latitude"), ("long", "longitude", "lon"))
    return Listing(type=listing_type, lat=lat, lon=lon, **fields)


def _section(path: list[str], nodes: list[Node]) -> Section:
    code = mw.parse("".join(str(n) for n in nodes))
    # At any depth: inside tags and other templates, even inside another listing.
    found = [t for t in code.filter_templates() if _name(t) in LISTING_NAMES]
    listings = [_listing(t, _name(t)) for t in found]
    listings = [listing for listing in listings if listing.name or listing.content]
    for template in reversed(found):  # innermost first, so removing an outer one can't lose it
        code.remove(template)
    lines = (" ".join(line.split()) for line in _render(code.nodes).splitlines())
    return Section(path=path, text="\n".join(line for line in lines if line), listings=listings)


def source_url(title: str) -> str:
    return SOURCE_BASE + quote(title.replace(" ", "_"), safe="/:(),'!*~")


def parse_article(page: Page, title: str, selected: Selected) -> Article:
    """title: the normalized title 3a selected the page under."""
    code = mw.parse(page.text)
    lat = lon = article_type = quality = None
    for template in code.filter_templates():
        name = _name(template)
        if name == "geo" and lat is None:
            lat, lon = _coords(template, ("lat", "1"), ("long", "2"))
        elif quality is None and not template.params and (match := _STATUS.fullmatch(name)):
            quality, article_type = match.groups()
            quality = QUALITY_ALIASES.get(quality, quality)

    sections: list[Section] = []
    stack: list[tuple[int, str]] = []
    path: list[str] = []
    nodes: list[Node] = []
    for node in [*code.nodes, None]:  # None flushes the last section
        if node is not None and not isinstance(node, Heading):
            nodes.append(node)
            continue
        section = _section(path, nodes)
        if section.text or section.listings:
            sections.append(section)
        if node is not None:
            while stack and stack[-1][0] >= node.level:
                stack.pop()
            stack.append((node.level, _inline(node.title)))
            path, nodes = [t for _, t in stack], []

    return Article(
        title=title,
        source_url=source_url(title),
        region_path=selected.region_path,
        province=selected.province,
        article_type=article_type,
        article_quality=quality,
        lat=lat,
        lon=lon,
        last_edited=page.timestamp,  # type: ignore[arg-type]  # None fails validation
        sections=sections,
    )
