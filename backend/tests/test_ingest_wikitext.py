import re
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from travel_guide.ingest.canada import Selected
from travel_guide.ingest.dump import Page
from travel_guide.ingest.models import Article
from travel_guide.ingest.wikitext import parse_article, source_url

WHEN = datetime(2026, 11, 3, 8, 0, tzinfo=UTC)
SELECTED = Selected(["Canada", "Nova Scotia", "Marlowe Harbour"], "Nova Scotia")
# Wikitext markup that must never reach the output.
MARKUP = re.compile(r"\{\{|\}\}|\[\[|\]\]|'''|</?[a-zA-Z][^>]*>|\[https?:")


def parse(text: str, timestamp: datetime | None = WHEN) -> Article:
    page = Page(title="Marlowe Harbour", ns=0, redirect=None, text=text, timestamp=timestamp)
    return parse_article(page, "Marlowe Harbour", SELECTED)


def text_of(article: Article) -> str:
    return "\n".join(s.text for s in article.sections)


def only_listing(text: str):
    (section,) = parse(text).sections
    (listing,) = section.listings
    return listing


def test_article_fields():
    article = parse("Intro. {{geo|44.5|-63.5|zoom=9}} {{Guidecity}}")
    assert (article.title, article.region_path, article.province) == (
        "Marlowe Harbour",
        SELECTED.region_path,
        "Nova Scotia",
    )
    assert (article.article_type, article.article_quality) == ("city", "guide")
    assert (article.lat, article.lon, article.last_edited) == (44.5, -63.5, WHEN)
    assert article.source_url == "https://en.wikivoyage.org/wiki/Marlowe_Harbour"


def test_missing_timestamp_is_an_error():
    with pytest.raises(ValidationError):
        parse("Intro.", timestamp=None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("{{geo|lat=44.5|long=-63.5}}", (44.5, -63.5)),
        ("{{geo|1|2|lat=44.5|long=-63.5}}", (44.5, -63.5)),  # named wins
        ("{{geo||}}", (None, None)),
        ("no geo", (None, None)),
        ("{{geo|95|-63.5}}", (None, None)),  # out of range drops the pair
    ],
)
def test_article_coordinates(text, expected):
    article = parse(text)
    assert (article.lat, article.lon) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("{{usablecity}}", ("usable", "city")),
        ("{{outlineruralarea}}", ("outline", "ruralarea")),
        ("{{Guideregion}}", ("guide", "region")),
        ("{{starairship}}", ("star", "airship")),  # an unknown type is kept as written
        ("{{informativetopic}}", ("usable", "topic")),  # redirects to {{usabletopic}}
        ("{{Useablecity}}", ("usable", "city")),
        ("{{usablecity|reason}}", (None, None)),  # status templates take no parameters
        ("{{stub}}", (None, None)),
    ],
)
def test_status(text, expected):
    article = parse(text)
    assert (article.article_quality, article.article_type) == expected


def test_sections_are_flat_with_paths():
    article = parse(
        "Lead text.\n==Do==\nDo text.\n===Winter===\nWinter text.\n"
        "=====Deep=====\nDeep text.\n==Eat==\n==Sleep==\nSleep text.\n==Sleep==\nMore."
    )
    assert [(s.path, s.text) for s in article.sections] == [
        ([], "Lead text."),
        (["Do"], "Do text."),
        (["Do", "Winter"], "Winter text."),
        (["Do", "Winter", "Deep"], "Deep text."),  # a skipped level still nests
        (["Sleep"], "Sleep text."),  # the empty Eat section is left out
        (["Sleep"], "More."),  # a repeated heading stays a separate section
    ]


def test_heading_text_is_cleaned():
    assert parse("== [[Get in]] by {{IATA|YHZ}} ==\nText.").sections[0].path == ["Get in by YHZ"]


def test_prose_cleaning():
    text = text_of(
        parse(
            "'''Bold''' [[Town|town]] and [[Fernby]].<!-- hidden -->\n"
            "* First&nbsp;item\n** Second <br> line\n: Indented\n"
            "[[File:X.jpg|thumb|caption]] [[Category:Towns]] [[:Category:Kept]]\n"
            "[https://example.com Site] and https://bare.example{{dead link|date=2026}}\n"
            '{{pagebanner|X.jpg}}{{mapframe|1|2}}<mapframe>{"geo": 1}</mapframe>{{seealso|Y}}'
        )
    )
    assert text.splitlines() == [
        "Bold town and Fernby.",
        "First item",
        "Second",
        "line",
        "Indented",
        "Site and https://bare.example",
    ]


@pytest.mark.parametrize(
    ("wikitext", "expected"),
    [
        ("{{km|85}}", "85 km"),
        ("{{km|10-15}}", "10-15 km"),
        ("{{km2|12}}", "12 km²"),
        ("{{m|300}}", "300 m"),
        ("{{ft|40}}", "40 ft"),
        ("{{acre|5}}", "5 acres"),
        ("{{c|-20}}", "-20 °C"),
        ("{{convert|62|km|mi}}", "62 km"),
        ("{{convert|3|to|6|ft}}", "3 to 6 ft"),
        ("{{IATA|YHZ}}", "YHZ"),
        ("{{phone|+1 902 555-0100}}", "+1 902 555-0100"),
        ("{{marker|type=see|name=[[Gull Rock]]|lat=1|long=2}}", "Gull Rock"),
        ("{{UNESCO}}", "UNESCO World Heritage Site"),
        ("{{km}}", ""),
        ("{{translink|2}}", ""),
    ],
)
def test_inline_templates(wikitext, expected):
    assert text_of(parse(f"Before {wikitext} after.")) == f"Before {expected} after.".replace(
        "  ", " "
    )


def test_block_templates():
    text = text_of(
        parse(
            "{{Regionlist|region1name=[[Coast]]|region1description=Beaches."
            "|region1items=[[A]], [[B]]|region2name=Hills"
            "|region3description=No name, so skipped.}}\n"
            "{{mapgroup-item|name=[[Fernby]]|lat=1|long=2|content=A market town.}}\n"
            "Art:{{ili|Barn (1 Main St),}}{{ili|Mill}}\n"
            "{{infobox|History|Founded in 1800.}}\n"
            '{| class="wikitable"\n! Trail !! Length\n|-\n| Loop || {{km|5}}\n|}'
        )
    )
    assert text.splitlines() == [
        "Coast: Beaches. (A, B)",
        "Hills",
        "Fernby: A market town.",
        "Art:",
        "Barn (1 Main St),",
        "Mill",
        "History: Founded in 1800.",
        "Trail | Length",
        "Loop | 5 km",
    ]


def test_listing_fields():
    listing = only_listing(
        "{{eat | name=[[Chowder House]] | alt=The Chowder | address=1 Pier Rd | directions=by the "
        "dock | phone={{phone|+1 902 555-0100}} | tollfree=+1 800 555-0100 | url=https://x.example"
        " | hours=9AM–9PM<br>daily | price=$12–25 | checkin=3PM | checkout=11AM"
        " | lat=44.52 | long=-63.53 | content=Chowder &amp; [[fish and chips]].}}"
    )
    assert listing.model_dump() == {
        "type": "eat",
        "name": "Chowder House",
        "alt": "The Chowder",
        "address": "1 Pier Rd",
        "directions": "by the dock",
        "phone": "+1 902 555-0100",
        "tollfree": "+1 800 555-0100",
        "url": "https://x.example",
        "hours": "9AM–9PM daily",
        "price": "$12–25",
        "checkin": "3PM",
        "checkout": "11AM",
        "content": "Chowder & fish and chips.",
        "lat": 44.52,
        "lon": -63.53,
    }


@pytest.mark.parametrize(
    ("wikitext", "expected"),
    [
        ("{{see|name=X}}", "see"),
        ("{{ Sleep |name=X}}", "sleep"),
        ("{{eat\n|name=X}}", "eat"),
        ("{{go|name=X}}", "go"),
        ("{{listing|type=eat|name=X}}", "eat"),
        ("{{listing | type = Drink |name=X}}", "drink"),
        ("{{listing|type=city|name=X}}", "listing"),
        ("{{listing|name=X}}", "listing"),
        ("{{learn|name=X}}", "listing"),
        ("{{vcard|name=X}}", "listing"),
        ("{{event|name=X}}", "listing"),
    ],
)
def test_listing_types(wikitext, expected):
    assert only_listing(wikitext).type == expected


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ("lat=44.5|long=-63.5", (44.5, -63.5)),
        ("latitude=44.5|longitude=-63.5", (44.5, -63.5)),
        ("lat=44.5|lon=-63.5", (44.5, -63.5)),
        ("lat=NA|long=-63.5", (None, None)),
        ("lat=44.5", (None, None)),
        ("lat=44.5|long=-200", (None, None)),
        ("lat=nan|long=1", (None, None)),
    ],
)
def test_listing_coordinates(params, expected):
    listing = only_listing(f"{{{{do|name=X|{params}}}}}")
    assert (listing.lat, listing.lon) == expected


@pytest.mark.parametrize(
    ("url", "kept"),
    [
        ("https://x.example", True),
        ("HTTP://x.example", True),
        ("javascript:alert(1)", False),
        ("www.x.example", False),
    ],
)
def test_listing_url_must_be_http(url, kept):
    assert only_listing(f"{{{{do|name=X|url={url}}}}}").url == (url if kept else None)


def test_listings_are_found_anywhere_and_kept_out_of_the_text():
    (section,) = parse(
        "* {{see|name=Top}} Prose stays.\n"
        "<div>{{eat|name=In a tag}}</div>\n"
        "{{infobox|Box|{{sleep|name=In a template}}}}\n"
        "{{do|name=Outer|content=Also {{buy|name=Inner}} nested.}}\n"
        "{{eat|name=|content=}}"  # neither name nor content: skipped
    ).sections
    assert [(listing.type, listing.name) for listing in section.listings] == [
        ("see", "Top"),
        ("eat", "In a tag"),
        ("sleep", "In a template"),
        ("do", "Outer"),
        ("buy", "Inner"),
    ]
    assert section.listings[3].content == "Also nested."
    assert section.text == "Prose stays.\nBox"


@pytest.mark.parametrize(
    ("title", "url"),
    [
        ("Marlowe Harbour/Old Town", "https://en.wikivoyage.org/wiki/Marlowe_Harbour/Old_Town"),
        ("Prince Edward Island", "https://en.wikivoyage.org/wiki/Prince_Edward_Island"),
        ("Saint-Jean (Québec)", "https://en.wikivoyage.org/wiki/Saint-Jean_(Qu%C3%A9bec)"),
        ("Pete's Point", "https://en.wikivoyage.org/wiki/Pete's_Point"),
        ("A & B?", "https://en.wikivoyage.org/wiki/A_%26_B%3F"),
    ],
)
def test_source_url(title, url):
    assert source_url(title) == url


def test_no_markup_survives_messy_wikitext():
    article = parse(
        "'''[[A|b]]''' {{unknown|x=[[y]]}} <span>z</span> [[File:f.jpg|thumb|[[nested]]]]\n"
        "==H==\n* {{do|name='''Bold''' [[L]]|content=<b>c</b> {{km|2}} [https://u.example v]}}"
    )
    values = [s.text for s in article.sections] + [
        v for s in article.sections for item in s.listings for v in item.model_dump().values()
    ]
    assert not [v for v in values if isinstance(v, str) and MARKUP.search(v)]


def test_footnotes_and_image_lists_are_dropped():
    text = text_of(
        parse(
            "Open daily.<ref>Town website, 2025</ref>\n"
            "<gallery>\nFile:A.jpg|Harbour at dawn\n</gallery>\n"
            "<imagemap>Image:Map.png\nrect 0 0 10 10 [[Fernby]]\n</imagemap>\n"
            "<small>Kept</small>"
        )
    )
    assert text.splitlines() == ["Open daily.", "Kept"]


def test_section_links_show_the_page_name():
    text = text_of(parse("See [[Banff National Park#Fees and permits]] or [[#Get in]] here."))
    assert text == "See Banff National Park or Get in here."


def test_regionlist_reads_every_numbered_region():
    params = "".join(f"|region{n}name=R{n}" for n in (1, 3, 25))
    assert text_of(parse(f"{{{{Regionlist{params}}}}}")).splitlines() == ["R1", "R3", "R25"]
