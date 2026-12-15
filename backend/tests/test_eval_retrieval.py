"""Formatting, the review file and main() of the retrieval eval run (no database)."""

import contextlib
import subprocess
import tomllib
from datetime import UTC, datetime

from travel_guide.eval import retrieval
from travel_guide.eval.questions import Question
from travel_guide.eval.retrieval import (
    Result,
    format_out_of_scope,
    format_r1,
    format_result,
    format_summary,
    provenance,
    review_file,
)
from travel_guide.eval.scoring import summarize
from travel_guide.retrieve import Hit, RetrievalError


def hit(title, similarity=0.5, province="Ontario", section="See") -> Hit:
    return Hit(
        chunk_key=f"{title}#s0#t0",
        article_title=title,
        source_url="https://en.wikivoyage.org/",
        section=section,
        chunk_kind="text",
        listing_type=None,
        listing_name=None,
        content="text",
        similarity=similarity,
        last_edited=datetime(2026, 12, 1, tzinfo=UTC),
        province=province,
        region_path=["Canada"],
        article_type="city",
        article_quality="guide",
        lat=None,
        lon=None,
    )


def question(**change) -> Question:
    base = {
        "id": "dim-sum",
        "question": 'good "dim sum"',
        "group": "scored",
        "category": "filtered",
        "province": "Ontario",
        "expect_titles": ["Toronto", "Ottawa"],
        "evidence": "dim sum",
    }
    return Question(**(base | change))


RESULT = Result(
    question(),
    [hit("Prairies", 0.7, None), hit("Toronto/Chinatown", 0.6, section=None)],
    [hit("Prairies", 0.7, None), hit("Toronto/Chinatown", 0.6), hit("Ottawa", 0.4)],
    0.012,
)


def test_a_result_block_shows_rank_top_three_and_the_diff():
    lines = format_result(RESULT).splitlines()
    assert lines[0] == "dim-sum  rank 2  (2 chunks, 12 ms)"
    assert lines[1] == "  1. 0.700  Prairies › See"
    assert lines[2] == "  2. 0.600  Toronto/Chinatown"
    assert "  in both:   Toronto" in lines
    assert "  added:     Prairies (no province)" in lines
    assert "  not found: Ottawa (rank 3 in 20)" in lines
    assert "  chunks from pages with no province in the top 8: 1" in lines
    assert "  fewer than 8 chunks pass the filters: the exact search ran" in lines


def test_a_miss_and_an_out_of_scope_question():
    miss = Result(question(province=None), [hit("Halifax")], [hit("Halifax")], 0.01)
    text = format_result(miss)
    assert text.startswith("dim-sum  rank -")
    assert "not found: Toronto (not in 20); Ottawa (not in 20)" in text
    assert "exact search" not in text  # no filter
    out = Question(id="out-nyc", question="NYC?", group="out_of_scope", category="out")
    assert "in both" not in format_result(Result(out, [], [], 0.0))


def test_summary_r1_and_out_of_scope_lines():
    s = summarize([RESULT.score])
    assert format_summary("scored", s).startswith(
        "scored (1): hit@1 0, hit@3 1, hit@8 1, hit@20 1;"
    )
    assert format_r1(s) == "R1: 1 of 1 scored questions hit at 8 (100%): met"
    out = Question(id="out-nyc", question="NYC?", group="out_of_scope", category="out")
    text = format_out_of_scope([RESULT, Result(out, [hit("Toronto", 0.3)], [], 0.0)])
    assert text.splitlines() == [
        "scored questions' top similarity: min 0.700, median 0.700, max 0.700",
        "  out-nyc: 0.300",
    ]


def test_the_review_file_is_valid_toml_with_an_empty_change_list():
    out = Question(id="out-nyc", question="NYC?", group="out_of_scope", category="out")
    data = tomllib.loads(review_file([RESULT, Result(out, [], [], 0.0)]))
    assert data["question"] == [
        {
            "id": "dim-sum",
            "question": 'good "dim sum"',
            "expect_titles": ["Toronto", "Ottawa"],
            "added_titles": ["Prairies"],
            "not_found_titles": ["Ottawa"],
            "changed_titles": [],
        }
    ]


def test_provenance_names_the_commit_and_uncommitted_changes(monkeypatch):
    outputs = iter(["abc1234\n", " M backend/x.py\n"])

    def fake_run(args, **kwargs):
        return subprocess.CompletedProcess(args, 0, stdout=next(outputs))

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert provenance() == "commit: abc1234 (with uncommitted changes)"

    def no_git(args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(subprocess, "run", no_git)
    assert provenance() == "commit: unknown"


def test_main_stops_when_the_check_fails(monkeypatch, tmp_path):
    monkeypatch.setattr(retrieval.check, "main", lambda: 1)
    monkeypatch.setattr(retrieval, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    assert retrieval.main(["--review", str(tmp_path / "r.toml")]) == 1
    assert not (tmp_path / "r.toml").exists()


def test_main_exits_1_on_a_database_error(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(retrieval.check, "main", lambda: 0)
    monkeypatch.setattr(retrieval, "load_questions", lambda: [])
    monkeypatch.setattr(retrieval, "connect", lambda: contextlib.nullcontext(None))

    def not_loaded(*args, **kwargs):
        raise RetrievalError("database not loaded: run ingest.embed")

    monkeypatch.setattr(retrieval, "run", not_loaded)
    assert retrieval.main(["--review", str(tmp_path / "r.toml")]) == 1
    err = capsys.readouterr().err
    assert err == "eval failed: RetrievalError: database not loaded: run ingest.embed\n"


def test_review_strings_survive_tabs_and_newlines():
    odd = Question(**{**question().model_dump(), "id": "odd", "question": "tab\there\nand \\ é"})
    data = tomllib.loads(review_file([Result(odd, [], [], 0.0)]))
    assert data["question"][0]["question"] == "tab\there\nand \\ é"
