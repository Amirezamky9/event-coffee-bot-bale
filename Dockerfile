# EVENT Coffee bot — non-root runtime image.
#
# Multi-stage: build deps into a venv, then copy that venv + app into a slim
# base. The bot only needs stdlib + its venv at runtime, so the final image
# is small and runs as an unprivileged user.

FROM python:3.12-slim AS builder

ENV UV_LINK_MODE=copy
RUN pip install --no-cache-dir uv

WORKDIR /build
COPY pyproject.toml uv.lock README.md ./
COPY app ./app
RUN uv sync --no-dev --frozen --no-editable

FROM python:3.12-slim AS runtime

# ca-certificates for outbound api.telegram.org TLS; no build tools needed.
RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates && \
    rm -rf /var/lib/apt/lists/*

# Dedicated non-root user + a home it can write to (aiogram may cache).
RUN useradd --create-home --uid 10001 appuser

WORKDIR /srv/app

# venv built in stage 1 (includes the `app` package via --no-install-project
# + the editable-less sync above; the second uv sync installs the project).
COPY --from=builder /build/.venv /srv/app/.venv
COPY --from=builder /build/app /srv/app/app
COPY pyproject.toml /srv/app/pyproject.toml

ENV PATH="/srv/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# Everything readable/writable by the non-root user.
RUN chown -R appuser:appuser /srv/app

USER appuser

EXPOSE 8081

HEALTHCHECK --interval=20s --timeout=5s --start-period=15s --retries=3 \
    CMD python -m app.health_probe || exit 1

CMD ["python", "-m", "app.bot"]
