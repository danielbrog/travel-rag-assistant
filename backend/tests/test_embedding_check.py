"""The snapshot check, with a fake embedder (no model needed), and the image's source rule."""

import json
from pathlib import Path

import numpy as np
import pytest

from travel_guide import embedding_check
from travel_guide.embedding_check import problems

BACKEND = Path(__file__).resolve().parents[1]
SNAPSHOT = json.loads(
    (BACKEND / "tests" / "fixtures" / "embedding_snapshot.json").read_text(encoding="utf-8")
)


class FakeEmbedder:
    """Answers with the snapshot's own vectors and token counts, unless told otherwise."""

    def __init__(self, vectors=None, tokens=None):
        self.vectors = (
            np.array([t["vector"] for t in SNAPSHOT["texts"]], dtype=np.float32)
            if vectors is None
            else vectors
        )
        self.tokens = {t["text"]: t["tokens"] for t in SNAPSHOT["texts"]} | (tokens or {})

    def embed(self, texts):
        return self.vectors

    def token_spans(self, text):
        return [(0, 1)] * self.tokens[text]


def unit(vectors):
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


def test_matching_embedder_has_no_problems():
    assert problems(FakeEmbedder(unit(FakeEmbedder().vectors)), SNAPSHOT) == []


def test_a_changed_vector_is_reported():
    vectors = unit(FakeEmbedder().vectors)
    vectors[1] = vectors[0]  # a different text's vector: unit length, wrong direction
    found = problems(FakeEmbedder(vectors), SNAPSHOT)
    assert len(found) == 1
    assert "cosine" in found[0]


def test_a_changed_token_count_is_reported():
    text = SNAPSHOT["texts"][0]["text"]
    vectors = unit(FakeEmbedder().vectors)
    found = problems(FakeEmbedder(vectors, {text: 999}), SNAPSHOT)
    assert found == [f"{text[:40]!r}: 999 tokens, snapshot has {SNAPSHOT['texts'][0]['tokens']}"]


def test_wrong_shape_is_reported():
    found = problems(FakeEmbedder(np.zeros((1, 3), dtype=np.float32)), SNAPSHOT)
    assert found and "shape" in found[0]


def test_another_model_is_reported():
    assert problems(FakeEmbedder(), SNAPSHOT | {"model": "other/model"}) == [
        "snapshot is for other/model, not sentence-transformers/all-MiniLM-L6-v2"
    ]


def test_main_exits_1_on_problems(tmp_path, monkeypatch, capsys):
    vectors = unit(FakeEmbedder().vectors)
    vectors[1] = vectors[0]
    monkeypatch.setattr("travel_guide.embeddings.get_embedder", lambda: FakeEmbedder(vectors))
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(SNAPSHOT), encoding="utf-8")
    assert embedding_check.main([str(path)]) == 1
    assert "differs from the snapshot" in capsys.readouterr().err


def test_main_needs_one_argument(capsys):
    assert embedding_check.main([]) == 2
    assert "usage" in capsys.readouterr().err


def test_main_exits_0_when_it_matches(tmp_path, monkeypatch, capsys):
    # The image build relies on this exit code.
    monkeypatch.setattr(
        "travel_guide.embeddings.get_embedder", lambda: FakeEmbedder(unit(FakeEmbedder().vectors))
    )
    path = tmp_path / "snapshot.json"
    path.write_text(json.dumps(SNAPSHOT), encoding="utf-8")
    assert embedding_check.main([str(path)]) == 0
    assert "matches the snapshot" in capsys.readouterr().out


@pytest.mark.parametrize("bad", [2.0, np.nan])
def test_vectors_that_are_not_unit_length_are_reported(bad):
    # NaN slips past the cosine test (nan < x is False): the length check catches it.
    vectors = unit(FakeEmbedder().vectors)
    vectors[0] = vectors[0] * bad
    found = problems(FakeEmbedder(vectors), SNAPSHOT)
    assert any("unit length" in problem for problem in found)


def test_image_gets_every_source_file():
    # backend/.dockerignore lets only the src/ file types it names into the image: a new kind of
    # file under src/ would be left out silently.
    lines = (BACKEND / ".dockerignore").read_text(encoding="utf-8").splitlines()
    allowed = {line.removeprefix("!src/**/*") for line in lines if line.startswith("!src/**/*.")}
    assert allowed  # the rule's shape changed: update this test with it
    others = [
        path.relative_to(BACKEND).as_posix()
        for path in (BACKEND / "src").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix not in allowed
    ]
    assert others == []
