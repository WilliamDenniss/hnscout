FROM ghcr.io/astral-sh/uv:0.12.7 AS uv

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

COPY --from=uv /uv /uvx /bin/
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

COPY hn_signal_scout ./hn_signal_scout
COPY web ./web

RUN groupadd --system hnscout \
    && useradd --system --gid hnscout --home-dir /app hnscout \
    && chown -R hnscout:hnscout /app

USER hnscout

EXPOSE 8080

CMD ["python", "-m", "web.app"]
