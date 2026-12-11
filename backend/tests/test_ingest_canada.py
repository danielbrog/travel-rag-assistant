from pathlib import Path

import pytest

from travel_guide.ingest import canada
from travel_guide.ingest.canada import Selected, Selection, format_summary, select_canadian
from travel_guide.ingest.dump import iter_pages

FIXTURE = Path(__file__).parent / "fixtures" / "selection_sample.xml"


@pytest.fixture(scope="module")
def selection() -> Selection:
    return select_canadian(iter_pages(FIXTURE, namespaces=None))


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
    }


def test_page_counts(selection):
    assert selection.pages == 17
    assert selection.other_namespaces == 1
    assert selection.redirects == 2
    assert selection.main_articles == 14


def test_canadian_looking_misses_are_reported(selection):
    assert selection.missing_parents == {"Northern Ontario Wilds": 1}
    assert selection.dropped_canadian_looking == [
        "Greywater Park (IsPartOf: Northern Ontario Wilds)"
    ]


def test_summary(selection):
    summary = format_summary(selection)
    assert "Canadian articles:       8" in summary
    assert "Nova Scotia                     4" in summary
    assert "(no province)                   2" in summary
    assert "Canada > Atlantic Canada" in summary
    assert "Northern Ontario Wilds" in summary
    assert "WARNING: Canadian article count 8 is outside" in summary
    assert "WARNING: no articles for: Alberta" in summary
    assert "WARNING: 2 articles have no province" in summary


def test_summary_without_warnings():
    articles = {
        f"Town {n}": Selected(["Canada", p, f"Town {n}"], p)
        for n, p in enumerate(canada.PROVINCES * 96)
    }
    summary = format_summary(Selection(articles=articles))
    assert summary.endswith("no warnings")


def test_main_prints_the_summary(capsys):
    assert canada.main(["--dump", str(FIXTURE)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("dump:                    selection_sample.xml\n")
    assert "Canadian articles:       8" in out


def test_main_reports_a_missing_dump(tmp_path, capsys):
    assert canada.main(["--dump", str(tmp_path / "none.xml.bz2")]) == 1
    assert "selection failed" in capsys.readouterr().err


def test_main_reports_malformed_xml(tmp_path, capsys):
    bad = tmp_path / "bad.xml"
    bad.write_text("<mediawiki><page>", encoding="utf-8")
    assert canada.main(["--dump", str(bad)]) == 1
    assert "ParseError" in capsys.readouterr().err
