# Brog's Travel Guide

Ask where to go in Canada: a travel assistant that recommends destinations and answers trip questions with cited sources, built with retrieval-augmented generation (RAG).

> Work in progress. The app isn't live yet; this repo is being built in small, reviewed pull requests.

## Why I built this

I'm from Canada, and I think it's a beautiful country that everyone, not just Canadians, should get to see more of. But working out what you want to do and where to go can be daunting. There are so many good places, and finding the one that fits what you're after takes a lot of digging. LLMs are great for this kind of information gathering because they give you a rough idea of what's out there and then help you narrow it down. Brog's Travel Guide does that for Canada, with every answer grounded in a real travel guide and linked to its source.

I also built it to learn RAG end to end, from parsing raw data to serving answers, to get hands-on with code that talks to an LLM, and to learn Terraform, having already worked with the AWS CDK.

## What you can ask

- "I'm looking for the best time to visit Ottawa"
- "I'm visiting Vancouver soon, what is there to do?"
- "Are there any cheap food places around Downtown Hamilton that might be a hidden gem?"
- "Where do I go to see the Northern Lights? And what time of year is best?"

When asking questions, a broad question will get a few suggestions and an offer to narrow it down by province or interest, and a specific question will get a succinct answer. Every answer cites the Wikivoyage article it came from, and if the guide doesn't cover something, it says so.

## How it works

1. **Ingest:** the English Wikivoyage dump is filtered to Canadian articles and split into small chunks: article sections, plus one chunk per listing (a restaurant, a hike, a hotel). Each chunk keeps metadata such as province, region, activity and season.
2. **Search:** a question is turned into an embedding and matched against the chunks in PostgreSQL with pgvector, optionally filtered by province, activity or season.
3. **Answer:** Claude writes the answer using only the retrieved chunks and cites them.
4. **Climate:** for weather questions, Claude can call a tool that looks up monthly climate normals from Environment and Climate Change Canada.

## Stack

- **Backend:** Python 3.12, FastAPI, uv, ruff, pytest
- **AI:** Claude API (Haiku by default); `all-MiniLM-L6-v2` embeddings
- **Database:** PostgreSQL + pgvector (Docker locally, Neon in production)
- **Front end:** Angular with standalone components and signals
- **Infrastructure:** AWS (Lambda, API Gateway, S3, CloudFront) managed with Terraform
- **CI:** GitHub Actions, Dependabot, and a secret scan on every commit and pull request

## Running it locally

The backend so far is a FastAPI app with a health check. You need [uv](https://docs.astral.sh/uv/getting-started/installation/); it installs Python 3.12 for you. From `backend/`:

```
uv sync                                         # install Python and the packages
uv run uvicorn travel_guide.main:app --reload   # run the API
```

Then open http://localhost:8000/api/health, which should show `{"status":"ok"}`, or http://localhost:8000/api/docs for the API docs.

```
uv run pytest           # tests
uv run ruff check .     # lint
uv run ruff format .    # format
```

No API keys are needed yet. Settings come from environment variables; `backend/.env.example` lists them, and you can copy it to `backend/.env` to change them.

### The database

The local database is PostgreSQL 18 with pgvector in Docker, the same versions as production on Neon. You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (on Windows, with the WSL 2 engine). From `backend/`:

```
docker compose up -d --wait                  # start Postgres + pgvector on 127.0.0.1:5432
uv run python -m travel_guide.db.migrate     # create or update the tables
uv run pytest -m db                          # database tests (plain `uv run pytest` runs them too)
docker compose down                          # stop it; add -v to also delete its data
```

The local database has no password and only listens on your own machine. The app uses it by default, so `.env` doesn't need `DATABASE_URL`. To run migrations (or later, ingest) against Neon, put Neon's direct connection URL in `backend/.env`.

The database tests never read `.env`. They use `TEST_DATABASE_URL` (default: the local Docker database), refuse any server but this machine, and work in a throwaway `travel_test` database that they create and drop. Without Docker running they're skipped, unless the `CI` environment variable is set (as GitHub Actions does), in which case they fail.

## How it's built

I plan the larger picture and the architecture decisions myself, and build with Claude Code in small pull requests so I can scrutinize the code being built and make sure it's to the specifications I expect. Each design decision is written up in [`docs/decisions/`](docs/decisions/), and the planning and review agents are in [`.claude/`](.claude/).

Safety is built in from the first commit. CI runs on every pull request, a secret scan runs before every commit, and cost circuit breakers (a daily question limit, API throttling, a Claude spending limit and an AWS budget alert) stop a public demo from running up a bill. The target is about $5 a month in total, Claude included. The app also asks for an access code, published here once it's live. The code stops casual bots; it isn't meant as security.

## Data and licence

Travel content comes from [Wikivoyage](https://en.wikivoyage.org/) and is used under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Each answer links to the article it draws on. Climate normals come from Environment and Climate Change Canada.

The code in this repository is released under the [MIT licence](LICENSE).
