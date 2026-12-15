# syntax=docker/dockerfile:1.7
FROM python:3.13-slim-trixie AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# GDAL command-line tools are used by the raster processing pipeline (M2/M3);
# Tesseract reads Khasra numbers during automatic plot extraction.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gdal-bin curl tesseract-ocr \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system app && useradd --system --gid app --home /app app

WORKDIR /app
COPY pyproject.toml ./
# Install pinned dependencies first for layer caching.
RUN python - <<'EOF' > /tmp/requirements.txt
import tomllib
p = tomllib.load(open("pyproject.toml", "rb"))["project"]
print("\n".join(p["dependencies"]))
EOF
RUN pip install -r /tmp/requirements.txt

COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app

# ---- development / test image: adds dev tools and tests ----
FROM base AS dev
RUN python - <<'EOF' > /tmp/requirements-dev.txt
import tomllib
p = tomllib.load(open("pyproject.toml", "rb"))["project"]
print("\n".join(p["optional-dependencies"]["dev"]))
EOF
RUN pip install -r /tmp/requirements-dev.txt
COPY tests ./tests
USER app
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--reload"]

# ---- production image ----
FROM base AS prod
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -fsS http://localhost:8000/api/v1/health/live || exit 1
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--workers", "2"]
