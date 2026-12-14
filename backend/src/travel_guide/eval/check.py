"""python -m travel_guide.eval.check: check questions.toml against the loaded DATABASE_URL.

Prints which database it read (local or remote), the ingest recipe, the counts, and every
problem with the questions. Exits 1 on any problem, so the scoring run can trust what it reads.
"""

import io
import sys
from collections import Counter

import psycopg
from pydantic import ValidationError

from travel_guide.config import get_settings
from travel_guide.db.connection import connect, is_local
from travel_guide.embeddings import MODEL_NAME
from travel_guide.eval.preflight import check_questions
from travel_guide.eval.questions import load_questions


def main() -> int:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")
    try:
        questions = load_questions()
    except (ValidationError, ValueError) as exc:
        print(f"questions.toml is invalid:\n{exc}", file=sys.stderr)
        return 1
    groups = Counter(q.group for q in questions)
    print(
        f"questions: {len(questions)} ({', '.join(f'{g} {n}' for g, n in sorted(groups.items()))})"
    )
    print(f"database: {'local' if is_local(get_settings().database_url) else 'remote'}")
    try:
        with connect() as conn:
            recipes = conn.execute(
                "SELECT embedding_model, chunker_version FROM ingest_recipes"
            ).fetchall()
            articles, chunks = conn.execute(
                "SELECT (SELECT count(*) FROM articles), (SELECT count(*) FROM chunks)"
            ).fetchone()
            problems = check_questions(conn, questions)
    except psycopg.Error as exc:
        print(f"check failed: {type(exc).__name__}", file=sys.stderr)
        return 1
    for model, version in recipes:
        print(f"recipe: {model}, chunker {version}")
    print(f"loaded: {articles} articles, {chunks} chunks")
    if [model for model, _ in recipes] != [MODEL_NAME]:
        problems.insert(0, f"database: expected one ingest recipe, built with {MODEL_NAME}")
    for problem in problems:
        print(problem)
    print(f"{len(problems)} problems" if problems else "all questions check out")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
