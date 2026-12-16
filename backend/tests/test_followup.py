"""followup/: which texts a follow-up searches, and how their results are merged."""

import pytest
from conftest import live_enabled
from fakes import hit

from travel_guide.followup import get_strategy
from travel_guide.followup.concat import (
    EARLIER_CHARS,
    FIRST_CHUNKS,
    FOLLOWUP_CHUNKS,
    ConcatRoundRobin,
    merge,
    search_texts,
)
from travel_guide.retrieve import MAX_QUESTION_CHARS


def test_a_first_question_is_searched_alone():
    assert search_texts("Banff?", [], None) == ["Banff?"]


def test_question_alone_first_then_each_earlier_question_newest_first():
    texts = search_texts("Restaurants?", ["Toronto?", "Banff?", "Ottawa?"], None)
    assert texts == [
        "Restaurants?",
        "Ottawa? Restaurants?",
        "Banff? Restaurants?",
        "Toronto? Restaurants?",
    ]


def test_the_suggestion_comes_first():
    texts = search_texts("yes", ["Toronto?"], "Toronto restaurants?")
    assert texts == ["yes", "Toronto restaurants? yes", "Toronto? yes"]


def test_blank_earlier_questions_are_skipped():
    assert search_texts("Q", ["  ", ""], None) == ["Q"]


def test_long_texts_keep_the_new_question_and_fit_retrieve():
    _, text = search_texts("N" * 800, ["E" * 2000], None)
    assert text == "E" * 199 + " " + "N" * 800
    assert len(text) == MAX_QUESTION_CHARS
    _, text = search_texts("Q?", ["E" * 2000], None)
    assert text == "E" * EARLIER_CHARS + " Q?"
    assert search_texts("N" * 1000, ["Earlier?"], None) == ["N" * 1000]  # no room left


def lists(*sizes, start=0):
    return [[hit(start + 100 * i + n) for n in range(1, size + 1)] for i, size in enumerate(sizes)]


def keys(hits):
    return [h.chunk_key for h in hits]


@pytest.mark.parametrize("n", [1, 2, 3, 4])
def test_equal_shares_in_turns(n):
    merged = keys(merge(lists(*[12] * n), 12))
    share = 12 // n
    expected = [f"chunk-{100 * i + r}" for r in range(1, share + 1) for i in range(n)]
    assert merged == expected


def test_three_searches_give_four_each():
    merged = keys(merge(lists(12, 12, 12), 12))
    for i in range(3):
        mine = [f"chunk-{100 * i + n}" for n in range(1, 5)]
        assert all(k in merged for k in mine)
        assert f"chunk-{100 * i + 5}" not in merged


def test_a_taken_chunk_makes_way_for_the_next_one():
    a_list = [hit(1), hit(2), hit(3)]
    b_list = [hit(1), hit(7), hit(8)]
    assert keys(merge([a_list, b_list], 4)) == ["chunk-1", "chunk-7", "chunk-2", "chunk-8"]


def test_a_short_list_leaves_its_slots_to_the_others():
    merged = keys(merge(lists(2, 12), 12))
    assert merged == ["chunk-1", "chunk-101", "chunk-2"] + [f"chunk-{n}" for n in range(102, 111)]


def test_fewer_chunks_than_slots_sends_what_there_is():
    assert len(merge(lists(3, 2), 12)) == 5
    assert merge([[], []], 12) == []
    assert merge([], 12) == []


class RecordingSearch:
    def __init__(self):
        self.calls = []

    def __call__(self, text, k):
        self.calls.append((text, k))
        return [hit(len(self.calls) * 100 + n) for n in range(1, k + 1)]


def test_strategy_first_question_and_follow_up():
    search = RecordingSearch()
    assert len(ConcatRoundRobin().retrieve(search, "Q", [], None)) == FIRST_CHUNKS
    assert search.calls == [("Q", FIRST_CHUNKS)]
    search = RecordingSearch()
    assert len(ConcatRoundRobin().retrieve(search, "Q", ["A", "B"], "S")) == FOLLOWUP_CHUNKS
    assert search.calls == [("Q", 12), ("S Q", 12), ("B Q", 12), ("A Q", 12)]


def test_empty_history_with_a_suggestion_is_two_searches_of_12():
    search = RecordingSearch()
    ConcatRoundRobin().retrieve(search, "yes", [], "Toronto food?")
    assert search.calls == [("yes", 12), ("Toronto food? yes", 12)]


def test_get_strategy_returns_the_default():
    assert isinstance(get_strategy(), ConcatRoundRobin)


@pytest.mark.parametrize(
    ("environ", "enabled"),
    [({}, False), ({"RUN_LIVE_TESTS": "0"}, False), ({"RUN_LIVE_TESTS": " 1 "}, True)],
)
def test_live_tests_run_only_when_asked(environ, enabled):
    assert live_enabled(environ) is enabled
