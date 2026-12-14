# syntax=docker/dockerfile:1.7
# Immagine di kingwin-panel. Build dalla radice del repo:
#   docker build -f deploy/Dockerfile -t kingwin-panel .
# Nessun secret dentro l'immagine: tutto arriva dal .env sul server (env_file nel compose).

# --- builder: venv con le sole dipendenze di produzione -----------------------------------
FROM python:3.12-slim-bookworm AS builder
COPY --from=ghcr.io/astral-sh/uv:0.9.21 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# --- runtime ------------------------------------------------------------------------------
FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.source="https://github.com/braymix/kingwin-panel" \
      org.opencontainers.image.description="Pannello web per vedere e gestire le app Docker su kingwin"
# CLI docker + plugin compose: il pannello gestisce i container tramite il socket montato (rw)
# e lancia /srv/platform/bin/deploy-app.sh per i redeploy (come fa la CI via SSH).
COPY --from=docker:27.5-cli /usr/local/bin/docker /usr/local/bin/docker
RUN mkdir -p /usr/local/lib/docker/cli-plugins \
 && python -c "import urllib.request; urllib.request.urlretrieve('https://github.com/docker/compose/releases/download/v2.32.4/docker-compose-linux-x86_64', '/usr/local/lib/docker/cli-plugins/docker-compose')" \
 && chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp
COPY --from=builder /opt/venv /opt/venv
WORKDIR /app
COPY --chown=root:root app ./app
# L'utente lo fissa il compose del server (user: "1000:999" = deploy:docker).
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=5 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
