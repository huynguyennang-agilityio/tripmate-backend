# One image for the three processes (EPIC-11 spec, section 2.8).
# API:       python -m app.main   (the default command)
# Worker:    python -m app.worker
# Scheduler: python -m app.scheduler
# Migrations: python -m alembic upgrade head
# Seed:      python -m app.seed
# All three in one container (production until the beta): python -m app.all_in_one --migrate
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1

WORKDIR /srv

COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev

COPY app ./app
COPY alembic.ini ./
COPY migrations ./migrations

RUN useradd --system --uid 10001 tripmate
USER tripmate

# The release version GET /v1/health returns, fixed when the image is built (the release workflow
# passes the git tag), so redeploying an older image brings its own version back. A run can still
# set RELEASE_VERSION itself, as compose.yaml does.
ARG RELEASE_VERSION=dev
ENV RELEASE_VERSION=$RELEASE_VERSION

EXPOSE 8000
CMD ["python", "-m", "app.main"]
