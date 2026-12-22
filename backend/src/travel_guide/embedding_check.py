"""Check the embedding model against the saved snapshot (ADR 0013).

The one place that decides whether the model in use still gives the vectors the guide was
embedded with: tests/test_embeddings.py calls problems(), and the Docker build runs this module
on the model files baked into the image (backend/Dockerfile).

Run: python -m travel_guide.embedding_check SNAPSHOT_JSON   (exit 1 when anything differs)

A failure means fastembed or the model files changed the vectors: questions would no longer
match the stored chunks until everything is re-embedded (docs/development.md, Ingest).
"""

import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from travel_guide.embeddings import DIMENSIONS, MODEL_NAME

# Covers onnxruntime differences between Windows and Linux (about 1e-6).
MIN_COSINE = 0.9999


class SnapshotEmbedder(Protocol):
    def embed(self, texts: Sequence[str]) -> np.ndarray: ...
    def token_spans(self, text: str) -> list[tuple[int, int]]: ...


def problems(embedder: SnapshotEmbedder, snapshot: dict[str, Any]) -> list[str]:
    """Every way the embedder differs from the snapshot; empty when it matches."""
    if snapshot["model"] != MODEL_NAME:
        return [f"snapshot is for {snapshot['model']}, not {MODEL_NAME}"]
    saved = snapshot["texts"]
    vectors = embedder.embed([t["text"] for t in saved])
    if vectors.shape != (len(saved), DIMENSIONS):
        return [f"vectors have shape {vectors.shape}, expected {(len(saved), DIMENSIONS)}"]
    found = []
    norms = np.linalg.norm(vectors, axis=1)
    if not np.allclose(norms, 1.0, atol=1e-5):
        found.append(f"vectors are not unit length: {norms.round(6).tolist()}")
    for entry, vector in zip(saved, vectors, strict=True):
        label = entry["text"][:40]
        cosine = float(np.dot(vector, entry["vector"]))
        if cosine < MIN_COSINE:
            found.append(f"{label!r}: cosine {cosine:.6f} < {MIN_COSINE}")
        tokens = len(embedder.token_spans(entry["text"]))
        if tokens != entry["tokens"]:
            found.append(f"{label!r}: {tokens} tokens, snapshot has {entry['tokens']}")
    return found


def main(argv: Sequence[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) != 1:
        print("usage: python -m travel_guide.embedding_check SNAPSHOT_JSON", file=sys.stderr)
        return 2
    from travel_guide.embeddings import get_embedder  # loads the model: only when running

    snapshot = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    found = problems(get_embedder(), snapshot)
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        print("the embedding model differs from the snapshot (ADR 0013)", file=sys.stderr)
        return 1
    print(f"embedding model matches the snapshot ({len(snapshot['texts'])} texts)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
