# syntax=docker/dockerfile:1
# Base images are pinned by digest; Dependabot proposes new ones.
FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

COPY --from=ghcr.io/astral-sh/uv:0.8.2@sha256:a7999d42cba0e5af47ef3c06ac310229c7f29c5314e35902f8353e8e170eeed1 /uv /bin/uv

WORKDIR /srv/backend

# Dependencies first, so code changes do not invalidate this layer.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app

# /srv/scratch: where a worker whose file system is read-only builds exports, on a volume.
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin research \
    && install --directory --owner=10001 --mode=700 /srv/scratch
USER 10001

ENV PATH="/srv/backend/.venv/bin:$PATH"
EXPOSE 8000

# The application finds out by itself which address a request came from (RESEARCH_TRUSTED_PROXIES).
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-server-header"]
