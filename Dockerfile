# EvidenceLoop in one container: the React app built with Node, served by FastAPI.
#   docker compose up            (see README, "Run with Docker")

# ---- web: build web/dist -----------------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- app ---------------------------------------------------------------------------------
FROM python:3.12-slim AS app

# git: large repositories are fetched with a sparse checkout. Nothing from a repository runs.
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first (their own layer, rebuilt only when pyproject.toml changes): the core ones
# plus the AI and sign-in extras, read from pyproject.toml.
COPY pyproject.toml ./
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; \
extra = p['optional-dependencies']; \
print('\n'.join(p['dependencies'] + extra['ai'] + extra['auth']))" > /tmp/requirements.txt \
    && pip install -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# The app runs from its source tree (python -m cli.main), so web/dist sits where api/main.py
# looks for it.
COPY analysis/ analysis/
COPY api/ api/
COPY cli/ cli/
COPY core/ core/
COPY ingestion/ ingestion/
COPY intelligence/ intelligence/
COPY retrieval/ retrieval/
COPY storage/ storage/
COPY verification/ verification/
COPY --from=web /web/dist web/dist

COPY docker/entrypoint.py docker/entrypoint.py

# The server runs as an unprivileged user that owns only data/. The entrypoint starts as root
# just long enough to hand data/ to it (a platform's disk may be mounted owned by root), then
# drops root before starting the server.
RUN useradd --create-home --uid 10001 evidenceloop \
    && mkdir -p /app/data \
    && chown evidenceloop:evidenceloop /app/data

# The commit this image was built from, for /api/health (docker build --build-arg GIT_SHA=...).
ARG GIT_SHA=unknown
ENV EL_GIT_SHA=${GIT_SHA}

# The database and the extracted repositories.
VOLUME ["/app/data"]
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import sys, urllib.request; \
sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4).status == 200 else 1)"

ENTRYPOINT ["python", "/app/docker/entrypoint.py"]
CMD ["python", "-m", "cli.main", "serve", "--host", "0.0.0.0", "--port", "8000"]
