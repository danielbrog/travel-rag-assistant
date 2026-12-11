from pathlib import Path

import pytest

from travel_guide.ingest import parse
from travel_guide.ingest.canada import REFERENCE_ARTICLES, REFERENCE_DUMP, REFERENCE_LISTINGS
from travel_guide.ingest.models import Article
from travel_guide.ingest.parse import format_summary, parse_dump, write_articles

FIXTURE = Path(__file__).parent / "fixtures" / "parse_sample.xml"


@pytest.fixture(scope="module")
def articles() -> list[Article]:
    return parse_dump(FIXTURE)


def test_only_canadian_articles_are_parsed(articles):
    # The redirect (Marlowe) and the non-Canadian page (Fernland) are left out.
    assert [(a.title, a.province) for a in articles] == [
        ("Canada", None),
        ("Nova Scotia", "Nova Scotia"),
        ("Marlowe Harbour", "Nova Scotia"),
        ("Winter Roads", None),
    ]


def test_region_page(articles):
    nova_scotia = articles[1]
    assert (nova_scotia.article_type, nova_scotia.article_quality) == ("region", "usable")
    assert [(s.path, s.text) for s in nova_scotia.sections] == [
        ([], "Nova Scotia is an invented seaside province."),
        (
            ["Regions"],
            "Tidewater Coast: Fishing villages and long beaches. (Marlowe Harbour, Fernby)\n"
            "Greyhills: Rolling farmland.",
        ),
        (["Cities"], "Marlowe Harbour: The invented capital, with a busy port."),
    ]


def test_city_page(articles):
    city = articles[2]
    assert city.region_path == ["Canada", "Nova Scotia", "Marlowe Harbour"]
    assert (city.lat, city.lon) == (44.5, -63.5)
    assert [s.path for s in city.sections] == [
        [],
        ["Get in"],
        ["Do"],
        ["Do", "Winter sports"],
        ["Do", "Winter sports", "Cross-country"],
        ["Eat"],
        ["Sleep"],
        ["Drink"],
        ["Buy"],
        ["See"],
    ]
    by_path = {tuple(s.path): s for s in city.sections}
    assert (
        by_path[()].text
        == "Marlowe Harbour is an invented port town of 12 km² on the tidewater coast."
    )
    assert by_path[("Do", "Winter sports")].text == (
        "Winters reach -20 °C, and the town hill opens in December."
    )
    assert (
        by_path[("Do", "Winter sports", "Cross-country")].text
        == "Trail | Length\nLighthouse loop | 5 km"
    )
    eat = by_path[("Eat",)].listings
    assert [(listing.type, listing.name, listing.url) for listing in eat] == [
        ("eat", "Chowder House", None),  # javascript: url dropped
        ("listing", "Night Market", None),
        ("listing", "Marlowe Cooking School", None),
    ]
    assert by_path[("Sleep",)].listings[0].checkin == "3PM"


def test_canada_wide_topic(articles):
    topic = articles[3]
    assert topic.region_path == ["Canada", "Winter Roads"]
    # {{informativetopic}} is an old name for {{usabletopic}}.
    assert (topic.article_type, topic.article_quality) == ("topic", "usable")
    assert [(s.path, s.text) for s in topic.sections] == [
        ([], "Winter roads in the invented north need care."),
        (["Tires"], "Carry chains on mountain passes."),
    ]


def test_jsonl_round_trip(articles, tmp_path):
    out = tmp_path / "processed" / "articles.jsonl"
    write_articles(out, articles)
    lines = out.read_text(encoding="utf-8").splitlines()
    assert [Article.model_validate_json(line) for line in lines] == articles
    assert list(out.parent.iterdir()) == [out]  # no .tmp left behind


def test_summary(articles):
    summary = format_summary(articles, "sample.xml")
    assert summary.startswith("dump:          sample.xml\n")
    # Fixture counts are fixed; the bracketed reference changes when a new dump is checked.
    assert f"articles:      4  ({REFERENCE_DUMP} dump: {REFERENCE_ARTICLES})" in summary
    assert f"listings:      10  ({REFERENCE_DUMP} dump: {REFERENCE_LISTINGS})" in summary
    assert "  go               1" in summary
    assert "with coordinates: 2 articles, 2 listings" in summary
    assert "article types:     country 1, region 1, city 1, topic 1" in summary
    assert "WARNING" not in summary


def test_summary_warns_about_a_missing_listing_type(articles):
    assert "WARNING: no listings of type: see, do, buy, eat, drink, sleep, go, listing" in (
        format_summary(articles[:2])
    )


def test_main_writes_the_file(tmp_path, capsys):
    out = tmp_path / "articles.jsonl"
    assert parse.main(["--dump", str(FIXTURE), "--out", str(out)]) == 0
    assert len(out.read_text(encoding="utf-8").splitlines()) == 4
    assert f"wrote {out}" in capsys.readouterr().out


def test_main_reports_a_missing_dump(tmp_path, capsys):
    assert parse.main(["--dump", str(tmp_path / "none.xml"), "--out", str(tmp_path / "x")]) == 1
    assert "parse failed" in capsys.readouterr().err


def test_an_error_names_the_article_and_writes_nothing(tmp_path, monkeypatch, capsys):
    def broken(page, title, selected):
        raise KeyError("boom")

    monkeypatch.setattr(parse, "parse_article", broken)
    out = tmp_path / "articles.jsonl"
    assert parse.main(["--dump", str(FIXTURE), "--out", str(out)]) == 1
    assert "cannot parse article 'Canada'" in capsys.readouterr().err
    assert not out.exists()
