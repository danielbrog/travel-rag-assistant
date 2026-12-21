# Decision records

Short records of the significant design decisions in this project: the context, what was decided, the alternatives, and the consequences. A decision that changes later gets a new record that supersedes the old one, so the history stays readable.

| # | Decision | Status |
|---|---|---|
| [0001](0001-wikivoyage-as-data-source.md) | Wikivoyage as the data source | Accepted |
| [0002](0002-embeddings-minilm-and-fastembed.md) | MiniLM embeddings with fastembed for ingestion and queries | Accepted |
| [0003](0003-chunks-and-metadata.md) | Text and listing chunks with metadata filters | Accepted |
| [0004](0004-postgres-pgvector-on-neon.md) | PostgreSQL + pgvector, hosted on Neon | Accepted |
| [0005](0005-serverless-deployment.md) | Serverless deployment on AWS at travel.danielbrog.ca | Accepted |
| [0006](0006-terraform.md) | Terraform for infrastructure | Accepted |
| [0007](0007-angular-front-end.md) | Angular front end | Accepted |
| [0008](0008-cost-and-abuse-guards.md) | Access code, daily cap, throttling and budget | Accepted |
| [0009](0009-session-history-and-privacy.md) | Session-only chat history, no logging or analytics | Accepted |
| [0010](0010-database-schema-and-migrations.md) | Database schema, migrations and driver | Accepted |
| [0011](0011-ingest-dump-and-canada-selection.md) | Downloading the dump and selecting Canadian articles and topics | Accepted |
| [0012](0012-parse-articles-to-jsonl.md) | Parsing articles into a JSONL file | Accepted |
| [0013](0013-chunking-embedding-and-loading.md) | Chunking, embedding and loading into pgvector | Accepted |
| [0014](0014-retrieval-query-and-filters.md) | Retrieval query and filters | Accepted |
| [0015](0015-answer-endpoint.md) | Answer endpoint: prompt, citations and guards | Accepted |
| [0016](0016-follow-up-search-and-summary.md) | Follow-up search and a running summary, in one Claude call | Accepted |
| [0017](0017-chat-page-rendering-and-state.md) | Chat page: rendering answers, state and errors | Accepted |
| [0018](0018-static-site-hosting.md) | Static site hosting: S3, CloudFront and a strict CSP | Accepted |

## Template

```
# NNNN. Title

- Status: Proposed | Accepted | Superseded by NNNN
- Date: YYYY-MM-DD

## Context
## Decision
## Alternatives considered
## Consequences
```
