# EVENT Coffee bot — non-root runtime image.
#
# Multi-stage: build deps into a venv, then copy that venv + app into a slim
# base. The bot only needs stdlib + its venv at runtime, so the final image
# is small and runs as an unprivileged user.

FROM python:3.12-slim AS builder

ARG VCS_REF
RUN test -n "$VCS_REF"
ENV UV_LINK_MODE=copy
RUN pip install --no-cache-dir uv

WORKDIR /build
COPY pyproject.toml uv.lock README.md ./
COPY app ./app
RUN uv sync --no-dev --frozen --no-editable

FROM python:3.12-slim AS runtime

ARG VCS_REF
RUN test -n "$VCS_REF"
LABEL org.opencontainers.image.source="https://github.com/Amirezamky9/event-coffee-bot-bale" \
      org.opencontainers.image.revision="${VCS_REF}"

# ca-certificates for outbound API TLS; no build tools needed.
RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates && \
    rm -rf /var/lib/apt/lists/*

# Dedicated non-root user + a home it can write to (aiogram may cache).
RUN useradd --create-home --uid 10001 appuser

WORKDIR /srv/app

COPY --from=builder /build/.venv /srv/app/.venv
COPY --from=builder /build/app /srv/app/app
COPY pyproject.toml /srv/app/pyproject.toml

ENV PATH="/srv/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

RUN chown -R appuser:appuser /srv/app

USER appuser

HEALTHCHECK --interval=20s --timeout=5s --start-period=15s --retries=3 \
    CMD python -m app.health_probe || exit 1

CMD ["python", "-m", "app.bot"]
