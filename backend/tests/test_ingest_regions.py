import itertools
from pathlib import Path

import pytest

from travel_guide.ingest.dump import Page, iter_pages
from travel_guide.ingest.regions import (
    MAX_DEPTH,
    RegionIndex,
    build_index,
    canada_wide_path,
    normalize_title,
    parent_of,
    province_in_title,
    province_of,
    topic_places_of,
)
from travel_guide.vocabulary import PROVINCES

FIXTURE = Path(__file__).parent / "fixtures" / "selection_sample.xml"


def _page(title: str, text: str = "", redirect: str | None = None) -> Page:
    return Page(title=title, ns=0, redirect=redirect, text=text, timestamp=None)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Marlowe_harbour (NS)", "Marlowe harbour (NS)"),
        ("  nova   scotia ", "Nova scotia"),
        ("Halifax#Get in", "Halifax"),
        ("Atlantic Canada/", "Atlantic Canada"),
        ("Marlowe Harbour/Old Town", "Marlowe Harbour/Old Town"),
        ("", ""),
    ],
)
def test_normalize_title(raw, expected):
    assert normalize_title(raw) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("{{IsPartOf|Nova Scotia}}", "Nova Scotia"),
        ("{{ispartof| nova_scotia }}", "Nova scotia"),
        ("{{IsPartOf|1=Quebec}}", "Quebec"),
        ("{{IsPartOf|Quebec}} {{IsPartOf|Ontario}}", "Quebec"),
        ("<!-- {{IsPartOf|Quebec}} --> {{IsPartOf|Ontario}}", "Ontario"),
        ("<!--\n{{IsPartOf|Quebec}}\n-->", None),
        ("no template here", None),
    ],
)
def test_parent_of(text, expected):
    assert parent_of(text) == expected


@pytest.fixture(scope="module")
def index() -> RegionIndex:
    return build_index(iter_pages(FIXTURE))


@pytest.mark.parametrize(
    ("title", "path"),
    [
        ("Canada", ["Canada"]),
        ("Nova Scotia", ["Canada", "Atlantic Canada", "Nova Scotia"]),
        (
            "Marlowe Harbour/Old Town",  # parent named through a redirect, underscore and anchor
            [
                "Canada",
                "Atlantic Canada",
                "Nova Scotia",
                "Marlowe Harbour",
                "Marlowe Harbour/Old Town",
            ],
        ),
        ("Tidewater Coast", ["Canada", "Atlantic Canada", "Nova Scotia", "Tidewater Coast"]),
        ("Lac Brume", ["Canada", "Quebec", "Lac Brume"]),  # first IsPartOf wins
        ("Old Marlowe", ["Canada", "Atlantic Canada", "Nova Scotia", "Marlowe Harbour"]),
    ],
)
def test_region_paths(index, title, path):
    assert index.region_path(title) == path


@pytest.mark.parametrize("title", ["Fernton", "Greywater Park", "Loop One", "Not A Page"])
def test_unresolved_paths(index, title):
    # Non-Canadian chain, missing parent, a cycle, an unknown title
    assert index.region_path(title) is None


def test_redirects_are_indexed_not_articles(index):
    assert "Marlowe harbour (NS)" not in index.articles
    assert index.redirects["Marlowe harbour (NS)"] == "Marlowe Harbour"


def test_redirect_loop_has_no_canonical_title():
    index = build_index([_page("A", redirect="B"), _page("B", redirect="A")])
    assert index.canonical("A") is None


def test_overly_deep_chain_is_dropped():
    titles = ["Canada", *(f"Level {n}" for n in range(1, MAX_DEPTH + 2))]
    pages = [_page(titles[0])]
    pages += [
        _page(child, f"{{{{IsPartOf|{parent}}}}}") for parent, child in itertools.pairwise(titles)
    ]
    index = build_index(pages)
    assert index.region_path(f"Level {MAX_DEPTH - 1}") is not None
    assert index.region_path(titles[-1]) is None


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (["Canada", "Atlantic Canada", "Nova Scotia", "Marlowe Harbour"], "Nova Scotia"),
        (["Canada", "Québec", "Lac Brume"], "Quebec"),  # accents and case are ignored
        (["Canada", "Prairies"], None),  # super-region
        (["Canada", "Prairies", "Lloydminster"], None),  # town on a provincial border
        (["Canada"], None),
        (["Canada", "Ontario", "Quebec"], "Ontario"),  # the first one wins
    ],
)
def test_province_of(path, expected):
    assert province_of(path) == expected


def test_every_province_and_territory_is_recognised():
    assert len(PROVINCES) == 13
    for name in PROVINCES:
        assert province_of(["Canada", name.upper()]) == name


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("{{PartOfTopic|Driving|Canada}}", ["Canada"]),
        ("{{ partoftopic | Beer | canada }}", ["Canada"]),  # case and spaces
        ("{{PartOfTopic|Wine}}", []),  # no place
        ("<!-- {{PartOfTopic|Hiking|Canada}} --> {{PartOfTopic|Hiking|Japan}}", ["Japan"]),
        (
            "{{PartOfTopic|Food|North America}} {{PartOfTopic|Beer|Canada}}",
            ["North America", "Canada"],
        ),
        ("{{IsPartOf|Canada}}", []),
    ],
)
def test_topic_places_of(text, expected):
    assert topic_places_of(text) == expected


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Beer in Ontario", "Ontario"),
        ("Camping in British Columbia", "British Columbia"),
        ("Food of Québec", "Quebec"),  # accents ignored
        ("Ontario and Quebec by rail", None),  # two provinces
        ("Driving in Canada", None),
        ("LGBT Toronto", None),  # a city is not a province
        ("Yukonsville", None),  # whole words only
    ],
)
def test_province_in_title(title, expected):
    assert province_in_title(title) == expected


def test_canada_wide_path():
    assert canada_wide_path("Beer in Ontario", "Ontario") == [
        "Canada",
        "Ontario",
        "Beer in Ontario",
    ]
    assert canada_wide_path("Driving in Canada", None) == ["Canada", "Driving in Canada"]
