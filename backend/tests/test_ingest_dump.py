import bz2
from datetime import UTC, datetime
from pathlib import Path

import pytest

from travel_guide.ingest.dump import iter_pages, newest_dump

FIXTURE = Path(__file__).parent / "fixtures" / "selection_sample.xml"


def test_plain_and_bz2_give_the_same_pages(tmp_path):
    compressed = tmp_path / "sample.xml.bz2"
    compressed.write_bytes(bz2.compress(FIXTURE.read_bytes()))
    assert list(iter_pages(compressed)) == list(iter_pages(FIXTURE))


def test_main_namespace_only_by_default():
    titles = [p.title for p in iter_pages(FIXTURE)]
    assert len(titles) == 23
    assert "Wikivoyage:Canada notes" not in titles


def test_all_namespaces_on_request():
    pages = list(iter_pages(FIXTURE, namespaces=None))
    assert len(pages) == 24
    assert {p.ns for p in pages} == {0, 4}


def test_redirects_from_element_and_from_text():
    pages = {p.title: p for p in iter_pages(FIXTURE)}
    assert pages["Marlowe harbour (NS)"].redirect == "Marlowe Harbour"
    assert pages["Old Marlowe"].redirect == "Marlowe Harbour#History"  # no <redirect> element
    assert pages["Marlowe Harbour"].redirect is None


def test_text_and_timestamp():
    canada = next(p for p in iter_pages(FIXTURE) if p.title == "Canada")
    assert "{{IsPartOf|North America}}" in canada.text
    assert canada.timestamp == datetime(2026, 11, 2, 10, 0, tzinfo=UTC)


def test_page_without_ns_is_an_error(tmp_path):
    bad = tmp_path / "bad.xml"
    bad.write_text("<mediawiki><page><title>X</title></page></mediawiki>", encoding="utf-8")
    with pytest.raises(ValueError, match="no <ns>"):
        list(iter_pages(bad))


def test_newest_dump_picks_the_latest_dated_file(tmp_path):
    for name in (
        "enwikivoyage-20261101-pages-articles.xml.bz2",
        "enwikivoyage-20261201-pages-articles.xml.bz2",
        "enwikivoyage-20270101-pages-articles.xml.bz2.part",
        "enwikivoyage-latest-pages-articles.xml.bz2",
        "enwikivoyage-20270101-pages-articles-multistream.xml.bz2",
    ):
        (tmp_path / name).touch()
    assert newest_dump(tmp_path).name == "enwikivoyage-20261201-pages-articles.xml.bz2"


def test_newest_dump_without_a_dump(tmp_path):
    with pytest.raises(FileNotFoundError, match="ingest.download"):
        newest_dump(tmp_path)
