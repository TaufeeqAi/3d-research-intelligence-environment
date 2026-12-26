# syntax=docker/dockerfile:1
# The backup tool (ADR-0032): the backend's code and dependencies, the PostgreSQL 18 client
# programs and age. A restore migrates, rebuilds and checks with the application's own code, so the
# tool must be built from the same commit as the API and the workers.
#
# Build context: the repository root.
#   docker build --file infrastructure/backup/Dockerfile --tag research-backup .
#
# Base images are pinned by digest; Dependabot proposes new ones.
FROM python:3.14-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

# pg_dump must not be older than the server. Debian brings the signing key of the PostgreSQL
# project's own repository, which has every current major version.
RUN apt-get update \
    && apt-get install --yes --no-install-recommends age ca-certificates postgresql-common \
    && /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
    && apt-get install --yes --no-install-recommends postgresql-client-18 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.8.2@sha256:a7999d42cba0e5af47ef3c06ac310229c7f29c5314e35902f8353e8e170eeed1 /uv /bin/uv

WORKDIR /srv/backend

COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev

COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/app ./app
COPY infrastructure/backup/research_backup /srv/backup/research_backup

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin research \
    && install --directory --owner=10001 --mode=755 /backups
USER 10001

ENV PATH="/srv/backend/.venv/bin:$PATH" \
    PYTHONPATH="/srv/backup" \
    RESEARCH_BACKUP_DIR="/backups"

ENTRYPOINT ["python", "-m", "research_backup"]
CMD ["--help"]
