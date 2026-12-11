"""Needs the embedding model: downloaded on first run into FASTEMBED_CACHE_PATH (about 90 MB)."""

import json
from pathlib import Path

import numpy as np
import pytest

from travel_guide.config import get_settings
from travel_guide.embeddings import DIMENSIONS, MAX_TOKENS, MODEL_NAME, Embedder
from travel_guide.ingest import embed
from travel_guide.ingest.chunk import chunk_article
from travel_guide.ingest.parse import parse_dump, write_articles

FIXTURES = Path(__file__).parent / "fixtures"
SNAPSHOT = json.loads((FIXTURES / "embedding_snapshot.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def embedder() -> Embedder:
    return Embedder()


def test_vectors_match_the_snapshot(embedder):
    # A failure means fastembed or the model files changed the vectors: every chunk would need
    # re-embedding before queries match (ADR 0013). Tolerance covers onnxruntime differences
    # between Windows and Linux (about 1e-6).
    assert SNAPSHOT["model"] == MODEL_NAME
    texts = [t["text"] for t in SNAPSHOT["texts"]]
    vectors = embedder.embed(texts)
    assert vectors.shape == (len(texts), DIMENSIONS)
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5)
    for saved, vector in zip(SNAPSHOT["texts"], vectors, strict=True):
        assert float(np.dot(vector, saved["vector"])) >= 0.9999, saved["text"][:40]
        assert len(embedder.token_spans(saved["text"])) == saved["tokens"]


def test_text_past_the_limit_is_cut_off(embedder):
    long_text = SNAPSHOT["texts"][-1]["text"]
    spans = embedder.token_spans(long_text)
    assert len(spans) > MAX_TOKENS
    head = long_text[: spans[MAX_TOKENS - 1][1]]
    whole, cut = embedder.embed([long_text, head])
    assert float(np.dot(whole, cut)) >= 0.9999


def test_real_chunks_fit_the_model(embedder):
    articles = parse_dump(FIXTURES / "parse_sample.xml")
    # Plus a long section, so splitting runs with real word pieces (accents, numbers, units).
    long_text = SNAPSHOT["texts"][1]["text"] + " " + SNAPSHOT["texts"][-1]["text"] * 3
    city = articles[2]
    articles.append(
        city.model_copy(
            update={"sections": [city.sections[0].model_copy(update={"text": long_text})]}
        )
    )
    for article in articles:
        chunks = chunk_article(article, embedder)
        for chunk in chunks:
            assert len(embedder.token_spans(chunk.embed_text)) <= MAX_TOKENS, chunk.key


def test_dry_run_prints_the_measurements(embedder, tmp_path, monkeypatch, capsys):
    processed = tmp_path / "processed"
    processed.mkdir()
    write_articles(processed / "articles.jsonl", parse_dump(FIXTURES / "parse_sample.xml"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(embed, "Embedder", lambda: embedder)
    get_settings.cache_clear()
    try:
        assert embed.main(["--dry-run"]) == 0
    finally:
        get_settings.cache_clear()
    out = capsys.readouterr().out
    assert "articles:        4" in out
    assert "listing chunks:  10" in out
    assert "database:" not in out  # never touches it


def test_empty_input_is_refused(tmp_path, monkeypatch, capsys):
    (tmp_path / "processed").mkdir()
    (tmp_path / "processed" / "articles.jsonl").write_text("", encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        assert embed.main([]) == 1
    finally:
        get_settings.cache_clear()
    assert "no articles" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("url", "local"),
    [
        ("postgresql://travel@127.0.0.1:5432/travel", True),
        ("postgresql://travel@localhost/travel", True),
        ("postgresql://travel@[::1]/travel", True),
        ("postgresql:///travel", True),  # Unix socket
        ("postgresql://db.example.com/travel", False),
    ],
)
def test_database_is_named_local_or_remote(url, local):
    assert embed._is_local(url) is local


@pytest.mark.parametrize("limit", ["0", "-5"])
def test_limit_must_be_positive(limit, capsys):
    with pytest.raises(SystemExit):
        embed.main(["--limit", limit])
    assert "must be 1 or more" in capsys.readouterr().err
