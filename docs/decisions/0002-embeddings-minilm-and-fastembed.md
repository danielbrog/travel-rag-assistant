# 0002. MiniLM embeddings with fastembed for ingestion and queries

- Status: Accepted
- Date: 2026-12-10

## Context

Retrieval compares an embedding of the question with embeddings of every chunk, so both must come from the same model, computed the same way. Embedding the whole of Canada happens once, on a developer machine; embedding each question happens on every request, inside a Lambda function where package size and cold starts matter.

## Decision

Use `all-MiniLM-L6-v2` (384 dimensions) through `fastembed` everywhere: at ingestion on a developer machine and at query time in Lambda. fastembed runs the model through ONNX Runtime, without PyTorch.

- The fastembed version is pinned, and both ingestion and the Lambda image use it.
- A snapshot test embeds a few fixed sentences and compares them with saved vectors, so an upgrade that changes the output fails the test and signals a re-ingest.

## Alternatives considered

- **`sentence-transformers` at ingestion, fastembed at query time:** the original reference library for this model, but two libraries can drift apart (tokenization, pooling, normalization) and silently degrade retrieval; it needs a parity test and installs PyTorch on every development machine and in CI.
- **`sentence-transformers` everywhere:** pulls PyTorch into Lambda, making the image much larger and cold starts slower.
- **A hosted embedding API:** adds a second paid API and a network call per question.
- **A larger embedding model:** better quality at higher cost and latency; can be revisited with the evaluation set, from the models fastembed supports.

## Consequences

- One embedding library and no PyTorch anywhere; no per-question embedding cost.
- Model choice is limited to the models fastembed ships in ONNX form.
- Changing the model, its version, or the chunking means re-embedding everything (a re-ingest).
