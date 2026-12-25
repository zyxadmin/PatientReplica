FROM ghcr.io/astral-sh/uv:0.13.17@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9 AS uv
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS deps
WORKDIR /srv
COPY --from=uv /uv /usr/local/bin/uv
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache --no-python-downloads

FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS runtime
WORKDIR /srv
ENV PATH="/srv/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# An empty named volume inherits this directory's owner and mode on first mount.
RUN useradd --create-home --uid 10001 backend \
    && install -d -m 0700 -o backend -g backend /var/lib/patient-replica/ods \
        /run/literature-key /run/literature
COPY --from=deps /srv/.venv ./.venv

FROM runtime AS literature-egress
RUN printf '%s\n' 'deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] https://deb.debian.org/debian bookworm main' > /tmp/bookworm.list \
    && apt-get -o Dir::Etc::sourcelist=/tmp/bookworm.list -o Dir::Etc::sourceparts=- update \
    && apt-get -o Dir::Etc::sourcelist=/tmp/bookworm.list -o Dir::Etc::sourceparts=- install -y --no-install-recommends nftables \
    && dpkg-query -W nftables \
    && rm -rf /var/lib/apt/lists/* /tmp/bookworm.list
COPY app/ app/
USER backend

FROM runtime AS backend
COPY alembic.ini ./
COPY migrations/ migrations/
COPY app/ app/
USER backend
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
