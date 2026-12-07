# syntax=docker/dockerfile:1.7
# Build from the repository root:  docker build -f apps/api/Dockerfile .
#
# Runtime commands (same image):
#   default                     uvicorn API (+ embedded run worker when EMBEDDED_WORKER=true)
#   alembic upgrade head        apply migrations (run as a separate release/pre-deploy step)
#   python -m promptsuite.api.seed        idempotent demo seed (--force to wipe and reseed)
#   python -m promptsuite.api.worker      standalone worker (with EMBEDDED_WORKER=false on the API)

ARG PYTHON_VERSION=3.12

# ---- builder: resolve dependencies into a virtualenv ----
FROM python:${PYTHON_VERSION}-slim AS builder
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY apps/api/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

# ---- runtime: slim, non-root ----
FROM python:${PYTHON_VERSION}-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/opt/venv/bin:$PATH PYTHONPATH=/app PORT=4500
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app apps/api/promptsuite ./promptsuite
COPY --chown=app:app apps/api/alembic ./alembic
COPY --chown=app:app apps/api/alembic.ini ./alembic.ini
COPY --chown=app:app examples/promptsuite.yaml ./examples/promptsuite.yaml
USER app
EXPOSE 4500
HEALTHCHECK --interval=15s --timeout=3s --start-period=15s --retries=5 \
  CMD python -c "import os,urllib.request,sys; sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"4500\")}/health', timeout=2).status == 200 else 1)"
# One process: the embedded worker and the in-memory rate limiter live in it. Scale with replicas
# plus EMBEDDED_WORKER=false and a dedicated worker service if needed.
CMD ["sh", "-c", "exec uvicorn promptsuite.api.main:app --host 0.0.0.0 --port ${PORT:-4500} --proxy-headers --forwarded-allow-ips='*'"]
