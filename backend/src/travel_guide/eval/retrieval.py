"""python -m travel_guide.eval.retrieval: score retrieval on the eval's questions (DATABASE_URL).

Runs eval.check first and stops on any problem. Then each question is retrieved at k=8, exactly
as the app will, and again at k=20 for diagnosis only (docs/eval/retrieval.md). Prints a block per
question, the group summaries and R1 to stdout, and writes a review file (outside the repo) where
Daniel marks changes to the expected articles. Measurement, not a gate: exits 0 whenever it ran.
"""

import argparse
import contextlib
import io
import json
import statistics
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import psycopg

from travel_guide.config import get_settings
from travel_guide.db.connection import connect
from travel_guide.embeddings import Embedder
from travel_guide.eval import check
from travel_guide.eval.questions import Question, load_questions
from travel_guide.eval.scoring import (
    DIAGNOSIS_K,
    OFFICIAL_K,
    Score,
    Summary,
    r1_met,
    score,
    summarize,
)
from travel_guide.retrieve import Hit, InvalidRequest, RetrievalError, retrieve

WARM_UP = "warm-up query for the retrieval eval"


@dataclass(frozen=True)
class Result:
    question: Question
    hits: list[Hit]  # official run, k=8
    hits20: list[Hit]  # diagnosis run, k=20
    seconds: float  # the k=8 call: embedding plus search

    @property
    def score(self) -> Score:
        return score(
            self.question.expect_titles,
            [h.article_title for h in self.hits],
            [h.article_title for h in self.hits20],
        )


def run(
    conn: psycopg.Connection, questions: list[Question], *, embedder: Embedder | None = None
) -> list[Result]:
    retrieve(conn, WARM_UP, embedder=embedder)  # loads the model and the first index pages
    results = []
    for q in questions:
        started = time.perf_counter()
        hits = retrieve(conn, q.question, k=OFFICIAL_K, embedder=embedder, **q.filters)
        seconds = time.perf_counter() - started
        hits20 = retrieve(conn, q.question, k=DIAGNOSIS_K, embedder=embedder, **q.filters)
        results.append(Result(q, hits, hits20, seconds))
    return results


def format_result(result: Result) -> str:
    q, s = result.question, result.score
    rank = "-" if s.rank is None else s.rank
    lines = [f"{q.id}  rank {rank}  ({len(result.hits)} chunks, {result.seconds * 1000:.0f} ms)"]
    for i, hit in enumerate(result.hits[:3], 1):
        where = " › ".join(filter(None, [hit.article_title, hit.section]))
        lines.append(f"  {i}. {hit.similarity:.3f}  {where}")
    if q.group != "out_of_scope":
        provinces = {h.article_title: h.province for h in result.hits}
        lines.append(f"  in both:   {_titles(s.diff.both)}")
        added = [t + ("" if provinces[t] else " (no province)") for t in s.diff.added]
        lines.append(f"  added:     {_titles(added)}")
        missed = [f"{t} ({_rank(s.best_ranks[t])})" for t in s.diff.not_found]
        lines.append(f"  not found: {_titles(missed)}")
    if q.province:
        none = sum(h.province is None for h in result.hits)
        lines.append(f"  chunks from pages with no province in the top {OFFICIAL_K}: {none}")
    if any(q.filters.values()) and len(result.hits) < OFFICIAL_K:
        lines.append(f"  fewer than {OFFICIAL_K} chunks pass the filters: the exact search ran")
    return "\n".join(lines)


def _titles(titles: Sequence[str]) -> str:
    return "; ".join(titles) or "-"


def _rank(rank: int | None) -> str:
    return f"rank {rank} in {DIAGNOSIS_K}" if rank else f"not in {DIAGNOSIS_K}"


def format_summary(name: str, summary: Summary) -> str:
    n, hits = summary.n, summary.hits
    return "\n".join(
        [
            f"{name} ({n}): hit@1 {hits[1]}, hit@3 {hits[3]}, hit@8 {hits[8]}, hit@20 {hits[20]};"
            f" MRR@8 {summary.mrr:.2f}, MRR@20 {summary.mrr20:.2f}",
            f"  distinct articles: top 8 {summary.distinct:.1f} ({summary.distinct_families:.1f}"
            f" counting districts with their city), top 20 {summary.distinct20:.1f}"
            f" ({summary.distinct20_families:.1f})",
        ]
    )


def format_r1(summary: Summary) -> str:
    verdict = "met" if r1_met(summary.hits[8], summary.n) else "not met"
    share = summary.hits[8] / summary.n if summary.n else 0
    return (
        f"R1: {summary.hits[8]} of {summary.n} scored questions hit at 8 ({share:.0%}): {verdict}"
    )


def format_out_of_scope(results: list[Result]) -> str:
    """Each out-of-scope question's best similarity beside the scored questions' spread."""
    covered = [r.hits[0].similarity for r in results if r.question.group == "scored" and r.hits]
    lines = []
    if covered:
        low, mid, high = min(covered), statistics.median(covered), max(covered)
        lines.append(
            f"scored questions' top similarity: min {low:.3f}, median {mid:.3f}, max {high:.3f}"
        )
    for r in results:
        if r.question.group == "out_of_scope":
            top = f"{r.hits[0].similarity:.3f}" if r.hits else "no chunks"
            lines.append(f"  {r.question.id}: {top}")
    return "\n".join(lines)


def format_latency(results: list[Result]) -> str:
    ms = [r.seconds * 1000 for r in results]
    if not ms:
        return "latency: no questions"
    median, slowest = statistics.median(ms), max(ms)
    return f"latency (k={OFFICIAL_K}, this machine): median {median:.0f} ms, max {slowest:.0f} ms"


def review_file(results: list[Result]) -> str:
    """A TOML file listing, per question, what to review; changed_titles is for Daniel."""
    out = [
        '# Retrieval eval review. In changed_titles put "+Title" to add an article and',
        '# "-Title" to remove one; only articles better than the original picks, and remove only',
        "# when the article doesn't cover the topic. Claude applies them to questions.toml.",
    ]
    for r in results:
        if r.question.group == "out_of_scope":
            continue
        d = r.score.diff
        out += [
            "",
            "[[question]]",
            f"id = {_toml(r.question.id)}",
            f"question = {_toml(r.question.question)}",
            f"expect_titles = {_toml_list(r.question.expect_titles)}",
            f"added_titles = {_toml_list(d.added)}",
            f"not_found_titles = {_toml_list(d.not_found)}",
            "changed_titles = []",
        ]
    return "\n".join(out) + "\n"


def _toml(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)  # a JSON string is also a valid TOML string


def _toml_list(items: Sequence[str]) -> str:
    return "[" + ", ".join(_toml(t) for t in items) + "]"


def provenance() -> str:
    """The commit the run was made on, and whether the working tree had uncommitted changes."""
    here = Path(__file__).parent

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", *args], cwd=here, capture_output=True, text=True, timeout=5, check=True
        )
        return done.stdout.strip()

    try:
        sha = git("rev-parse", "--short", "HEAD")
        dirty = git("status", "--porcelain", "--untracked-files=no")
    except (OSError, subprocess.SubprocessError):
        return "commit: unknown"
    return f"commit: {sha}" + (" (with uncommitted changes)" if dirty else "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    processed = get_settings().data_dir / "processed"
    review = processed / "eval-review.toml"
    parser.add_argument("--review", type=Path, default=review, help=f"default {review}")
    parser.add_argument(
        "--output", type=Path, help="write the report here as UTF-8 instead of to the console"
    )
    args = parser.parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")
    header = io.StringIO()
    with contextlib.redirect_stdout(header):  # check's lines go into the report too
        code = check.main()
    if code:
        print(header.getvalue(), end="")
        return code
    try:
        questions = load_questions()
        with connect() as conn:
            results = run(conn, questions)
        args.review.parent.mkdir(parents=True, exist_ok=True)
        args.review.write_text(review_file(results), encoding="utf-8")
        report = header.getvalue() + format_report(results) + f"review file: {args.review}\n"
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(report, encoding="utf-8")
    except (InvalidRequest, RetrievalError, psycopg.Error, OSError) as exc:
        print(f"eval failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    if args.output:
        print(f"report: {args.output}")
    else:
        print(report, end="")
    return 0


def format_report(results: list[Result]) -> str:
    """Everything after check's header: provenance, a block per question, summaries and R1."""
    lines = [provenance()]
    lines += [f"\n{format_result(result)}" for result in results]
    lines.append("")
    groups = {
        g: [r.score for r in results if r.question.group == g] for g in ("scored", "regression")
    }
    lines += [format_summary(name, summarize(scores)) for name, scores in groups.items()]
    lines += [
        format_r1(summarize(groups["scored"])),
        format_out_of_scope(results),
        format_latency(results),
    ]
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.exit(main())
