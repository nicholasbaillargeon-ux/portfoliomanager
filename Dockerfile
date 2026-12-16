# syntax=docker/dockerfile:1
#
# Stock Portfolio Manager — container image.
#
#   docker build -t grandpa-app:latest .
#   docker run -d --name grandpa-app -p 8100:8100 \
#       -v grandpa-data:/data grandpa-app:latest
#
# The app itself is two files and a static directory; everything interesting
# here is about the three things that must NOT be baked into the image:
# the database, the safety snapshots, and the timezone.

# uv resolves and installs from uv.lock, so the image gets the exact versions
# the test suite ran against rather than "whatever PyPI had at build time".
# Pinned: a floating :latest would make this build unreproducible, which is the
# one thing a lockfile exists to prevent.
FROM ghcr.io/astral-sh/uv:0.11.31 AS uv

# ---------------------------------------------------------------- dependencies
FROM python:3.13-slim AS deps
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never
# Built at /app, the same path it is copied to in the final stage: a virtualenv
# records its own prefix in pyvenv.cfg and in every console-script shebang, so
# building at one path and copying to another produces a venv whose `uvicorn`
# points at a python that isn't there.
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# --------------------------------------------------------------------- runtime
FROM python:3.13-slim

# TZ is load-bearing, not cosmetic. "What did this close at on my purchase
# date" and "is this lot long-term yet" are date questions, and a container on
# UTC is already tomorrow for most of a US evening — the same off-by-one-day
# bug that was fixed in the browser with todayISO(). tzdata is installed
# because python:slim ships no zoneinfo database, so ZoneInfo would raise.
ENV TZ=America/New_York \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH" \
    # Both of these default to paths inside the source tree. Pointed at /data,
    # which is a volume, so the portfolio survives `docker rm` and an image
    # rebuild. Baking portfolio.db into an image would hand every container
    # a stale copy of someone's holdings.
    GRANDPA_DB=/data/portfolio.db \
    GRANDPA_BACKUPS=/data/backups

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && ln -snf /usr/share/zoneinfo/$TZ /etc/localtime && echo $TZ > /etc/timezone

WORKDIR /app
COPY --from=deps /app/.venv /app/.venv
COPY app.py visitors.py sample_portfolio.json ./
COPY static/ ./static/

# Unprivileged, and the same uid the combined-showcase image uses so a shared
# bind mount has one owner across both. /data is chowned here because a named
# volume inherits the mount point's ownership on first use.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data/backups \
    && chown -R app:app /app /data
USER app

VOLUME ["/data"]
EXPOSE 8100

# "/" is a static file read: it proves the server is serving without spending a
# Yahoo Finance call, which /api/portfolio would.
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/').read()"

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8100"]
