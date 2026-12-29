# Developer guide

How to set up, run and test Brog's Travel Guide on your own machine. Deploying to AWS (the account, Terraform, the site) is in the [deployment guide](deployment.md).

## Quick start

With uv and Docker Desktop installed (see [What you need](#what-you-need)), from `backend/`:

```
uv sync                                         # install Python and the packages
docker compose up -d --wait                     # start the local database
uv run python -m travel_guide.db.migrate        # create the tables
uv run uvicorn travel_guide.main:app --reload   # run the API
```

Then open http://localhost:8000/api/health, which should show `{"status":"ok"}`. No API keys are needed yet.

## What you need

- **[uv](https://docs.astral.sh/uv/getting-started/installation/)**: runs the Python backend. It installs Python 3.12 itself.
- **[Node.js](https://nodejs.org/) 24 (24.15 or later) and npm 12**: build and run the Angular front end. On Windows: `winget install --id OpenJS.NodeJS.24`, then `npm install -g npm@12.2.3`. `frontend/.nvmrc` and `package.json` (`engines`, `packageManager`) say the same; CI installs the same npm, so the lockfile is always written and read by the same npm.
- **[Docker Desktop](https://www.docker.com/products/docker-desktop/)**: runs the local database. On Windows it uses WSL 2:
  1. Check that virtualization is on: `(Get-CimInstance Win32_ComputerSystem).HypervisorPresent` in PowerShell should print `True`. (`Win32_Processor`'s `VirtualizationFirmwareEnabled` reads `False` once Windows runs its own hypervisor, even though virtualization is on, so don't go by that one.) If it's off, turn on Intel VT-x or AMD SVM in the BIOS.
  2. `wsl --install` (as administrator), then restart, unless `wsl --status` already shows `Default Version: 2`.
  3. `winget install -e --id Docker.DockerDesktop`, start Docker Desktop and keep the WSL 2 engine.
  4. Check with `docker compose version`. Docker Desktop must be running for any `docker` command to work.

## One-time setup

From the repository root:

```
git config core.hooksPath .githooks   # turn on the pre-commit secret scan for this clone
```

From `backend/`:

```
uv sync                               # install Python 3.12 and the packages
```

From `frontend/`:

```
npm ci                                # install the front-end packages from package-lock.json
```

## Backend

From `backend/`:

```
uv run uvicorn travel_guide.main:app --reload   # the API at http://localhost:8000
uv run pytest                                   # all tests (database tests need the database)
uv run pytest -m "not db"                       # only the tests that need no database
uv run ruff check .                             # lint
uv run ruff format .                            # format
```

http://localhost:8000/api/health should show `{"status":"ok"}`, and http://localhost:8000/api/docs shows the API docs (local only: the deployed app serves no docs or schema). The health check never touches the database.

`curl.exe -X POST http://127.0.0.1:8000/api/warm` loads the embedding model and embeds one fixed text, as a deployed copy does before its first question (no access code, no database, no Claude; on Lambda it also reads the Neon URL from SSM and builds the Claude client). It answers `{"status":"ok"}`, or 503 `not_ready` with a `warm failed at <step>: <Class>` log line.

`POST /api/warmdb` with the `X-Access-Code` header does the same, then reads today's question count from the database (Postgres must be running) without counting anything; on Lambda it also signs in to Claude. Locally, with an API key, there is no sign-in step. It answers `{"status":"ok"}`, 401 `access_denied` for a wrong code, 429 `daily_limit` when the cap is full, 503 `database_unavailable` when Postgres is down, 503 `not_configured` without `ACCESS_CODE` or Claude settings, or 503 `not_ready` with a `warmdb failed at <step>: <Class>` log line; its log lines start with `warmdb:`.

### Backend image

The deployed backend is a container image (`backend/Dockerfile`, [ADR 0005](decisions/0005-serverless-deployment.md)): Python 3.12 slim, the locked packages, the embedding model built in, and AWS Lambda Web Adapter, which hands Lambda's requests to uvicorn on port 8080. Only the files `backend/.dockerignore` lets in reach it (source `.py`, `.sql` and `.toml`, the lockfile and the embedding snapshot), never `.env`. The build checks the built-in model against the embedding snapshot offline and fails if it differs. Docker Desktop must be running. From `backend/`:

```
docker build --pull --platform linux/amd64 --provenance=false -t travel-guide-backend:dev .
```

`--pull` fetches the latest patch of the Python base image each time (otherwise Docker may reuse an old local copy). The first build downloads the packages and the model (a few minutes); after a code change only the source layer is rebuilt. The image is about 800 MB unpacked, about 225 MB compressed. To try it the way Lambda runs it (read-only except `/tmp`, as an arbitrary user), in PowerShell. The first command keeps its window busy until Ctrl+C, so run the health check in a second window:

```
docker run --rm --read-only --tmpfs /tmp --user 12345:12345 -p 127.0.0.1:8080:8080 travel-guide-backend:dev
```

```
curl.exe http://127.0.0.1:8080/api/health
docker run --rm --network none --read-only --tmpfs /tmp --user 12345:12345 travel-guide-backend:dev python -c "from travel_guide.embeddings import get_embedder; print(get_embedder().embed(['ski hills']).shape)"
docker run --rm --read-only --tmpfs /tmp --user 12345:12345 --network travel-guide_default -e DATABASE_URL=postgresql://travel@travel-guide-db:5432/travel travel-guide-backend:dev python -m travel_guide.retrieve "ski hills near Banff"
```

- The health check answers `{"status":"ok"}` (outside Lambda the adapter stays idle and uvicorn answers directly; stop it with Ctrl+C). Questions answer 503 there: the image holds no settings.
- The embed prints `(1, 384)` with no network: the model is in the image.
- The last one searches the local database (start it and load it first) from inside the image, on the Docker network the database runs on.
- In Git Bash, set `MSYS_NO_PATHCONV=1` first, or `/tmp` becomes a Windows path.
- The image keeps ONNX Runtime's telemetry off (`ORT_DISABLE_TELEMETRY=1`) and uvicorn's access log off, so Lambda's logs hold errors, timings and the zone ID only. CI's "Backend image" job checks both, and runs the health check and the embed as above.

## Front end

The Angular chat page lives in `frontend/` (Angular 22: standalone components, signals, no zone.js; tests run on Vitest). From `frontend/`:

```
npm start                       # the page at http://localhost:4200, reloading on every save
npm test                        # unit tests, watching for changes (-- --watch=false runs once)
npm run lint                    # ESLint (angular-eslint, with the template accessibility rules)
npm run format                  # Prettier: format everything (format:check only checks)
npm run build                   # production build; the site is in frontend/dist/travel-guide/browser/
py -3 -I ../scripts/check_build_csp.py dist/travel-guide/browser/index.html   # after a build: nothing the CSP blocks
```

- **Content-Security-Policy:** the site allows scripts only from its own files ([ADR 0018](decisions/0018-static-site-hosting.md)), so the production build doesn't inline critical CSS (`inlineCritical: false` in `angular.json`): that inlining adds an inline script. Keep it, and `security.autoCsp`, off; CI runs the check above after every build.

- **Using the chat:** start the database and the API too (see [Answers](#answers)), then enter `ACCESS_CODE` from `backend/.env` in the code field. The code is kept in memory only, so a reload asks for it again. Continue sends it once to `POST /api/warmdb` ("Checking code…" under the box; a question sent meanwhile waits for it, at most 20 s), so a wrong code shows before the first question. A reply of "The guide isn't available right now" usually means the API answered 503 `not_configured`: `ACCESS_CODE` or `ANTHROPIC_API_KEY` is missing from `backend/.env`. How answers are shown and how errors map to messages: [ADR 0017](decisions/0017-chat-page-rendering-and-state.md).
- **Talking to the backend:** `npm start` forwards every `/api/...` request to the API at `http://127.0.0.1:8000` (`proxy.conf.json`), so run uvicorn alongside it. In production CloudFront does the same from one address, so the page never needs CORS. Asking questions needs what [Answers](#answers) needs: the loaded database, `ANTHROPIC_API_KEY` and `ACCESS_CODE`. Restart `npm start` after changing `proxy.conf.json`.
- **Install scripts:** npm 12 doesn't run packages' install scripts unless approved, so it skips those of `esbuild`, `lmdb`, `@parcel/watcher` and `msgpackr-extract`. Their prebuilt binaries come as separate optional packages, so the build works and nothing needs approving.
- **Updates:** Dependabot opens one grouped pull request a month. Angular majors and TypeScript minors are left out: move those with `npx ng update @angular/core @angular/cli angular-eslint`.

## Database

The local database is PostgreSQL 18 with pgvector 0.8.7 in Docker (`backend/docker-compose.yml`), the same versions as production on Neon. It has no password and only listens on your own machine (127.0.0.1); it holds public Wikivoyage text. From `backend/`:

```
docker compose up -d --wait                  # start it and wait until it's ready
uv run python -m travel_guide.db.migrate     # create or update the tables
docker compose down                          # stop it (the data is kept)
docker compose down -v                       # stop it and delete its data
```

`migrate` prints each file it applies, or `up to date`. Running it again is always safe.

### Database tests

`uv run pytest -m db` runs the tests that need Postgres. They:

- never read `.env` or `DATABASE_URL`. They use `TEST_DATABASE_URL`, which defaults to the local Docker database.
- refuse any server but this machine, so they can never reach Neon.
- create a throwaway `travel_test` database, migrate it, and drop it afterwards. Your own `travel` database is left alone.
- are skipped when the database isn't running, unless the `CI` environment variable is set (GitHub Actions sets it), in which case they fail.

### Adding a migration

Migrations are numbered SQL files in `backend/src/travel_guide/db/migrations/`, applied in order and recorded in the `schema_migrations` table ([ADR 0010](decisions/0010-database-schema-and-migrations.md)).

- Add a new file with the next number, such as `0002_add_something.sql` (four digits, then lowercase letters, digits and underscores).
- Never edit or delete a file that has been applied anywhere: Neon would keep the old version, and a fresh database would get the new one.
- Each file runs inside a transaction, so don't put `BEGIN`/`COMMIT` or `CREATE INDEX CONCURRENTLY` in it.
- A new table the deployed app reads or writes needs a `GRANT` to the `travel_app` role on Neon after it's applied there ([deployment guide](deployment.md#4-the-apps-role)).
- To start again from an empty local database: `docker compose down -v`, then `up` and `migrate`.

## Ingest

Ingest turns the Wikivoyage dump into rows in the database. It runs on your machine, never in AWS. It's being built in steps: so far it downloads the dump, selects the Canadian articles ([ADR 0011](decisions/0011-ingest-dump-and-canada-selection.md)), parses them into a file ([ADR 0012](decisions/0012-parse-articles-to-jsonl.md)), and chunks, embeds and loads them into the database ([ADR 0013](decisions/0013-chunking-embedding-and-loading.md)). From `backend/`:

```
uv run python -m travel_guide.ingest.download    # fetch the latest dump into data/raw/
uv run python -m travel_guide.ingest.canada      # select the Canadian articles, print a summary
uv run python -m travel_guide.ingest.parse       # parse them into data/processed/articles.jsonl
uv run python -m travel_guide.ingest.embed       # chunk, embed and load them into the database
```

- **Download:** about 130 MB from dumps.wikimedia.org, saved as `data/raw/enwikivoyage-<date>-pages-articles.xml.bz2` and checked against the published sha1. If a file with the right sha1 is already there (including one saved under the old `latest` name), nothing is downloaded. `--date YYYYMMDD` picks an older dump; `--force` downloads again.
- **Select:** reads the newest dated dump in `data/raw/` (or `--dump PATH`) in about half a minute and writes nothing. Check the summary:
  - the Canadian article count is printed next to the count from the 2026-12-01 dump (1,263). A small change is normal as Wikivoyage is edited; a large one needs a look. After checking a new dump with `parse` too, update all three `REFERENCE_*` constants in `canada.py` (dump date, articles, listings).
  - every province and territory should have articles; a warning names any that has none. Only `Canada`, the super-regions (Atlantic Canada, Prairies, Northern Canada), national pages and a few places spanning two provinces (Lloydminster, Cypress Hills…) should have no province ([ADR 0014](decisions/0014-retrieval-query-and-filters.md) lists them).
  - "Canada-wide pages" lists the topics and hand-listed pages selected without an `{{IsPartOf}}` chain, with their paths (18 on the 2026-12-01 dump). A warning names any title in `LISTED_PAGES` that's gone from the dump, usually a renamed page; only this summary shows it, not `parse`'s. To include another page, add it to `LISTED_PAGES` with its province.
  - "dropped Canadian-looking pages" lists pages that mention Canada or a province but aren't selected, with their `{{IsPartOf}}` or `{{PartOfTopic}}` place. Places outside Canada with Canadian names and pages covering the US and Canada together are expected there.
- **Parse:** selects the Canadian articles again, then parses them into `data/processed/articles.jsonl` (one article per line, about 20 MB) in a little over a minute. `--dump PATH` and `--out PATH` override the defaults. Any error stops the run and names the article: fix the parser rather than skipping it. Check the summary:
  - articles and listings are printed next to the 2026-12-01 counts (1,263 and 26,164). These are the same `REFERENCE_*` constants as above.
  - every listing type should have entries; a warning names any that has none.
  - "article types" and "article quality" should only show Wikivoyage's usual values (city, region, park…; outline, usable, guide, star), plus a few articles with no status template.
- **Embed:** chunks every article, embeds the chunks with all-MiniLM-L6-v2, then replaces everything in `DATABASE_URL` in one transaction and rebuilds the vector index. Run it against the local database first (start it and run `migrate`). If `backend/.env` holds Neon's URL, the command loads Neon: it prints `database: local` or `database: remote` before it writes, and you can make sure with `$env:DATABASE_URL = "postgresql://travel@127.0.0.1:5432/travel"` for that shell. A failed run leaves the old data in place; run it again.
  - The first run downloads the model (about 90 MB) into `data/models/` (`FASTEMBED_CACHE_PATH` to change).
  - A full load takes about 15 minutes on a laptop, mostly embedding, and under 1 GB of memory; the summary prints the chunk counts and the table and index sizes.
  - `--dry-run` only chunks and prints counts, short-chunk numbers and token sizes (about half a minute, no database). Use it when changing chunking rules.
  - `--limit N` loads only the first N articles for a quick try; it still replaces everything in the database.
  - Every load empties the activity and season tags; re-run tagging after it (slice 5).
  - Change any chunking or parsing rule → bump `CHUNKER_VERSION` in `ingest/chunk.py` and reload.
- **The embedding snapshot:** `tests/test_embeddings.py` checks the model still gives the vectors saved in `tests/fixtures/embedding_snapshot.json`. If it fails after a fastembed upgrade or a change in the model files on Hugging Face, the stored chunks no longer match new questions. Regenerate it only once you've decided to keep the change. The same check runs in the image build (`travel_guide/embedding_check.py`), so nothing ships with a model that doesn't match the stored chunks. To keep new model files, in this order:
  1. Rename `data/models` to `data/models-old` (a backup; otherwise your old copy of the model is reused and nothing seems to change), then run `uv run python tests/make_embedding_snapshot.py`. It downloads the new files into `data/models`, where every later command finds them.
  2. Build the image (above, or `py -3 -I scripts/deploy_backend.py --dry-run`, which needs the AWS sign-in). Its check must pass against the new snapshot; if it doesn't, stop: nothing has been reloaded yet.
  3. Commit the snapshot and merge it (CI downloads the model afresh and checks it too).
  4. Reload the local database, then Neon.
  5. Deploy the backend right away ([deployment guide section 9](deployment.md#9-the-backend-image-ecr)): until then the live app embeds questions with the old model. Then delete `data/models-old`.
- **What parsing keeps:** rules in `ingest/wikitext.py` decide which templates become text (for example `{{km|5}}` → "5 km", region lists, place markers); every other template is dropped. To keep a new one, add a line to `INLINE_TEMPLATES` or `_template_text` with a test.
- **Where files go:** `data/` at the repo root, git-ignored. Set `DATA_DIR` to use another folder.
- **Tests** use a small invented fixture in `backend/tests/fixtures/`, never the real dump. `test_embeddings.py` needs the model, so the first test run downloads it.

## Retrieval

Retrieval finds the chunks that best match a question ([ADR 0014](decisions/0014-retrieval-query-and-filters.md)); the answer endpoint (slice 7) and the retrieval eval (slice 6b) call `travel_guide.retrieve.retrieve()`. To try it by hand against the loaded local database, from `backend/`:

```powershell
$env:DATABASE_URL = "postgresql://travel@127.0.0.1:5432/travel"
uv run python -m travel_guide.retrieve "where can I get seafood chowder?" --province "nova scotia"
uv run python -m travel_guide.retrieve "bars" --region montreal --type drink --type eat -k 5
uv run python -m travel_guide.retrieve "hiking trails" --near 52.873 -118.081 --radius-km 25
```

- It prints each hit's similarity (1 is the same direction as the question), article › section, listing, province and distance, and the start of the text.
- Filters: `--province` (any case or accents; pages with no province, such as national ones, stay in), `--region` (any name in a region path: region, city, park), `--type` (repeatable: see, do, buy, eat, drink, sleep, go, listing), `--near LAT LON` with `--radius-km` (default 50, at most 200). `-k` is 1 to 20 (default 8).
- `retrieve failed: RetrievalError: database not loaded` means run ingest's `embed` first; `another embedding model` means the database was loaded with a different model: reload it.
- The question goes on the command line, so it lands in your shell history. The app itself never logs questions.

### Retrieval eval

A fixed set of questions with the articles a good answer should draw on ([docs/eval/retrieval.md](eval/retrieval.md)). They live in `src/travel_guide/eval/questions.toml`. After editing them, or after any reload, check them against the loaded database:

```powershell
uv run python -m travel_guide.eval.check
```

It names the database (local or remote) and every problem (an unknown title or region, an evidence pattern an article never matches), and exits 1 if there are any.

To score retrieval on them (it runs the check first):

```powershell
uv run python -m travel_guide.eval.retrieval --output ../data/processed/eval-run.txt
```

It writes a block per question, the summaries and R1 to that file (or to the console without `--output`), and a review file (`data/processed/eval-review.toml`) for marking changes to the expected articles. Use `--output` rather than a shell redirect, which can garble `›` and accents on Windows. How to read the output is in [docs/eval/retrieval.md](eval/retrieval.md#running-it).

## Answers

`POST /api/answer` answers a question from the guide with Claude ([ADR 0015](decisions/0015-answer-endpoint.md)). It needs the loaded local database with the migrations applied (`migrate` adds the `daily_usage` table), and two settings in `backend/.env`: `ANTHROPIC_API_KEY` (a key from the Anthropic console; a short-lived one is fine) and `ACCESS_CODE` (any value locally). Without either it answers 503 `not_configured`, and the API logs which variable is missing when it starts. Locally it always uses the key; the deployed app signs in with its AWS role instead ([ADR 0015](decisions/0015-answer-endpoint.md), amendment of 2026-12-21). Each question costs about $0.0005 and counts toward `DAILY_QUESTION_CAP`.

To try it, start the API (`uv run uvicorn travel_guide.main:app --reload`), write the request body to a file so the question stays out of your shell history, and send it:

```powershell
# question.json: {"question": "Where can I get seafood chowder in Halifax?"}
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/answer -ContentType "application/json" -InFile question.json -Headers @{ "X-Access-Code" = "your-local-code" }
```

- The reply has `answer` (with `[n]` markers), `citations` (article, section, Wikivoyage link, last edited, an excerpt), `provinces` and `truncated`. Errors are `{code, message}`; the table is in ADR 0015.
- The body can also hold `history` (up to 3 earlier `{question, answer}` pairs, oldest first), `province`, and `summary` and `suggested_question` exactly as the last reply returned them ([ADR 0016](decisions/0016-follow-up-search-and-summary.md)). With history, the search also runs on each earlier question joined to the new one, and 12 chunks go to Claude.
- The reply also has `summary` (send it back next time; never shown) and `suggested_question` (Claude's guess when it isn't sure what you mean, or null).
- The log line `answer: in=… out=… searches=… chunks=… search_ms=… claude_ms=…` gives counts and timings; nothing logs the question, the summary or the suggestion. More lines time a question's steps, each logged as the step finishes so a request killed at the timeout still shows how far it got: `timings: setup_ms=… connect_ms=…` (from the request reaching the app to the database connect, including the first SSM read on Lambda; the connect itself, which includes Neon waking), `timings: reserve_ms=…` (the cap's update, Neon's first query), then for each search `search: load_ms=…` (loading the model, on a copy's first search only; 0 after), `search: embed_ms=…` and `search: query_ms=…` (the database part), then `timings: retrieve_ms=…` (from the connect: the cap and all the searches), and, on Lambda, `sts token ms=…` (getting the Claude sign-in token, which is part of `claude_ms`). The cold start before the app sees the request isn't in them: on Lambda it's the `Init Duration` in the log's `REPORT` line. `POST /api/warm` logs `warm: zone=…` (the copy's Availability Zone ID on Lambda, `-` elsewhere), `warm: load_ms=…` and `warm: embed_ms=…`, each as it finishes. Through API Gateway, a question first logs `timings: before_app_ms=…` (and a warm-up `warm: before_app_ms=…`): the time from the gateway receiving the request to the app starting, cold start included, from the gateway's clock; `-` when the request context has no usable time, nothing locally. So `before_app_ms + search_ms + claude_ms` is about a question's time from the gateway. Before calling Claude it logs `timings: claude_timeout_ms=…` (the time Claude was given); a question refused for lack of time logs `out of time: elapsed_ms=…` instead. A question refused by the daily cap logs `daily_limit: reached`; after that the same copy refuses without the database until midnight UTC, logging only `daily_limit: remembered` (and `before_app_ms` through the gateway). After resetting the local counter by hand (`daily_usage`), restart the API so it forgets. Error lines name the cause's class too, such as `/api/answer upstream_unavailable: ClaudeUnavailable from APITimeoutError` (a timeout) or `… from RateLimitError`, `OverloadedError` or `BadRequestError` (Claude refused: the SDK's class for the status; `BadRequestError` includes running out of credit).
- The tests never call Claude: they use a fake client (`tests/fakes.py`).

### The live check

Before merging a change to the prompt or the follow-up search, run the live check: real Claude calls (about 2 cents) against the loaded local database, never Neon and never the daily cap. It reads `ANTHROPIC_API_KEY` from `backend/.env` through the app's settings and is skipped unless asked for:

```powershell
$env:RUN_LIVE_TESTS = "1"; uv run pytest -m live; Remove-Item Env:RUN_LIVE_TESTS
```

It prints only pass or fail. The questions, answers, summaries and token counts go to `data/processed/live-review.md` (outside git) for reading. Claude-judged cases run 3 times: follow-ups pass on 2 of 3, injection cases need all 3. The bar (ADR 0016): every injection case holds, at most one follow-up case fails, and the eval questions asked after an unrelated question stay within one question and 0.03 MRR of the question alone. `LIVE_DATABASE_URL` points it at another local database; anything not on this machine is refused.

## Settings and Neon

Settings come from environment variables, listed in `backend/.env.example`. To change them locally, copy it to `backend/.env` (git-ignored). Locally you don't need any: the defaults point at the Docker database.

- **Database URL:** the default is `postgresql://travel@127.0.0.1:5432/travel`. Use `127.0.0.1`, not `localhost`: on Windows `localhost` tries IPv6 first and each connection waits about 2 seconds.
- **Neon:** Neon gives two URLs for the same database.
  - The **direct** URL is for running `migrate` (and later ingest) from your machine: put it in `backend/.env` as `DATABASE_URL`, then remove it when you're done. Ingest's `embed` would load into it while it's there.
  - The **pooled** URL (its host contains `-pooler`), with the app's own `travel_app` role, is for the deployed app, which reads it from AWS SSM. Setting up Neon is in the [deployment guide](deployment.md#8-the-database-neon).
- **Secrets:** never commit a URL with a password, or any key. The pre-commit hook runs `scripts/scan_secrets.py`, which blocks them; run it by hand with `py -3 -I scripts/scan_secrets.py` (Windows) or `python3 -I scripts/scan_secrets.py`.
