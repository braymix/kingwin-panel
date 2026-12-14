# kingwin-panel

Pannello web che vive **su kingwin** (stesso server delle altre app) e mostra/gestisce
tutte le app Docker del server: stato e health dei container, host pubblico (dalle label
Traefik), CPU/memoria, log, e azioni **avvia / ferma / riavvia / redeploy** (via
`/srv/platform/bin/deploy-app.sh`, con health-check e rollback automatico).

- **Stack:** Python 3.12, FastAPI + Jinja2 (no build front-end), CLI `docker` + plugin compose
  dentro l'immagine, socket `/var/run/docker.sock` montato rw, `/srv/apps` montato rw.
- **Deploy:** come le altre app della piattaforma — push su `main` → GitHub Actions →
  immagine `ghcr.io/braymix/kingwin-panel:sha-xxxxxxx` → `deploy-app.sh kingwin-panel` su kingwin,
  dietro Traefik su `https://panel.185-91-127-214.sslip.io`.
- **Accesso:** una sola password (`PANEL_PASSWORD_HASH` = sha256 hex nel `.env` sul server),
  sessione cookie firmata, CSRF su ogni POST, rate limit sul login, header di sicurezza (CSP ecc.).
- **PWA installabile:** manifest + service worker + icone (anche maskable) — dal telefono:
  Android/Chrome → "Aggiungi a schermata Home" (banner con pulsante), iPhone → Condividi →
  «Aggiungi alla schermata Home». Offline: gli asset statici restano in cache, le pagine
  cadono su `/offline`.

## Setup sul server (una volta)

```bash
ssh kingwin 'mkdir -p /srv/apps/kingwin-panel'
# copia deploy/docker-compose.yml in /srv/apps/kingwin-panel/docker-compose.yml
# e crea /srv/apps/kingwin-panel/.env (vedi .env.example):
#   IMAGE_TAG=latest, PANEL_APP_HOST=panel.185-91-127-214.sslip.io,
#   PANEL_PASSWORD_HASH=<sha256 password>, PANEL_SESSION_SECRET=<random>
# poi il primo deploy parte dalla CI al primo push su main.
```

## Sviluppo in locale

```bash
uv sync --group dev
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
uv run mypy
PANEL_APP_ENV=dev PANEL_PASSWORD_HASH=$(python3 -c "import hashlib;print(hashlib.sha256(b'dev').hexdigest())") \
PANEL_SESSION_SECRET=dev-secret uv run uvicorn app.main:app --port 8000
```

Senza docker sotto mano il pannello mostra le app vuote: i test usano una CLI docker finta.

## API (tutte dietro login, CSRF sui POST)

| Metodo | Path | Cosa fa |
| --- | --- | --- |
| GET | `/health` | pubblico: stato del socket docker |
| GET | `/api/apps` | JSON: server + app con container e stats |
| GET | `/api/metrics` | serie temporale CPU/RAM (campioni ogni 5 s, ultimi 60 min) per i grafici |
| GET | `/partials/apps` | HTML parciale della griglia (polling live) |
| POST | `/api/apps/{app}/action` | `{"action": "start\|stop\|restart"}` via `docker compose` |
| POST | `/api/apps/{app}/redeploy` | `{"tag": "sha-xxxxxxx\|latest"}` → job con output live |
| GET | `/api/jobs`, `/api/jobs/{id}` | stato dei deploy |
| GET | `/api/logs/{container}?tail=N` | ultimi log del container |
