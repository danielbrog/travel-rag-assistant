"""Regenerate tests/fixtures/embedding_snapshot.json (run from backend/).

uv run python tests/make_embedding_snapshot.py

Only after deciding that a model change is wanted: a new snapshot means re-embedding every
chunk (ADR 0013). The texts are invented.
"""

import json
from pathlib import Path

from travel_guide.embeddings import MODEL_NAME, Embedder

TEXTS = [
    "Where can I see the northern lights in winter?",
    "Montréal's Old Port has cafés, cobbled streets and a summer fireworks festival.",
    "Chowder House (Eat, Marlowe Harbour, Nova Scotia). 12 Wharf Rd. Price: $12–25. "
    "Hours: 7AM–9PM daily. A diner known for seafood chowder.",
    # Over 256 word pieces, so the model cuts it off (see the truncation test).
    " ".join(
        f"Trail {n} climbs past a lake to a ridge with views of the valley." for n in range(30)
    ),
]

OUT = Path(__file__).parent / "fixtures" / "embedding_snapshot.json"


def main() -> None:
    embedder = Embedder()
    vectors = embedder.embed(TEXTS)
    data = {
        "model": MODEL_NAME,
        "texts": [
            {
                "text": text,
                "tokens": len(embedder.token_spans(text)),
                "vector": [round(float(x), 6) for x in vector],
            }
            for text, vector in zip(TEXTS, vectors, strict=True)
        ],
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
