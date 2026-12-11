import re
from datetime import UTC, datetime

from travel_guide.ingest.chunk import MIN_TEXT_TOKENS, chunk_article
from travel_guide.ingest.models import Article, Listing, Section


class Words:
    """One token per whitespace-separated word: easy to count by eye."""

    def token_spans(self, text: str) -> list[tuple[int, int]]:
        return [m.span() for m in re.finditer(r"\S+", text)]


def article(*sections: Section, title="Marlowe", province="Nova Scotia") -> Article:
    return Article(
        title=title,
        source_url="https://en.wikivoyage.org/wiki/Marlowe",
        region_path=["Canada", "Nova Scotia", title],
        province=province,
        article_type="city",
        article_quality="usable",
        lat=None,
        lon=None,
        last_edited=datetime(2026, 11, 1, tzinfo=UTC),
        sections=list(sections),
    )


def words(n: int, start: int = 0) -> str:
    return " ".join(f"w{k}" for k in range(start, start + n))


def section(text="", path=(), listings=()) -> Section:
    return Section(path=list(path), text=text, listings=list(listings))


def test_short_section_is_one_chunk_with_a_heading():
    lead = section(words(12))
    eat = section(words(12, 100), path=["Do", "Winter sports"])
    first, second = chunk_article(article(lead, eat), Words())
    assert (first.key, first.kind, first.section) == ("Marlowe#s0#t0", "text", None)
    assert first.embed_text == "Marlowe, Nova Scotia\n" + words(12)
    assert first.content == words(12)
    assert second.section == "Do › Winter sports"
    assert second.embed_text.startswith("Marlowe, Nova Scotia › Do › Winter sports\n")


def test_province_left_out_when_missing_or_the_article_itself():
    text = section(words(12))
    assert chunk_article(article(text, province=None), Words())[0].embed_text.startswith(
        "Marlowe\n"
    )
    own = chunk_article(article(text, title="Nova Scotia"), Words())[0]
    assert own.embed_text.startswith("Nova Scotia\n")


def test_long_section_packs_lines_with_overlap_and_the_heading_in_the_budget():
    lines = [words(10, k * 10) for k in range(20)]  # 200 words in 20 lines
    chunks = chunk_article(article(section("\n".join(lines))), Words(), target=80, overlap=12)
    # The heading "Marlowe, Nova Scotia" is 3 tokens, so 77 are left: 7 whole lines.
    assert all(len(c.embed_text.split()) <= 80 for c in chunks)
    assert chunks[0].content == "\n".join(lines[:7])
    assert chunks[1].content.startswith(lines[6] + "\n")  # one 10-word line of overlap
    assert chunks[-1].content.endswith(lines[-1])
    assert [c.key for c in chunks] == [f"Marlowe#s0#t{n}" for n in range(len(chunks))]


def test_oversize_line_falls_back_to_sentences_then_windows():
    sentences = " ".join(f"{words(8, k * 8)}." for k in range(12))  # one 96-word line
    run_on = words(200, 500)  # no sentence breaks at all
    chunks = chunk_article(article(section(f"{sentences}\n{run_on}")), Words(), target=80)
    assert all(len(c.embed_text.split()) <= 80 for c in chunks)
    joined = " ".join(c.content for c in chunks)
    assert "w95." in joined and "w699" in joined  # nothing lost, always progresses
    assert chunks[0].content.endswith(".")  # cut at a sentence end


def test_tiny_text_chunks_and_listings_only_sections_give_no_text_chunk():
    tiny = section(words(MIN_TEXT_TOKENS - 1))
    listings_only = section("", path=["Eat"], listings=[Listing(type="eat", name="Chowder")])
    chunks = chunk_article(article(tiny, listings_only), Words())
    assert [c.kind for c in chunks] == ["listing"]


def test_listing_paragraph_keeps_contacts_out_of_the_embedded_text():
    item = Listing(
        type="eat",
        name="Bluenose II Restaurant",
        address="1824 Hollis St",
        directions="by the ferry",
        price="$12–25",
        hours="7AM–9PM daily",
        content="Classic diner known for seafood chowder.",
        phone="+1 902 555 0100",
        url="https://example.org",
        checkin="3PM",
        lat=44.6,
        lon=-63.6,
    )
    chunk = chunk_article(article(section("", path=["Eat"], listings=[item])), Words())[0]
    assert chunk.key == "Marlowe#s0#l0"
    assert chunk.embed_text == (
        "Bluenose II Restaurant (Eat, Marlowe, Nova Scotia). 1824 Hollis St. by the ferry. "
        "Price: $12–25. Hours: 7AM–9PM daily. Classic diner known for seafood chowder."
    )
    assert chunk.content == chunk.embed_text + (
        " Check-in: 3PM. Phone: +1 902 555 0100. Website: https://example.org."
    )
    assert (chunk.listing_type, chunk.listing_name, chunk.lat, chunk.lon) == (
        "eat",
        "Bluenose II Restaurant",
        44.6,
        -63.6,
    )


def test_listing_without_name_or_section_and_empty_listings():
    nameless = Listing(type="see", content="A lighthouse.", lat=44.0)  # one-sided point
    empty = Listing(type="do")
    chunks = chunk_article(article(section("", listings=[nameless, empty])), Words())
    assert len(chunks) == 1
    assert chunks[0].embed_text == "See, Marlowe, Nova Scotia. A lighthouse."
    assert (chunks[0].listing_name, chunks[0].lat, chunks[0].lon) == (None, None, None)


def test_same_input_gives_same_chunks():
    a = article(section(words(300)), section(words(20), path=["See"]))
    assert chunk_article(a, Words()) == chunk_article(a, Words())
    keys = [c.key for c in chunk_article(a, Words())]
    assert len(keys) == len(set(keys))
