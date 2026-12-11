from pathlib import Path

import pytest

from travel_guide.ingest import canada
from travel_guide.ingest.canada import (
    LISTED_PAGES,
    REFERENCE_ARTICLES,
    REFERENCE_DUMP,
    Selected,
    Selection,
    format_summary,
    select_canadian,
)
from travel_guide.ingest.dump import iter_pages
from travel_guide.ingest.regions import PROVINCES

FIXTURE = Path(__file__).parent / "fixtures" / "selection_sample.xml"
# Invented titles in place of LISTED_PAGES; underscores are normalised, Gone Route is missing.
LISTED = {"Coast Road Drive": "Nova Scotia", "Coast_to_Coast Trail": None, "Gone Route": None}


@pytest.fixture(scope="module")
def selection() -> Selection:
    return select_canadian(iter_pages(FIXTURE, namespaces=None), listed=LISTED)


def test_selected_articles(selection):
    assert selection.articles == {
        "Canada": Selected(["Canada"], None),
        "Atlantic Canada": Selected(["Canada", "Atlantic Canada"], None),
        "Nova Scotia": Selected(["Canada", "Atlantic Canada", "Nova Scotia"], "Nova Scotia"),
        "Quebec": Selected(["Canada", "Quebec"], "Quebec"),
        "Marlowe Harbour": Selected(
            ["Canada", "Atlantic Canada", "Nova Scotia", "Marlowe Harbour"], "Nova Scotia"
        ),
        "Marlowe Harbour/Old Town": Selected(
            [
                "Canada",
                "Atlantic Canada",
                "Nova Scotia",
                "Marlowe Harbour",
                "Marlowe Harbour/Old Town",
            ],
            "Nova Scotia",
        ),
        "Tidewater Coast": Selected(
            ["Canada", "Atlantic Canada", "Nova Scotia", "Tidewater Coast"], "Nova Scotia"
        ),
        "Lac Brume": Selected(["Canada", "Quebec", "Lac Brume"], "Quebec"),
        # Canada-wide topics and listed pages: path built from Canada, province, title.
        "Winter Driving Tips": Selected(["Canada", "Winter Driving Tips"], None),
        "Craft Beer in Quebec": Selected(["Canada", "Quebec", "Craft Beer in Quebec"], "Quebec"),
        "Coast Road Drive": Selected(["Canada", "Nova Scotia", "Coast Road Drive"], "Nova Scotia"),
        "Coast to Coast Trail": Selected(["Canada", "Coast to Coast Trail"], None),
        # An IsPartOf chain wins over PartOfTopic.
        "Tidewater Cycling": Selected(
            ["Canada", "Atlantic Canada", "Nova Scotia", "Tidewater Cycling"], "Nova Scotia"
        ),
    }
    assert selection.canada_wide == [
        "Coast Road Drive",
        "Coast to Coast Trail",
        "Craft Beer in Quebec",
        "Winter Driving Tips",
    ]
    assert selection.listed_missing == ["Gone Route"]


def test_page_counts(selection):
    assert selection.pages == 24
    assert selection.other_namespaces == 1
    assert selection.redirects == 2
    assert selection.main_articles == 21


def test_canadian_looking_misses_are_reported(selection):
    assert selection.missing_parents == {"Northern Ontario Wilds": 1}
    # A PartOfTopic place other than Canada, or one in a comment, is not selected.
    assert selection.dropped_canadian_looking == [
        "Greywater Park (IsPartOf: Northern Ontario Wilds)",
        "Hidden Canada Topic (PartOfTopic: Fernland)",
        "Pizza in Fernland and Canada (PartOfTopic: North America)",
    ]


def test_summary(selection):
    summary = format_summary(selection)
    assert f"Canadian articles:       13  ({REFERENCE_DUMP} dump: {REFERENCE_ARTICLES})" in summary
    assert "Nova Scotia                     6" in summary
    assert "(no province)                   4" in summary
    assert "Canada > Atlantic Canada" in summary
    assert "Canada-wide pages" in summary
    assert "  Canada > Quebec > Craft Beer in Quebec" in summary
    assert "Northern Ontario Wilds" in summary
    assert "WARNING: LISTED_PAGES not in the dump: Gone Route" in summary
    assert "WARNING: no articles for: Alberta" in summary


def test_no_warning_when_every_province_has_articles():
    articles = {name: Selected(["Canada", name], name) for name in canada.PROVINCES}
    assert "WARNING" not in format_summary(Selection(articles=articles))


def test_listed_pages_name_real_provinces():
    assert {p for p in LISTED_PAGES.values() if p is not None} <= set(PROVINCES)


def test_main_prints_the_summary(capsys):
    assert canada.main(["--dump", str(FIXTURE)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("dump:                    selection_sample.xml\n")
    assert "Canadian articles:       11" in out  # the real LISTED_PAGES are not in the fixture


def test_main_reports_a_missing_dump(tmp_path, capsys):
    assert canada.main(["--dump", str(tmp_path / "none.xml.bz2")]) == 1
    assert "selection failed" in capsys.readouterr().err


def test_main_reports_malformed_xml(tmp_path, capsys):
    bad = tmp_path / "bad.xml"
    bad.write_text("<mediawiki><page>", encoding="utf-8")
    assert canada.main(["--dump", str(bad)]) == 1
    assert "ParseError" in capsys.readouterr().err
