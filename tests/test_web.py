"""Endpoint web del pannello: login, CSRF, API app/azioni/log/job."""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import PASSWORD
from tests.test_docker import FakeDockerClient

PUBLIC_PREFIXES = ("/health", "/login", "/static", "/manifest.webmanifest", "/sw.js", "/offline")


def make_client(
    settings: Settings, apps_dir: Path, deploy_script: Path | None = None
) -> TestClient:
    from app.metrics import MetricsSampler

    app = create_app(settings)
    fake = FakeDockerClient(apps_dir)
    app.state.docker = fake
    app.state.metrics = MetricsSampler(fake, interval_s=5, max_samples=720)
    if deploy_script is not None:
        fake.deploy_script = str(deploy_script)
    return TestClient(app, base_url="https://testserver")


@pytest.fixture
def client(settings: Settings, apps_dir: Path) -> TestClient:
    return make_client(settings, apps_dir)


def csrf_of(c: TestClient, path: str = "/login") -> str:
    html = c.get(path).text
    m = re.search(r'name="csrf-token" content="([^"]+)"', html)
    assert m, html[:400]
    return m.group(1)


def login(c: TestClient) -> str:
    token = csrf_of(c)
    r = c.post(
        "/login",
        data={"password": PASSWORD, "csrf_token": token, "next": "/"},
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text
    return csrf_of(c, "/")


@pytest.fixture
def auth(client: TestClient) -> TestClient:
    client.headers["X-CSRF-Token"] = login(client)
    return client


def test_health_is_public_and_checks_docker(client: TestClient) -> None:
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "docker": True}


def test_every_route_requires_login_except_public(client: TestClient) -> None:
    def walk(routes: list) -> list:
        from starlette.routing import Mount

        out = []
        for r in routes:
            if isinstance(r, Mount):
                continue  # /static è pubblico per definizione
            if isinstance(r, APIRoute):
                out.append(r)
            elif hasattr(r, "routes"):
                out.extend(walk(r.routes))
        return out

    for route in walk(client.app.routes):
        if any(route.path.startswith(p) for p in PUBLIC_PREFIXES):
            continue
        for method in route.methods:
            r = client.request(method, route.path, follow_redirects=False)
            assert r.status_code in (303, 401), f"{method} {route.path} -> {r.status_code}"


def test_login_wrong_password_shows_error(client: TestClient) -> None:
    token = csrf_of(client)
    r = client.post("/login", data={"password": "sbagliata", "csrf_token": token})
    assert r.status_code == 200
    assert "Password errata" in r.text


def test_login_then_pages(auth: TestClient) -> None:
    r = auth.get("/")
    assert r.status_code == 200
    assert "Kingwin Panel" in r.text
    assert "igautopost" in r.text
    assert "pellewallet" in r.text
    assert "platform" in r.text


def test_api_apps_json(auth: TestClient) -> None:
    data = auth.get("/api/apps").json()
    assert data["server"]["version"] == "27.5.1"
    by_name = {a["name"]: a for a in data["apps"]}
    assert by_name["igautopost"]["status"] == "running"
    assert by_name["igautopost"]["tag"] == "sha-abc1234"
    assert by_name["igautopost"]["host"] == "igautopost.185-91-127-214.sslip.io"
    assert by_name["igautopost"]["containers"][0]["stats"]["cpu"] == "1.50%"
    assert by_name["pellewallet"]["status"] == "empty"


def test_partials_apps_html(auth: TestClient) -> None:
    r = auth.get("/partials/apps")
    assert r.status_code == 200
    assert 'data-app="igautopost"' in r.text
    assert "Avvia" in r.text
    assert "Ferma" in r.text
    assert "Riavvia" in r.text
    assert "Logs" in r.text


def test_action_requires_csrf(auth: TestClient) -> None:
    auth.headers.pop("X-CSRF-Token")
    r = auth.post("/api/apps/igautopost/action", json={"action": "restart"})
    assert r.status_code == 403


def test_action_runs_compose(auth: TestClient, settings: Settings) -> None:
    r = auth.post("/api/apps/igautopost/action", json={"action": "restart"})
    assert r.status_code == 200
    assert r.json()["ok"] is True
    fake = auth.app.state.docker
    args, cwd = fake.calls[-1]
    assert args == ["compose", "restart"]
    assert cwd == str(Path(settings.apps_dir) / "igautopost")


def test_action_validation(auth: TestClient) -> None:
    assert auth.post("/api/apps/igautopost/action", json={"action": "explode"}).status_code == 400
    assert auth.post("/api/apps/inesistente/action", json={"action": "start"}).status_code == 404


def test_logs_endpoint(auth: TestClient) -> None:
    r = auth.get("/api/logs/igautopost-app-1?tail=50")
    assert r.status_code == 200
    assert "log line di prova" in r.text
    fake = auth.app.state.docker
    assert fake.calls[-1][0][:2] == ["logs", "--tail"]


def test_redeploy_job_lifecycle(auth: TestClient, tmp_path: Path) -> None:
    script = tmp_path / "deploy-app.sh"
    script.write_text('#!/bin/sh\necho ">> $1 $2 online"\n')
    script.chmod(0o755)
    fake = auth.app.state.docker
    fake.deploy_script = str(script)
    # tag non valido -> 400
    r = auth.post("/api/apps/pellewallet/redeploy", json={"tag": "evil;rm -rf"})
    assert r.status_code == 400
    # tag valido -> job
    r = auth.post("/api/apps/pellewallet/redeploy", json={"tag": "sha-ff00ee1"})
    assert r.status_code == 200
    job_id = r.json()["job"]
    for _ in range(50):
        job = auth.get(f"/api/jobs/{job_id}").json()
        if job["status"] in ("done", "error"):
            break
        time.sleep(0.1)
    assert job["status"] == "done"
    assert "pellewallet sha-ff00ee1 online" in "\n".join(job["output"])
    assert auth.get("/api/jobs/inesistente").status_code == 404


def test_logout(auth: TestClient) -> None:
    r = auth.post("/logout", follow_redirects=False)
    assert r.status_code == 303
    assert auth.get("/api/apps").status_code in (303, 401)


def test_prod_requires_password_and_secret(apps_dir: Path) -> None:
    with pytest.raises(ValueError, match="PANEL_PASSWORD_HASH"):
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            app_env="prod",
            apps_dir=str(apps_dir),
        )


def test_password_hash_constant_time(settings: Settings) -> None:
    assert settings.password_hash == hashlib.sha256(PASSWORD.encode()).hexdigest()


def test_api_metrics_returns_samples(auth: TestClient) -> None:
    r = auth.get("/api/metrics")
    assert r.status_code == 200
    data = r.json()
    assert data["interval_s"] == 5
    assert isinstance(data["samples"], list)
    # fermo il thread lazy e campiono a mano: lo snapshot cresce di uno
    auth.app.state.metrics.stop()
    n0 = len(auth.get("/api/metrics").json()["samples"])
    auth.app.state.metrics.sample_once()
    data = auth.get("/api/metrics").json()
    assert len(data["samples"]) == n0 + 1
    assert data["samples"][-1]["containers"]["igautopost-app-1"] == 1.5  # 1.50% grezzo


def test_api_apps_df_has_bytes(auth: TestClient) -> None:
    df = auth.get("/api/apps").json()["server"]["df"]
    assert df[0]["Name"] == "Images"
    assert df[0]["bytes"] == int(2.65 * 1e9)


def test_pwa_manifest_sw_offline_icons_public(client: TestClient) -> None:
    m = client.get("/manifest.webmanifest")
    assert m.status_code == 200
    data = m.json()
    assert data["name"] == "Kingwin Panel"
    assert data["display"] == "standalone"
    assert data["start_url"] == "/"
    assert len(data["icons"]) == 3
    assert any(i.get("purpose") == "maskable" for i in data["icons"])

    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert "javascript" in sw.headers["content-type"]
    assert "__ASSET_VERSION__" not in sw.text  # sostituito con l'hash reale
    assert "kingwin-panel-" in sw.text
    assert sw.headers["service-worker-allowed"] == "/"

    off = client.get("/offline")
    assert off.status_code == 200
    assert "offline" in off.text.lower()

    for icon in ("icon-192.png", "icon-512.png", "icon-maskable-512.png", "apple-touch-icon.png"):
        r = client.get(f"/static/icons/{icon}")
        assert r.status_code == 200, icon
        assert r.headers["content-type"] == "image/png"


def test_csp_allows_manifest_and_worker(client: TestClient) -> None:
    csp = client.get("/login").headers["content-security-policy"]
    assert "manifest-src 'self'" in csp
    assert "worker-src 'self'" in csp


def test_index_has_install_card_and_meta(auth: TestClient) -> None:
    page = auth.get("/").text
    assert 'id="install-card"' in page
    assert 'rel="manifest"' in page
    assert 'name="apple-mobile-web-app-capable"' in page
