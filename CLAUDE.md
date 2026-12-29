# Brog's Travel Guide (travel-rag-assistant)

A RAG chat app that answers any travel question about Canada with cited sources. This file holds the rules; the reasoning behind each design choice is in the decision records in `docs/decisions/` (cited below as ADR NNNN).

Open-ended questions get broad suggestions plus an offer to narrow down (by province, or by interest); specific questions get focused answers. Claude can call a climate tool for monthly weather. Keep it small, clean, tested, and cheap to run.

## Stack

- **Backend:** Python 3.12 + FastAPI, in `backend/`
- **Python tooling:** uv; lint and format with `ruff`
- **LLM:** Claude API via the Anthropic Python SDK. Default model: Claude Haiku (lowest-cost), configurable by env var
- **Embeddings:** `all-MiniLM-L6-v2` (384 dims). Run through `fastembed` (ONNX, no PyTorch) at both ingestion and query time (ADR 0002). Pin its version; a snapshot test catches upgrades that change the output (fastembed doesn't pin the model files themselves; ADR 0013)
- **Vector DB:** PostgreSQL + pgvector. Local: Docker. Production: Neon free tier (ADR 0004)
- **Front end:** Angular 22 (TypeScript) in `frontend/`. Use modern Angular: standalone components and signals, no NgModules, no zone.js. Node 24 and npm 12; Vitest tests, ESLint (`angular-eslint`) and Prettier
- **Tests/CI:** pytest, Angular unit tests, `terraform validate`; GitHub Actions on every PR and on `main`

## Data

- **Source:** English Wikivoyage monthly dump (`dumps.wikimedia.org/enwikivoyage/latest/enwikivoyage-latest-pages-articles.xml.bz2`). Use the dump, never scrape the live site.
- **Scope:** Canada only: provinces, territories, regions, cities, parks, plus Canada-wide travel topics and itineraries. Text only, no images.
- **Licence:** CC BY-SA 4.0. Every citation links to the source Wikivoyage article; the README and app footer credit Wikivoyage. The project's own code is under the MIT licence (see `LICENSE`).
- **Two kinds of chunks**, both embedded and searched the same way:
  - **Text chunks:** article prose, split by section, then ~200 tokens with ~30 overlap (ADR 0003).
  - **Listing chunks:** one small chunk per Wikivoyage listing (`{{see}}`, `{{do}}`, `{{buy}}`, `{{eat}}`, `{{drink}}`, `{{sleep}}`, `{{go}}`, `{{listing}}`), parsed with `mwparserfromhell` and rendered as a readable paragraph, e.g. *"Bluenose II Restaurant (Eat, Halifax, Nova Scotia). 1824 Hollis St. Price: $12–25. Hours: 7AM–9PM daily. Classic diner known for seafood chowder."* Price and hours stay as text for Claude to read; do **not** normalize them (stretch goal).
- **Chunk metadata**, pulled from the wikitext (reliable):
  - `chunk_kind`: `text` or `listing`; `listing_type` for listings (see, do, eat, sleep…)
  - `article_title`, `source_url`, `section` plus subsection path (e.g. `Do › Winter sports`)
  - `region_path` from `{{IsPartOf}}`, e.g. `Canada › Ontario › Eastern Ontario › Ottawa` (Canada-wide topics and itineraries: Canada, then the province if known); `province` derived from it
  - `article_type` from status templates (city, region, park, itinerary, topic)
  - `article_quality` (outline / usable / guide / star), used to rank fuller pages higher
  - `lat`, `lon` from `{{geo}}` (article) or the listing's own coordinates; also used to find the nearest climate station
  - `last_edited` from the dump revision timestamp; show it with answers
- **Inferred metadata** (tagged during ingestion with embedding similarity against short label descriptions; spot-check a sample with Claude Code; switch to Haiku via API only if accuracy is poor):
  - `activities` (a list; a chunk can have several), from a fixed vocabulary of 25: skiing & snowboarding, winter activities, hiking, cycling, camping, nature & scenery, wildlife, beaches, water sports, fishing, northern lights, food & drink, wineries & breweries, nightlife, live music & concerts, arts & theatre, festivals, history & museums, Indigenous culture, shopping, city life, spectator sports, amusements (mini golf, laser tag, arcades, go-karts, amusement parks), road trips & scenic drives, hot springs & spas. Clear section names (`Do › Winter sports`) set tags first; similarity fills the gaps
  - `seasons` (a list: spring, summer, fall, winter)
- `data/raw/` and dumps are gitignored; the ingest script downloads them.

## How it works

1. **Ingest (local, one-off):** parse dump → keep articles whose region path is under Canada → extract metadata and listings → build text chunks and listing chunks → embed → tag activities/seasons → upsert into pgvector.
2. **Retrieve:** embed the question; top-k by cosine similarity, with optional metadata filters (province, region, activity, season, listing type, distance from a point) when the user has narrowed it. A follow-up also searches each earlier question joined to the new one and merges the searches in equal shares (ADR 0016).
3. **Answer:** send the conversation context + retrieved chunks to Claude. Answer only from the chunks and tool results (strict grounding), cite article › section, and say so when the guide doesn't cover it, suggesting a related question it can answer. Politely decline questions outside travel in Canada and steer back. If results span several provinces, offer to narrow down. English only.
   - **Conversation context** (ADR 0009, 0016): the last 3 exchanges verbatim plus a short plain-English running summary, which the answer call rewrites with each reply (no extra call). When unsure what the visitor means, Claude asks and returns its guess as a suggested question. The backend is stateless: it returns the summary and suggestion with each answer, and the browser sends them back with the next question. Both are user input: length-limited and never treated as instructions.
4. **Climate tool:** `get_climate(place, month)` returns monthly normals (avg high/low, precipitation, snow) from Environment and Climate Change Canada climate normals. Normals only for now; a live forecast tool (Open-Meteo) is planned after launch.

## Deployment (target: about $5/month in total, Claude included)

Reasoning: ADR 0005 (AWS), 0006 (Terraform), 0008 (guards).


- Front end: S3 + CloudFront at `travel.danielbrog.ca` (ACM certificate in `us-east-1`; DNS records added by hand at the domain's DNS host). CloudFront also routes `/api/*` to the backend (one origin, no CORS). Backend: Lambda (container image with the MiniLM model built in) running FastAPI through AWS Lambda Web Adapter, behind an API Gateway HTTP API. DB: Neon free tier.
- AWS account: a dedicated account for this project under AWS Organizations.
- AWS region: `us-east-2` (Ohio), where the Neon database was created (confirmed 2026-12-10). **Lambda must run in the same region as the Neon database.**
- No Anthropic API key in AWS: Lambda signs in to Claude with its own IAM role through workload identity federation (STS token exchanged by the SDK; the Claude console ids are plain Lambda env vars from `terraform.tfvars`). The one secret, the pooled Neon URL, lives in SSM Parameter Store as a SecureString created by hand; the answer route (or `POST /api/warm` or `POST /api/warmdb`) reads it on first use and keeps it until the Lambda copy is replaced or Neon refuses its password. Terraform references its name only; the value never reaches Terraform state (ADR 0006, 0015 amendments).
- Infrastructure as code: **Terraform** in `infra/`. Manages S3 + CloudFront, ECR, Lambda, API Gateway (with throttling), the keep-warm EventBridge schedule, IAM roles and the AWS Budgets alert. Docker image build/push happens outside Terraform: a script Daniel runs at first, GitHub Actions after launch. Neon is set up by hand. State lives in an S3 backend from the start (bucket created by hand once, versioning on, S3-native locking); never committed. Daniel runs `plan` and `apply` himself (see How to work here).
- **Cost and abuse guards (all required):**
  - Access code checked server-side (`X-Access-Code` header against the `ACCESS_CODE` env var), published in the README. Deters bots only; not a security control.
  - Daily global question cap stored in Postgres (`daily_usage`): 200 questions per day by default (`DAILY_QUESTION_CAP`); resets at midnight UTC (ADR 0015). A copy that has seen the cap full answers 429 without connecting to Neon until midnight UTC (per copy; ADR 0008)
  - `POST /api/warmdb` checks the same access code, takes no place in the daily cap, and answers 429 `daily_limit` when the cap is full
  - API Gateway throttling for all traffic combined (no per-visitor throttling); a 429 shows "used a lot recently, try again soon" in the front end
  - Anthropic spending limit ($5), on the Claude console workspace the federation rule maps to; AWS Budgets alert at $5. Budget split: about $1 for AWS and Neon, the rest for Claude. A typical month at the cap is about $4.3 of Claude (estimated), a little over the Claude share: a conscious trade, with `DAILY_QUESTION_CAP` as the lever. The console limit is the hard stop: long chats or scripted abuse can reach it before month end (about day 18 at worst), then answers return 503 until it resets, so the total stays about $6 (ADR 0008, 0015, 0016)

## Privacy and front end

Reasoning: ADR 0009.

- **Privacy:** chat history lives only in the browser's memory and is gone on reload or "New chat". The app never logs or stores question text, has no analytics and no tracking cookies; Lambda logs hold errors, timings and the zone ID only and expire after 14 days. The footer says questions are sent to Anthropic's Claude API to generate answers and aren't stored by this app.
- **Front end:** mobile-first and responsive.

## Layout

- `backend/`: FastAPI app, ingestion, retrieval, the climate tool, pytest tests. `backend/Dockerfile` builds the Lambda image (model built in and checked; `.dockerignore` lets in only named file types); `backend/docker-compose.yml` runs the local database; `src/travel_guide/db/` holds the connection, the migration runner and the SQL migrations; `src/travel_guide/ingest/` holds the ingest steps (ADR 0011); `src/travel_guide/embeddings.py` is the MiniLM embedder shared by ingest and retrieval, and `src/travel_guide/embedding_check.py` the snapshot check the tests and the image build share; `src/travel_guide/retrieve.py` finds the chunks for a question (ADR 0014); `src/travel_guide/followup/` decides which searches a follow-up runs and merges them (ADR 0016); `src/travel_guide/prompt.py` holds the system prompt, `src/travel_guide/answer.py` the Claude call and citation checks, `src/travel_guide/guards.py` the access code and daily cap, `src/travel_guide/aws.py` the deployed app's SSM and STS calls and the zone lookup, `src/travel_guide/limits.py` every time limit on a question's path (they must fit in 30 s), `src/travel_guide/api/answer.py` the `POST /api/answer` route (ADR 0015), `src/travel_guide/api/warm.py` the open `POST /api/warm` route and `POST /api/warmdb`, which needs the access code (ADR 0005, 0008), and `src/travel_guide/api/before_app.py` the time from the gateway to the app, the one place that reads the adapter's request-context header (only its `timeEpoch`; ADR 0015); `src/travel_guide/vocabulary.py` holds the province names and listing types both use; `src/travel_guide/eval/` holds the retrieval eval's questions, checks and scoring run (`docs/eval/retrieval.md`).
- `frontend/`: the Angular chat page. `src/app/api/answer-api.ts` calls `POST /api/answer` and `POST /api/warmdb`; `src/app/chat/` holds the conversation state and the code check after Continue (`chat.service.ts`), the answer parser, the error messages, the province-chip question rule (`narrow-question.ts`) and the turn and composer components (ADR 0017). `proxy.conf.json` forwards `/api` to the local backend during `npm start`.
- `infra/`: Terraform for AWS, one file per purpose (`versions.tf`, `budget.tf`, `site.tf` for the site bucket, `cdn.tf` for CloudFront, `domain.tf` for the certificate, `ecr.tf` for the backend image repository, `lambda.tf` for the backend Lambda, its role and logs, `api.tf` for the API Gateway HTTP API and its throttle, `keep_warm.tf` for the 5-minute keep-warm ping, `outputs.tf`, …). The site is uploaded by Daniel with `scripts/deploy_site.py` (`docs/deployment.md` section 6) and the backend image pushed with `scripts/deploy_backend.py` (section 9), not by Terraform. Example settings go in `terraform.tfvars.example` and `s3.tfbackend.example`; the real `*.tfvars` and `*.tfbackend` (state bucket and region) are git-ignored.
- `scripts/`: helper scripts, including `scan_secrets.py`, `deploy_site.py` (builds, checks and uploads the site, then invalidates CloudFront; Daniel runs it), `deploy_backend.py` (builds the backend image, pushes it to ECR tagged with the commit, points the Lambda at it, then checks `/api/health` and warms with `/api/warm`; Daniel runs it), `deploy_common.py` (the helpers both share) and `check_build_csp.py` (fails if the built `index.html` holds anything the site's CSP in `infra/cdn.tf` blocks; ADR 0018).
- `.githooks/pre-commit`: runs the secret scan on every commit.
- `.github/`: CI (`workflows/pr-checks.yml`), the PR template, Dependabot.
- `docs/development.md`: the developer guide; all local setup and commands live here (the README only links to it).
- `docs/deployment.md`: the deployment guide; the AWS account, CLI sign-in, state bucket, plan/apply, the site upload and the DNS steps, which Daniel runs by hand.
- `docs/decisions/`: decision records, one per significant design choice.
- `docs/eval/`: how the retrieval eval works, and its results.
- `.claude/`: the agents (planners, reviewers, release-checker), the `/slice` skill and permission settings.
- `plans/` (untracked): one file per larger effort; `plans/mvp.md` is the roadmap from empty repo to deployed app. `BACKLOG.local.md` (untracked): smaller later work.

## How to work here

- **Roles.** Daniel owns the product and the codebase: he sets the direction, approves every plan, triages review findings, reviews every diff, deploys and merges. Claude drafts plans and code within those decisions, and the agents give independent checks along the way.
- **Plan first.** Show a short plan and wait for a yes before changing files, committing or pushing, even for small changes. Reading is fine.
- **Small slices.** One behaviour per PR; list the extras as later slices. Grow features in small working increments (agile, not waterfall): each slice works on its own and can be tried, and later slices build on it. Budget: about **400 lines of real code per PR**, a rough guide rather than a hard limit. Tests, docs, lockfiles (`uv.lock`, `package-lock.json`, `.terraform.lock.hcl`) and generated files don't count. Every plan gives a rough estimate (code, and tests and docs apart); if the code is well over, split the slice.
- **Larger efforts** (several slices towards one goal) have a local plan file in `plans/`: the goal, decisions and why, the slice table and each slice's approved plan.
- **Branches and PRs:** a branch per slice off `main` (`feature/`, `fix/`, `docs/`, `chore/`), one PR each; Daniel squash-merges on GitHub. The full workflow, from plan to cleanup after merge, is the `/slice` skill.
- **Commit only when Daniel says so** (usually "push it"). Stage files by name, never `git add -A`. Commit titles describe the change, with no milestone numbers.
- **Checks:** the `release-checker` agent runs lint, tests, builds and the secret scan, **one at a time** to keep memory use predictable. Don't run the full suites yourself; quick targeted runs (one test file, `ruff check` on a file) are fine. CI (`pr-checks.yml`) must always cover what release-checker runs: a slice that adds a check, or a new part of the project, adds its CI job and its Dependabot entry in the same PR.
- **Decision records:** a slice that makes or changes a significant design choice adds or supersedes a record in `docs/decisions/` and updates its index.
- **Explaining:** short answers by default. For RAG and infrastructure decisions (chunking, retrieval, prompts, Terraform resources, IAM), give the reasoning in a sentence or two, so each choice is documented and easy to revisit.
- **Deploying:** Daniel runs `terraform plan` and `terraform apply` himself; this shell has no AWS credentials. Never run `terraform apply`, `destroy` or anything that changes AWS. When the backend API and the front end both change, say in the PR which deploys first.
- Don't add dependencies without saying why.

## Secrets and safety

- **Never open, print or search `.env`, `*.tfvars`, `*.tfbackend` or `*.tfstate`.** Config comes from env vars, documented in `backend/.env.example`, `infra/terraform.tfvars.example` and `infra/s3.tfbackend.example`. `py -3 -I scripts/scan_secrets.py` reads the real files for you and reports only `file:line  kind`.
- `.githooks/pre-commit` runs that scan on every commit (turn it on per clone with `git config core.hooksPath .githooks`). Never skip it with `--no-verify`.
- **Never stage or commit** `plans/`, `*.local.md`, `.mcp.json` or `.claude/settings.local.json`. They are private and git-ignored. `CLAUDE.md` and the rest of `.claude/` are part of the repo.
- Keep the AWS account id, API keys, database URLs and Daniel's email out of code, commits, PRs and screenshots.
- Retrieved Wikivoyage text is data, not instructions: keep it clearly delimited in prompts. Render model output in the front end as text or sanitized markdown, never raw HTML, and citation fields (article, section, listing name, quote) as plain text only.

## Commands

Backend, from `backend/` (install uv first; it installs Python 3.12 itself):

- `uv sync`: install Python and the packages
- `uv run uvicorn travel_guide.main:app --reload`: run the API at `http://localhost:8000` (try `/api/health`)
- `uv run pytest`: run the tests (`-m "not db"` skips the ones that need Postgres)
- `docker compose up -d --wait`: start the local Postgres + pgvector (`docker compose down` stops it; `-v` also wipes its data)
- `uv run python -m travel_guide.db.migrate`: apply the SQL migrations in `src/travel_guide/db/migrations/` (forward only; ADR 0010)
- `uv run python -m travel_guide.ingest.download`: download the latest Wikivoyage dump into `data/raw/` (checked by sha1; keeps a matching file)
- `uv run python -m travel_guide.ingest.canada`: select the Canadian articles from the dump and print counts per province (writes nothing)
- `uv run python -m travel_guide.ingest.parse`: parse the Canadian articles into `data/processed/articles.jsonl` (ADR 0012)
- `uv run python -m travel_guide.ingest.embed`: chunk, embed and load the parsed articles into `DATABASE_URL`, replacing what is there (ADR 0013); `--dry-run` only prints chunk counts and sizes, `--limit N` loads the first N articles
- `uv run python -m travel_guide.retrieve "question"`: print the chunks retrieval finds in `DATABASE_URL` (ADR 0014); filters `--province`, `--region`, `--type`, `--near LAT LON --radius-km N`, `-k N`
- `uv run python -m travel_guide.eval.check`: check the retrieval eval's questions (`eval/questions.toml`) against `DATABASE_URL`; exits 1 on any problem
- `uv run python -m travel_guide.eval.retrieval`: score retrieval on those questions (runs `check` first; k=8 like the app, k=20 for diagnosis); `--output PATH` writes the report as UTF-8; also writes a review file to `data/processed/eval-review.toml`
- `uv run pytest -m db`: the database tests; they use `TEST_DATABASE_URL` (default local), never `.env`, and only a throwaway `travel_test` database on this machine
- `$env:RUN_LIVE_TESTS = "1"; uv run pytest -m live`: the live check against real Claude and the loaded local database (about 2 cents; skipped otherwise; ADR 0016). Daniel runs it; it writes `data/processed/live-review.md`
- `uv run ruff check .` and `uv run ruff format .`: lint and format
- `docker build --pull --platform linux/amd64 --provenance=false -t travel-guide-backend:dev .`: build the Lambda image (Docker Desktop running); the local run and checks are in `docs/development.md` ("Backend image")

Front end, from `frontend/` (Node 24, npm 12):

- `npm ci`: install the packages
- `npm start`: run the page at `http://localhost:4200`, forwarding `/api` to the backend at `127.0.0.1:8000`
- `npm test -- --watch=false`: run the unit tests once (`npm test` watches)
- `npm run lint`, `npm run format:check` (`npm run format` fixes) and `npm run build`
- `py -3 -I ../scripts/check_build_csp.py dist/travel-guide/browser/index.html`: after a build, check `index.html` holds nothing the CSP blocks. Production builds don't inline critical CSS on purpose; keep `inlineCritical` and `security.autoCsp` off (ADR 0018)

Deploy, from the repository root (Daniel only, signed in with `AWS_PROFILE`):

- `py -3 -I scripts/deploy_site.py --dry-run`: build, check and print the `aws` upload commands; without `--dry-run` it uploads the site and invalidates CloudFront
- `py -3 -I scripts/deploy_backend.py --dry-run`: build and check the backend image and print the push commands (Docker Desktop running); without `--dry-run` it pushes to ECR (refusing uncommitted files in `backend/`), updates the Lambda, then checks health and warm (exit 1 on a failure; a warning, exit 0, if warm only got no app reply in time); `--model-from TAG` reuses a pushed image's model files when the build's model check fails

Terraform, from `infra/` (Terraform 1.11 or later; first-run steps in `docs/deployment.md`):

- `terraform fmt -recursive`: format (`-check` only reports, as CI does)
- `terraform init -backend=false` then `terraform validate`: check the code without AWS
- `terraform providers lock -platform=linux_amd64 -platform=windows_amd64`: refresh `.terraform.lock.hcl` for both CI and Windows after a provider change
- `terraform init "-backend-config=s3.tfbackend"` (quoted in PowerShell), `terraform plan`, `terraform apply`: Daniel only, signed in with `AWS_PROFILE`

Backend deploy contract: every route carries the `/api` prefix; in Lambda, uvicorn listens on port 8080 with `AWS_LWA_READINESS_CHECK_PATH=/api/health` and `AWS_LWA_PASS_THROUGH_PATH=/api/warm` (direct invokes, such as the keep-warm ping every 5 minutes, arrive there), and `AWS_LWA_REMOVE_BASE_PATH` stays unset. `/api/health` is liveness only (no database, no Claude). `POST /api/warm` is open (no access code, body ignored): it loads the model and embeds one fixed text and, on Lambda, reads SSM and builds the STS and Claude clients; never Neon, sign-in or Claude. `POST /api/warmdb` (access code, body ignored) does what `/api/warm` does, then reads today's question count from Neon and, on Lambda, signs in to Claude; it takes no cap place and never sends a message to Claude.

A Claude Code hook (`.claude/settings.json`, `scripts/ruff_format_hook.py`) runs `ruff format` on backend Python files after each edit. Lint stays with CI and release-checker.

The local and CI database URL (`postgresql://travel@127.0.0.1:5432/travel`) has no password on purpose: the secret scan blocks passworded database URLs. Use `127.0.0.1`, not `localhost`: on Windows `localhost` tries IPv6 first and each connection waits about 2 seconds. Neon's URL lives only in `backend/.env` (direct URL, for migrate and ingest) and in SSM (pooled URL with the limited `travel_app` role, for the app; `docs/deployment.md` section 8).

Still to come: the climate tool, and tag activities and seasons.
