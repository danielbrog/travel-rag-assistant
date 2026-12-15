"""Scoring for the retrieval eval (no database)."""

import pytest

from travel_guide.eval.scoring import diff, family, first_rank, r1_met, score, summarize


@pytest.mark.parametrize(
    ("hits", "n", "met"),
    [(25, 31, True), (24, 31, False), (4, 5, True), (3, 5, False), (0, 0, False)],
)
def test_r1_needs_four_in_five(hits, n, met):
    assert r1_met(hits, n) is met


def test_first_rank_counts_districts_with_their_city():
    titles = ["Halifax", "Toronto/Chinatown", "Toronto"]
    assert first_rank(["Toronto"], titles) == 2
    assert first_rank(["Ottawa"], titles) is None
    assert first_rank(["Toronto"], []) is None


def test_the_diff_splits_the_top_8():
    d = diff(["Toronto", "Ottawa"], ["Toronto/Chinatown", "Halifax", "Halifax", "Toronto"])
    assert d.both == ("Toronto",)
    assert d.added == ("Halifax",)  # once, and never a district of an expected title
    assert d.not_found == ("Ottawa",)


def test_a_score_reads_hits_from_the_right_run():
    official = ["A", "B", "C", "D", "E", "F", "G", "Banff"]
    s = score(["Banff"], official, official + ["Jasper"] * 12)
    assert (s.rank, s.hit(1), s.hit(3), s.hit(8), s.hit(20)) == (8, False, False, True, True)
    missed = score(["Jasper"], official, official + ["Jasper"] * 12)
    assert (missed.rank, missed.rank20, missed.hit(8), missed.hit(20)) == (None, 9, False, True)
    assert missed.best_ranks == {"Jasper": 9}


def test_distinct_counts_titles_and_families():
    s = score([], ["Toronto", "Toronto/Chinatown", "Halifax", "Halifax"], ["Toronto"])
    assert (s.distinct, s.distinct_families, s.distinct20, s.distinct20_families) == (3, 2, 1, 1)
    assert family("Toronto/Yonge-Dundas") == "Toronto"


def test_summaries_average_over_questions():
    first = score(["A"], ["A"], ["A"])  # rank 1
    fourth = score(["A"], ["B", "C", "D", "A"], ["B", "C", "D", "A"])  # rank 4
    miss = score(["A"], ["B"], ["B"] * 9 + ["A"])  # not in 8, rank 10 in 20
    summary = summarize([first, fourth, miss])
    assert summary.n == 3
    assert summary.hits == {1: 1, 3: 1, 8: 2, 20: 3}
    assert summary.mrr == pytest.approx((1 + 1 / 4 + 0) / 3)
    assert summary.mrr20 == pytest.approx((1 + 1 / 4 + 1 / 10) / 3)
    assert summarize([]).n == 0
