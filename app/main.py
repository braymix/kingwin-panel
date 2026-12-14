"""Kingwin Panel — web app su kingwin per vedere e gestire tutte le app Docker del server.

Pattern della piattaforma: container dietro Traefik (rete edge), healthcheck su /health,
deploy via /srv/platform/bin/deploy-app.sh. Gestione container via CLI docker + socket montato.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import subprocess
import threading
import time
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Query, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
)
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import Settings
from app.docker import TAG_RE, DockerClient, build_apps
from app.metrics import MetricsSampler
from app.security import (
    CSRF_FIELD,
    LoginRateLimiter,
    LoginRequired,
    SecurityHeadersMiddleware,
    SessionCookieMiddleware,
    build_csp,
    get_session,
    require_login,
    sign_session,
    verify_csrf,
)

BASE_DIR = Path(__file__).parent
STATIC_DIR = BASE_DIR / "static"
TEMPLATES = Jinja2Templates(directory=str(BASE_DIR / "templates"))
STATUS_LABELS = {
    "running": "attivo",
    "stopped": "fermo",
    "mixed": "parziale",
    "empty": "nessun container",
}
ACTIONS = ("start", "stop", "restart")


def _asset_version() -> str:
    h = hashlib.sha256()
    for name in ("app.css", "app.js", "chart.umd.min.js"):
        p = BASE_DIR / "static" / name
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()[:10]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title="kingwin-panel", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.docker = DockerClient(settings.apps_dir, settings.deploy_script, settings.docker_bin)
    app.state.metrics = MetricsSampler(app.state.docker, interval_s=5, max_samples=720)
    jobs: dict[str, dict[str, Any]] = {}
    app.state.jobs = jobs
    app.state.jobs_lock = threading.Lock()
    app.state.login_limiter = LoginRateLimiter()
    app.add_middleware(SecurityHeadersMiddleware, csp=build_csp(), hsts=settings.is_prod)
    app.add_middleware(SessionCookieMiddleware)
    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

    @app.exception_handler(LoginRequired)
    async def login_required_handler(request: Request, _exc: LoginRequired) -> Response:
        if request.url.path.startswith("/api/"):
            return JSONResponse({"detail": "login richiesto"}, status_code=401)
        return RedirectResponse(f"/login?next={request.url.path}", status_code=303)

    def render(
        request: Request, name: str, ctx: dict[str, Any] | None = None, **kw: Any
    ) -> HTMLResponse:
        session = get_session(request)
        base: dict[str, Any] = {
            "csrf_token": session.get("csrf", ""),
            "logged_in": bool(session.get("auth")),
            "app_host": settings.app_host,
            "asset_version": _asset_version(),
            "STATUS_LABELS": STATUS_LABELS,
        }
        base.update(ctx or {})
        resp = TEMPLATES.TemplateResponse(request, name, base, **kw)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def panel_ctx() -> dict[str, Any]:
        server, apps, _stats = build_apps(app.state.docker)
        return {"server": server, "apps": apps}

    def _start_job(app_name: str, tag: str) -> str:
        job_id = secrets.token_urlsafe(8)
        job: dict[str, Any] = {
            "id": job_id,
            "app": app_name,
            "tag": tag,
            "status": "running",
            "output": [],
            "started_at": time.time(),
        }
        with app.state.jobs_lock:
            app.state.jobs[job_id] = job

        def run() -> None:
            client: DockerClient = app.state.docker
            args, cwd = client.redeploy_cmd(app_name, tag)
            try:
                proc = subprocess.Popen(  # noqa: S603 - script fisso del server, argomenti sanificati
                    args, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
                )
                assert proc.stdout is not None
                for line in proc.stdout:
                    job["output"].append(line.rstrip("\n"))
                    del job["output"][:-500]
                rc = proc.wait(timeout=900)
                job["status"] = "done" if rc == 0 else "error"
            except Exception as e:  # il job non deve mai far cadere il server
                job["status"] = "error"
                job["output"].append(f"errore interno: {e}")
            job["finished_at"] = time.time()

        threading.Thread(target=run, daemon=True).start()
        return job_id

    # --- pubblici ---------------------------------------------------------------------------
    @app.get("/health", include_in_schema=False)
    def health() -> JSONResponse:
        return JSONResponse({"status": "ok", "docker": app.state.docker.healthy()})

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest() -> JSONResponse:
        body = {
            "name": "Kingwin Panel",
            "short_name": "Kingwin",
            "description": "Le app del server kingwin: stato, log, avvia/ferma/riavvia/redeploy.",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#070b16",
            "theme_color": "#070b16",
            "lang": "it",
            "icons": [
                {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
                {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
                {
                    "src": "/static/icons/icon-maskable-512.png",
                    "sizes": "512x512",
                    "type": "image/png",
                    "purpose": "maskable",
                },
            ],
        }
        return JSONResponse(body, media_type="application/manifest+json")

    _SW_SOURCE = (STATIC_DIR / "sw.js").read_text().replace("__ASSET_VERSION__", _asset_version())

    @app.get("/sw.js", include_in_schema=False)
    def service_worker() -> Response:
        # Dalla radice, così lo scope del service worker è "/".
        return Response(
            _SW_SOURCE,
            media_type="text/javascript",
            headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
        )

    @app.get("/offline", include_in_schema=False)
    def offline(request: Request) -> HTMLResponse:
        return render(request, "offline.html")

    @app.get("/login")
    def login_page(request: Request) -> Response:
        session = get_session(request)
        if session.get("auth"):
            return RedirectResponse("/", status_code=303)
        return render(request, "login.html")

    @app.post("/login")
    async def login(request: Request) -> Response:
        session = get_session(request)
        form = await request.form()
        sent = form.get(CSRF_FIELD)
        if not sent or not hmac.compare_digest(str(session.get("csrf", "")), str(sent)):
            return render(
                request,
                "login.html",
                {"error": "Sessione scaduta. Ricarica e riprova."},
                status_code=403,
            )
        ip = request.client.host if request.client else "?"
        if not app.state.login_limiter.allow(ip):
            return render(
                request,
                "login.html",
                {"error": "Troppi tentativi. Aspetta qualche minuto."},
                status_code=429,
            )
        if not settings.check_password(str(form.get("password", ""))):
            return render(request, "login.html", {"error": "Password errata."})
        next_url = str(form.get("next", "/")) or "/"
        if not next_url.startswith("/"):
            next_url = "/"
        session["auth"] = True
        resp = RedirectResponse(next_url, status_code=303)
        resp.set_cookie(
            "panel_session",
            sign_session(settings.session_secret, session),
            max_age=settings.session_max_age_s,
            httponly=True,
            samesite="lax",
            secure=settings.is_prod,
        )
        return resp

    # --- protetti ---------------------------------------------------------------------------
    @app.post("/logout")
    async def logout(
        _s: Annotated[dict[str, object], Depends(require_login)],
        _c: Annotated[None, Depends(verify_csrf)],
    ) -> Response:
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie("panel_session")
        return resp

    @app.get("/")
    def index(
        request: Request, _s: Annotated[dict[str, object], Depends(require_login)]
    ) -> HTMLResponse:
        return render(request, "index.html", panel_ctx())

    @app.get("/partials/apps")
    def partials_apps(
        request: Request, _s: Annotated[dict[str, object], Depends(require_login)]
    ) -> HTMLResponse:
        return render(request, "partials/apps.html", panel_ctx())

    @app.get("/api/apps")
    def api_apps(_s: Annotated[dict[str, object], Depends(require_login)]) -> JSONResponse:
        server, apps, _stats = build_apps(app.state.docker)
        return JSONResponse({"server": server, "apps": [a.to_dict() for a in apps]})

    @app.get("/api/metrics")
    def api_metrics(_s: Annotated[dict[str, object], Depends(require_login)]) -> JSONResponse:
        sampler: MetricsSampler = app.state.metrics
        sampler.ensure_started()  # thread lazy: parte alla prima richiesta (nei test resta fermo)
        return JSONResponse({"interval_s": sampler.interval_s, "samples": sampler.snapshot()})

    @app.post("/api/apps/{app_name}/action")
    async def api_action(
        app_name: str,
        request: Request,
        _s: Annotated[dict[str, object], Depends(require_login)],
        _c: Annotated[None, Depends(verify_csrf)],
    ) -> JSONResponse:
        try:
            body = await request.json()
        except ValueError:
            body = {}
        action = str(body.get("action", ""))
        if action not in ACTIONS:
            return JSONResponse(
                {"ok": False, "error": f"azione non valida: {action!r}"}, status_code=400
            )
        if app_name not in app.state.docker.deployable_apps():
            return JSONResponse(
                {"ok": False, "error": f"app sconosciuta: {app_name}"}, status_code=404
            )
        try:
            out = app.state.docker.compose(app_name, action)
            return JSONResponse(
                {"ok": True, "app": app_name, "action": action, "output": out[-2000:]}
            )
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            return JSONResponse({"ok": False, "app": app_name, "action": action, "error": str(e)})

    @app.post("/api/apps/{app_name}/redeploy")
    async def api_redeploy(
        app_name: str,
        request: Request,
        _s: Annotated[dict[str, object], Depends(require_login)],
        _c: Annotated[None, Depends(verify_csrf)],
    ) -> JSONResponse:
        try:
            body = await request.json()
        except ValueError:
            body = {}
        tag = str(body.get("tag", ""))
        if not TAG_RE.match(tag):
            return JSONResponse(
                {"ok": False, "error": "tag non valido (sha-xxxxxxx o latest)"}, status_code=400
            )
        if app_name not in app.state.docker.deployable_apps():
            return JSONResponse(
                {"ok": False, "error": f"app sconosciuta: {app_name}"}, status_code=404
            )
        job_id = _start_job(app_name, tag)
        return JSONResponse({"ok": True, "job": job_id, "app": app_name, "tag": tag})

    @app.get("/api/jobs")
    def api_jobs(_s: Annotated[dict[str, object], Depends(require_login)]) -> JSONResponse:
        with app.state.jobs_lock:
            jobs = sorted(app.state.jobs.values(), key=lambda j: j["started_at"], reverse=True)[:20]
        return JSONResponse({"jobs": jobs})

    @app.get("/api/jobs/{job_id}")
    def api_job(
        job_id: str, _s: Annotated[dict[str, object], Depends(require_login)]
    ) -> JSONResponse:
        with app.state.jobs_lock:
            job = app.state.jobs.get(job_id)
            snapshot = {**job, "output": job["output"][-200:]} if job else None
        if not snapshot:
            return JSONResponse({"detail": "job non trovato"}, status_code=404)
        return JSONResponse(snapshot)

    @app.get("/api/logs/{container}")
    def api_logs(
        container: str,
        _s: Annotated[dict[str, object], Depends(require_login)],
        tail: int = Query(default=0, ge=1, le=2000),
    ) -> PlainTextResponse:
        try:
            text = app.state.docker.logs(container, tail or settings.log_tail)
        except (RuntimeError, subprocess.TimeoutExpired) as e:
            return PlainTextResponse(str(e), status_code=404)
        resp = PlainTextResponse(text)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    return app


app = create_app()
