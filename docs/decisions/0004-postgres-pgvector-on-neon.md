# 0004. PostgreSQL + pgvector, hosted on Neon

- Status: Accepted
- Date: 2026-12-10

## Context

Chunks, embeddings and metadata need a store that supports vector similarity search alongside ordinary SQL filters, and the hosted version must fit a total budget of about $5 a month, Claude included.

## Decision

- **PostgreSQL with the pgvector extension** for chunks, embeddings and metadata, plus the daily question counter.
- **Locally:** Postgres + pgvector in Docker.
- **In production:** Neon's free tier, which runs Postgres with pgvector and scales to zero when idle.
- The Lambda function runs in the same region as the Neon database to keep query latency low: `us-east-2` (Ohio). There is no Canadian Neon region; the data is public travel content, so hosting it in the US raises no residency concern.

## Alternatives considered

- **Amazon RDS:** the smallest instance alone costs more than the whole monthly budget.
- **A dedicated vector database** (hosted or self-run): another service to operate, and metadata filters and the question counter would still need a database.
- **In-memory search in Lambda:** workable at this size, but no shared state for the daily cap and no SQL filtering.

## Consequences

- One database covers vectors, metadata filters and counters, with plain SQL.
- After idle periods the first query waits a few seconds for the database to wake, which is acceptable for this app.
- The Neon project was created in AWS `us-east-2` (confirmed 2026-12-10); free-tier limits are checked again before launch.
- The database URL is stored in SSM Parameter Store, not in Terraform ([0006](0006-terraform.md)).
