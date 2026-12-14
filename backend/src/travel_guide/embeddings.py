"""Sentence embeddings with all-MiniLM-L6-v2 through fastembed (ONNX, no PyTorch); ADR 0002.

The same Embedder serves ingest (chunks) and, from slice 6, questions, so both sides always use
the same model. fastembed downloads the model on first use into FASTEMBED_CACHE_PATH (about
90 MB). It fetches the latest files of the Hugging Face repo, not a pinned revision; the
snapshot test (tests/test_embeddings.py) catches a change (ADR 0013).
"""

from collections.abc import Sequence
from functools import lru_cache

import numpy as np
from fastembed import TextEmbedding
from tokenizers import Tokenizer

from travel_guide.config import get_settings

MODEL_NAME = "sentence-transformers/all-MiniLM-L6-v2"
DIMENSIONS = 384
# The model reads at most 256 word pieces, two of them [CLS] and [SEP]; the rest is cut off.
MAX_TOKENS = 254


class Embedder:
    def __init__(self) -> None:
        cache = get_settings().fastembed_cache_path
        self._model = TextEmbedding(MODEL_NAME, cache_dir=str(cache))
        # A copy of the model's own tokenizer that never truncates or pads, for counting tokens
        # while chunking. The model's tokenizer is left as it is: changing it changes vectors.
        # .model.tokenizer is not public API; the version pin and the snapshot test cover it.
        counter = Tokenizer.from_str(self._model.model.tokenizer.to_str())
        counter.no_truncation()
        counter.no_padding()
        self._counter = counter

    def embed(self, texts: Sequence[str], batch_size: int = 32) -> np.ndarray:
        """One L2-normalised float32 vector per text, shape (len(texts), 384).

        Small batches keep memory low: each batch is padded to its longest text, and attention
        memory grows with batch size times length squared (256 used over 4 GB).
        """
        if not texts:
            return np.empty((0, DIMENSIONS), dtype=np.float32)
        vectors = np.stack(list(self._model.embed(list(texts), batch_size=batch_size)))
        if vectors.shape[1] != DIMENSIONS:
            raise ValueError(f"expected {DIMENSIONS}-dim vectors, got {vectors.shape[1]}")
        return vectors

    def token_spans(self, text: str) -> list[tuple[int, int]]:
        """Character (start, end) of each word piece in text, without [CLS] and [SEP]."""
        return list(self._counter.encode(text, add_special_tokens=False).offsets)


@lru_cache
def get_embedder() -> Embedder:
    """The process-wide Embedder, built on first use: loading the model takes a few seconds."""
    return Embedder()


def vector_literal(vector: np.ndarray) -> str:
    """pgvector's text form, '[0.1,-0.2,...]', for a %s::vector parameter."""
    return "[" + ",".join(f"{x:.7g}" for x in vector) + "]"
