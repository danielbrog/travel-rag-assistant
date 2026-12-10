# 0005. Serverless deployment on AWS at travel.danielbrog.ca

- Status: Accepted
- Date: 2026-12-10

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
