# The backend's container image for AWS Lambda (ADR 0005). From backend/:
#   docker build --pull --platform linux/amd64 --provenance=false -t travel-guide-backend:dev .
# Local checks: docs/development.md, "Backend image".
#
# Lambda runs it through AWS Lambda Web Adapter, which turns Lambda's events into HTTP requests
# to uvicorn on port 8080; events that aren't HTTP requests (a direct invoke, the keep-warm ping)
# arrive as POST /api/warm. The embedding model is baked in and checked against the snapshot
# during the build, so a cold start never downloads it and never runs a changed model.

# Named stages, so Dependabot sees every image this file uses.
FROM ghcr.io/astral-sh/uv:0.14.0 AS uv
FROM public.ecr.aws/awsguru/aws-lambda-adapter:1.1.0 AS adapter

FROM python:3.12-slim-trixie AS base
# ONNX Runtime (which runs the model) sends usage telemetry by default on Linux: the app has no
# analytics, so turn it off everywhere the model runs.
ENV ORT_DISABLE_TELEMETRY=1 \
    PYTHONUNBUFFERED=1

# The locked dependencies only (no dev group, not the project itself), into /app/.venv.
FROM base AS deps
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /build
RUN --mount=from=uv,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    uv sync --locked --no-dev --no-install-project

# Download the model (about 90 MB). This step reruns only when the dependencies or the snapshot
# change: the snapshot is mounted (not read) so that accepting new model files with a new
# snapshot also downloads them again, rather than reusing an old cached copy. The name is
# travel_guide.embeddings.MODEL_NAME; the check below fails if the two ever differ.
FROM deps AS model
RUN --mount=type=bind,source=tests/fixtures/embedding_snapshot.json,target=/tmp/snapshot.json \
    /app/.venv/bin/python -c "from fastembed import TextEmbedding; \
TextEmbedding('sentence-transformers/all-MiniLM-L6-v2', cache_dir='/opt/models')" \
    && chmod -R a+rX /opt/models

FROM base AS runtime
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONPATH=/app \
    PYTHONDONTWRITEBYTECODE=1 \
    FASTEMBED_CACHE_PATH=/opt/models \
    HF_HUB_OFFLINE=1 \
    AWS_LWA_PORT=8080 \
    AWS_LWA_READINESS_CHECK_PATH=/api/health \
    AWS_LWA_PASS_THROUGH_PATH=/api/warm
COPY --from=adapter /lambda-adapter /opt/extensions/lambda-adapter
COPY --from=model /opt/models /opt/models
COPY --from=deps /app/.venv /app/.venv
# The source is copied rather than installed: a code change is a small layer of its own.
COPY src/travel_guide /app/travel_guide
WORKDIR /app
RUN python -m compileall -q /app/travel_guide \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
# Lambda picks its own user; this one keeps local runs off root.
USER 10001

# The baked-in model must give the snapshot's vectors, offline and as a non-root user (ADR 0013).
RUN --network=none \
    --mount=type=bind,source=tests/fixtures/embedding_snapshot.json,target=/tmp/snapshot.json \
    python -m travel_guide.embedding_check /tmp/snapshot.json

EXPOSE 8080
# No access log: it would put request lines in Lambda's logs, which hold errors, timings and the
# zone ID only.
CMD ["uvicorn", "travel_guide.main:app", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
