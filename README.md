# Brog's Travel Guide

Ask where to go in Canada: a travel assistant that recommends destinations and answers trip questions with cited sources, built with retrieval-augmented generation (RAG).

> Try it at [travel.danielbrog.ca](https://travel.danielbrog.ca) with the access code `poutine-and-beavertails`.

This is a demo that I created and has guards to keep it from becoming expensive. It has a 200 question daily limit among other limitations.

## Why I built this

I'm from Canada, and I think it's a beautiful country that everyone, not just Canadians, should get to see more of. But working out what you want to do and where to go can be daunting. There are so many good places, and finding the one that fits what you're after takes a lot of digging. LLMs are great for this kind of information gathering because they give you a rough idea of what's out there and then help you narrow it down. Brog's Travel Guide does that for Canada, with every answer grounded in a real travel guide and linked to its source.

I also built it to learn RAG end to end, from parsing raw data to serving answers, to get hands-on with code that talks to an LLM, and to learn Terraform, having already worked with the AWS CDK.

## What you can ask

- "I'm looking for the best time to visit Ottawa"
- "I'm visiting Vancouver soon, what is there to do?"
- "Are there any cheap food places around Downtown Hamilton that might be a hidden gem?"
- "Where do I go to see the Northern Lights? And what time of year is best?"

When asking questions, a broad question will get a few suggestions and an offer to narrow it down by province or interest, and a specific question will get a succinct answer. Every answer cites the Wikivoyage article it came from, and if the guide doesn't cover something, it says so.

After a first question a visitor can ask follow-ups. The page will send the last 3 exchanges as well as a summary.

## How it works

1. **Ingest:** the English Wikivoyage dump is filtered to Canadian articles and split into small chunks: article sections, plus one chunk per listing (a restaurant, a hike, a hotel). The dump was filtered into 1,263 Canadian articles and embedded into 42,387 chunks. Each chunk keeps metadata such as province and region.
2. **Search:** a question is turned into an embedding and matched against the chunks in PostgreSQL with pgvector, optionally filtered by province or region. A follow-up question searches earlier questions joined to the new one and merges the results in equal shares. e.g. "what to do in Ottawa?" "in winter?" will embed both "what to do in Ottawa? in winter?" and "in winter?" in order to get the context.
3. **Answer:** Claude writes the answer using only the retrieved chunks and cites them. Claude will also have access to at most the 3 previous questions and answers as well as a running summary. Claude creates and rewrites the running summary so that the conversation can have context without storing any state or database information.

## Architecture

In order for the user to access the site, it must go through CloudFront. CloudFront provides the site static files, as well as passes any /api/ calls to the API Gateway. From the API Gateway it communicates with a Lambda that runs a container image that holds both FastAPI as well as the MiniLM for embedding. After the question is embedded it will get sent to Neon, a Postgres server to find aligned chunks for the articles and send the information to Claude for answering the questions.

```mermaid
flowchart LR
  B[Browser] --> CF[CloudFront<br/>travel.danielbrog.ca]
  CF -->|site files| S3[(S3)]
  CF -->|/api/*| GW[API Gateway<br/>throttled]
  GW --> L[Lambda<br/>FastAPI + MiniLM in the image]
  L --> N[(Neon Postgres<br/>pgvector)]
  L -->|signs in with its AWS role| C[Claude API]
  EB[EventBridge<br/>every 5 min] -.keep-warm ping.-> L
```

- There is only one address for the page, everything is accessed from CloudFront so there needs no CORS.
- To make sure that we do not download the embedding model on every cold start, the Lambda is a container image that already carries it.
- The Lambda signs into Claude with its AWS role, through workload identity federation. There are no Anthropic API keys stored.
- The only secret kept is the Neon database URL which lives in SSM Parameter Store.
- A first question, if everything is cold, can take over 10 seconds. To get around this there is a scheduled ping every 5 minutes to keep the Lambda warm. Also, once a successful code is entered into the front end, the backend will wake the database and sign in to Claude to get ready for the first question.
- The entire AWS infrastructure is set using Terraform.
- The database is set in Postgres with pgvector, an extension for Postgres that allows quick cosine distance searching and utilizing HNSW (Hierarchical Navigable Small World) for fast searches for chunks.
- We utilize Neon's free tier to keep costs low.

## Stack

- **Backend:** Python 3.12, FastAPI, uv, ruff, pytest
- **AI:** Claude API (Haiku by default); FastEmbed (ONNX), `all-MiniLM-L6-v2`
- **Database:** PostgreSQL + pgvector (Docker locally, Neon in production)
- **Front end:** Angular with standalone components and signals
- **Infrastructure:** AWS (Lambda, API Gateway, S3, CloudFront, EventBridge) managed with Terraform
- **CI:** GitHub Actions, Dependabot, and a secret scan on every commit and pull request

## Results

To get a proper evaluation of the results of the retrieval I created a set of 31 questions plus 4 regression questions and 3 out-of-scope questions that don't get scored. I ran the questions through FastEmbed and sent them through pgvector to get a set of chunks. I set an arbitrary goal of 80% of questions retrieving at least one chunk from an expected article in 8 retrieved chunks.

- Run 1, expectations as first written: 26 of 31 (84%); MRR@8 0.75.
- Run 2, after reviewing run 1: 27 of 31 (87%); MRR@8 0.80 (partly circular, I found the returned results were in fact better than what I had found by myself).

## Limitations

- The guide works only in English, and only for Canada
- The answers only pull information from Wikivoyage, if the pages for a specific Canadian place are thin, the answers will also be thin.
- The data is from a 2026-12-01 Wikivoyage dump and isn't refreshed, so it can be out of date.
- There is a limit of 200 daily questions across all visitors to guard against overuse.
- The first question after not being in use can take time to wake every part back up and connect, to keep costs to a minimum.

## Privacy

The chat only lives in the browser's memory and is reset on either a page reload or clicking the 'New Chat' button. The questions are processed and sent to Anthropic's Claude API but are not stored in this app or logged in any way. There are no tracking cookies and no user analytics.

## Running it locally

It runs on your own machine with uv, Docker and Node.js; the [developer guide](docs/development.md) has the setup and commands.

If you wish to deploy it yourself you are able to follow the [deployment guide](docs/deployment.md) for the list of instructions in order to get it up and running. There are placeholders to adapt the deployment with your information.

## How it's built

I plan the larger picture and the architecture decisions myself, and build with Claude Code in small pull requests so I can scrutinize the code being built and make sure it's to the specifications I expect. Each design decision is written up in [`docs/decisions/`](docs/decisions/), and the planning and review agents are in [`.claude/`](.claude/).

Safety is built in from the first commit. CI runs on every pull request, a secret scan runs before every commit, and cost circuit breakers (a daily question limit, API throttling, a Claude spending limit and an AWS budget alert) stop a public demo from running up a bill. The target is about $5 a month in total, Claude included. The app also asks for an access code: **`poutine-and-beavertails`**. The code stops casual bots; it isn't meant as security.

## Data and licence

Travel content comes from [Wikivoyage](https://en.wikivoyage.org/) and is used under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Each answer links to the article it draws on.

The code in this repository is released under the [MIT licence](LICENSE).
