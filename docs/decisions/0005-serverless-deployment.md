# 0005. Serverless deployment on AWS at travel.danielbrog.ca

- Status: Accepted
- Date: 2026-12-10
- Amended: 2026-12-21 (the backend image; how it is pushed); 2026-12-22 (the Lambda, its role and its image permission; the API address; the warm route; the deploy check)

## Context

The app should be publicly reachable at low traffic for about $5 a month in total, Claude API usage included (see [0008](0008-cost-and-abuse-guards.md)). Its owner already has the domain `danielbrog.ca`.

## Decision

- **Front end:** static Angular build in a private S3 bucket behind CloudFront.
- **Backend:** FastAPI packaged as a container image in ECR, run on AWS Lambda behind an API Gateway HTTP API. The MiniLM model is built into the image, so it never downloads at startup. FastAPI runs as an ordinary web server through **AWS Lambda Web Adapter**, so the same image runs locally, and response streaming can be added later without changing the app.
- **Account:** a dedicated AWS account for this project under AWS Organizations, so its bill and budget alert cover only this app.
- **One origin:** CloudFront serves the site and routes `/api/*` to API Gateway, so the browser talks to a single address. No CORS setup is needed, and the raw API Gateway URL isn't the public entry point.
- **Domain:** `travel.danielbrog.ca`. Terraform requests a free ACM certificate (in `us-east-1`, which CloudFront requires); the validation record and a CNAME to CloudFront are added by hand at the domain's existing DNS host, so no Route 53 hosted zone is needed.
- **Region:** `us-east-2` (Ohio), matching the database ([0004](0004-postgres-pgvector-on-neon.md)).
- **Database:** Neon ([0004](0004-postgres-pgvector-on-neon.md)).
- An AWS Budgets alert at $5 a month.

## Alternatives considered

- **A small always-on server** (EC2 or Lightsail) running everything in Docker: simpler, but it costs money while idle, needs a public IPv4 address, and small instances struggle to run Postgres and the embedding model together.
- **Container services** (ECS/Fargate, App Runner): always-on pricing for the same idle problem.
- **A path on the main site** (`danielbrog.ca/travel/`): the main site's host would have to forward that path, and the Angular build would need a sub-path base; it couples the two sites. A subdomain keeps them independent.
- **Mangum** (a library that converts Lambda events inside the app): works, but ties the code to Lambda and doesn't support streaming.
- **A zip package instead of a container image:** capped at 250 MB unpacked, which fastembed, ONNX Runtime and the model come close to.
- **Separate origins for site and API:** needs CORS configuration and exposes the API Gateway URL directly.

## Consequences

- Near-zero AWS cost at low traffic; costs scale with use, not time.
- Cold starts add a few seconds to the first request after an idle period.
- The Lambda image must stay small, which shapes the embedding choice ([0002](0002-embeddings-minilm-and-fastembed.md)).
- The backend's routes carry the `/api` prefix and CloudFront forwards the path unchanged; the Lambda Web Adapter readiness path is `/api/health` and its base-path stripping (`AWS_LWA_REMOVE_BASE_PATH`) stays off.
- Two DNS records are a manual step at deploy time, outside Terraform.
- Prices and free-tier allowances are checked again before deploying.

## Amendment (2026-12-21): the backend image

- **Base:** `python:3.12-slim-trixie`, built in stages: the locked packages, then the model, then a final stage with no build tools. AWS's own Lambda Python base is about four times larger, and its runtime client, emulator and boto3 would go unused: the Web Adapter brings its own. Builds use `--pull`, so each one picks up the latest patch of the base (the tag names no patch for Dependabot to bump).
- **The model is built in and checked:** the build downloads all-MiniLM-L6-v2 into `/opt/models` and then, offline and as a non-root user, checks it against the embedding snapshot ([0013](0013-chunking-embedding-and-loading.md)) with the same check the tests use. fastembed fetches the latest model files, so a build that would ship vectors the stored chunks don't match fails instead. The snapshot is also a cache key of the download, so accepting new model files downloads them again rather than reusing an old copy. The app reads the model offline (`HF_HUB_OFFLINE=1`) from a read-only folder, as Lambda's filesystem is read-only except `/tmp`.
- **Privacy:** ONNX Runtime's telemetry, on by default in its Linux builds, is turned off (`ORT_DISABLE_TELEMETRY=1`), and uvicorn's access log is off, so the image sends no telemetry and Lambda's logs hold errors, timings and the zone ID only (the warm route, below).
- **Only named file types** reach the build (`backend/.dockerignore`), so `.env`, keys and notes can't end up in the image.
- **Checked in CI:** the image is built and run read-only as an arbitrary user; the health check and an offline embed must pass, and its settings are read back from the built image.
- **Pushed by a script, not Terraform:** `scripts/deploy_backend.py` builds the image and pushes it to an ECR repository that Terraform owns, and points the Lambda at it, then checks and warms it (below), so a code deploy needs no `terraform apply`. Images are tagged with their git commit and tags are immutable, so a tag always names one build; the script refuses files in `backend/` that aren't in the commit, and skips the build when the commit is already pushed. ECR keeps the newest 3 images to cap storage.
- **The Lambda (slice 12d, 2026-12-22):** Terraform creates the function from one pushed tag and then ignores the image, so the script owns code deploys and an apply only changes settings. Its role may write its own log group, read the one SSM parameter, and get STS sign-in tokens only for `https://api.anthropic.com` lasting at most 300 s; nothing else. The account-wide outbound federation switch is turned on by hand, not by Terraform, whose `destroy` would turn it off for the account. Terraform owns the ECR repository policy that lets Lambda pull this function's image (Lambda can add one itself, but an owned one stays reviewed and limited to this function).
- **The API address (slice 12d, 2026-12-22):** an HTTP API with one catch-all `$default` route passes requests to the function unchanged (payload format 2.0, 30 s, the most HTTP APIs allow); its Lambda permission names only that route. The address isn't printed as an output (it is sensitive) until CloudFront fronts it, though plan and apply lines still show the API's id, which is most of the address; it isn't a secret either way: the access code, throttle and cap guard it ([0008](0008-cost-and-abuse-guards.md)). No access logs, which would cost money and hold visitors' addresses.
- **The warm route (slice 12d, 2026-12-22):** a new copy's first question can stall loading the model (16 s once, measured), so `POST /api/warm` does a first question's one-time setup without its paid work: it loads the model and embeds one fixed text and, on Lambda, reads the Neon URL from SSM and builds the STS and Claude clients. It never connects to Neon, signs in or calls Claude. The Web Adapter sends events that aren't HTTP requests (a direct invoke, a scheduled ping) there (`AWS_LWA_PASS_THROUGH_PATH=/api/warm`); the body is ignored. Each step logs as it finishes (`warm: zone=…`, `warm: load_ms=N`, `warm: embed_ms=N`), with the copy's Availability Zone ID from Lambda's metadata endpoint, to test whether slow loads follow the zone. The zone ID names a data centre, not a visitor. The deploy script calls it after each update, and the keep-warm ping (below) every 5 minutes; it is open, as [0008](0008-cost-and-abuse-guards.md) explains.
- **The keep-warm ping (slice 12, 2026-12-23):** EventBridge Scheduler invokes the function directly every 5 minutes with `{"source":"keep-warm"}`, which reaches the warm route, so one copy stays loaded between visitors and the first visitor after a quiet spell usually lands on a warm copy (Daniel chose on, every 5 minutes; AWS publishes no idle lifetime). It keeps one copy, not the image's cached blocks: a copy AWS recycles is replaced by the next ping, which takes the slow load instead of a visitor. A direct invoke, not a call through the API: no throttle token, no address, no access code. Scheduler invokes asynchronously, so both it and the function's async settings retry 0 times and drop events older than 60 s: a lost ping is replaced by the next. Its own role may only invoke this function, and only Scheduler in this account and schedule group can use it. A broken ping is silent (Lambda counts the invoke as a success whatever the app answers), so `docs/deployment.md` section 13 checks the logs after each apply and deploy rather than adding an alarm. `keep_warm_enabled = false` pauses it. Consequences says costs scale with use, not time: the ping is a small time-based use (about 8,900 invocations a month), still inside the Scheduler and Lambda free tiers.
- **Checked after each update (slice 12d-3):** once the API exists, the script calls `GET /api/health`, then `POST /api/warm`, reading the address from the sensitive `api_url` output and never printing it. Health failing, or an error from the app on warm, exits 1 with the logs command first and then the commands to roll back to the tag the Lambda ran before; a 404 on warm means the commit lacks the route. Warm getting no reply from the app in time (a timeout or a gateway error) only warns and exits 0: a slow first load and a crash look the same from outside, so the logs decide. Rollback stays manual: the script never redeploys on its own, since a failure may be a setting (SSM, Claude ids) that an older image wouldn't fix.
- **When upstream model files change:** a failed model check blocks new builds, not the live app. `--model-from [tag]` builds new code with the model folder of an image already pushed (still checked), until new files are accepted with a new snapshot and a reload.

