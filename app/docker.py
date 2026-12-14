"""Client Docker via CLI: dentro il container ci sono `docker` + il plugin compose
e il socket /var/run/docker.sock è montato (come Traefik, ma in rw).

Le app sono le directory di /srv/apps (salvo _template); i container si raggruppano
per progetto compose (label com.docker.compose.project).
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.metrics import parse_size

HOST_RE = re.compile(r"Host\(`([^`]+)`\)")
TAG_RE = re.compile(r"^(sha-[0-9a-f]{7}|latest)$")


@dataclass
class ContainerInfo:
    id: str
    name: str
    project: str
    service: str
    image: str
    status: str
    health: str | None
    started_at: str | None
    host: str | None
    stats: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "project": self.project,
            "service": self.service,
            "image": self.image,
            "status": self.status,
            "health": self.health,
            "started_at": self.started_at,
            "host": self.host,
            "stats": self.stats,
        }


@dataclass
class AppView:
    name: str
    deployable: bool
    tag: str | None
    host: str | None
    containers: list[ContainerInfo] = field(default_factory=list)

    @property
    def status(self) -> str:
        if not self.containers:
            return "empty"
        states = {c.status for c in self.containers}
        if states == {"running"}:
            return "running"
        if "running" not in states:
            return "stopped"
        return "mixed"

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "deployable": self.deployable,
            "tag": self.tag,
            "host": self.host,
            "status": self.status,
            "containers": [c.to_dict() for c in self.containers],
        }


def parse_inspect(items: list[dict[str, Any]]) -> list[ContainerInfo]:
    out: list[ContainerInfo] = []
    for it in items:
        labels = (it.get("Config") or {}).get("Labels") or {}
        host = None
        for v in labels.values():
            m = HOST_RE.search(str(v))
            if m:
                host = m.group(1)
                break
        state = it.get("State") or {}
        health = (state.get("Health") or {}).get("Status")
        out.append(
            ContainerInfo(
                id=it.get("Id", "")[:12],
                name=(it.get("Name") or "").lstrip("/"),
                project=str(labels.get("com.docker.compose.project", "")),
                service=str(labels.get("com.docker.compose.service", "")),
                image=str((it.get("Config") or {}).get("Image", "")),
                status=str(state.get("Status", "unknown")),
                health=health,
                started_at=state.get("StartedAt"),
                host=host,
            )
        )
    return out


def parse_stats_lines(text: str) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        d = json.loads(line)
        cpu = str(d.get("CPUPerc", "0%"))
        mem = str(d.get("MemPerc", "0%"))
        out[str(d.get("Name", ""))] = {
            "cpu": cpu,
            "cpu_pct": _pct(cpu),
            "mem": mem,
            "mem_pct": _pct(mem),
            "mem_usage": d.get("MemUsage", ""),
            "net": d.get("NetIO", ""),
            "block": d.get("BlockIO", ""),
        }
    return out


def _pct(v: str) -> float:
    try:
        return min(100.0, max(0.0, float(str(v).rstrip("%"))))
    except ValueError:
        return 0.0


def parse_df(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


class DockerClient:
    def __init__(
        self, apps_dir: str | Path, deploy_script: str, docker_bin: str = "docker"
    ) -> None:
        self.apps_dir = Path(apps_dir)
        self.deploy_script = deploy_script
        self.docker_bin = docker_bin

    def _run(self, args: list[str], cwd: str | None = None, timeout: int = 60) -> str:
        proc = subprocess.run(  # noqa: S603 - binario fisso, argomenti in lista, no shell
            [self.docker_bin, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=cwd,
        )
        if proc.returncode != 0:
            err = proc.stderr.strip() or proc.stdout.strip()
            raise RuntimeError(f"docker {' '.join(args)}: {err}")
        return proc.stdout

    def containers(self) -> list[ContainerInfo]:
        ids = self._run(["ps", "-aq"]).split()
        if not ids:
            return []
        return parse_inspect(json.loads(self._run(["inspect", *ids])))

    def stats(self) -> dict[str, dict[str, Any]]:
        try:
            out = self._run(["stats", "--no-stream", "--format", "{{json .}}"], timeout=30)
            return parse_stats_lines(out)
        except (RuntimeError, subprocess.TimeoutExpired):
            return {}

    def system_df(self) -> list[dict[str, Any]]:
        try:
            return parse_df(self._run(["system", "df", "--format", "{{json .}}"]))
        except (RuntimeError, subprocess.TimeoutExpired):
            return []

    def info(self) -> dict[str, Any]:
        try:
            return json.loads(self._run(["info", "--format", "{{json .}}"], timeout=30))
        except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError):
            return {}

    def logs(self, container: str, tail: int) -> str:
        return self._run(["logs", "--tail", str(tail), "--timestamps", container], timeout=30)

    def compose(self, app: str, *args: str) -> str:
        app_dir = self.apps_dir / app
        if not app_dir.is_dir():
            raise RuntimeError(f"app sconosciuta: {app}")
        return self._run(["compose", *args], cwd=str(app_dir), timeout=120)

    def redeploy_cmd(self, app: str, tag: str) -> tuple[list[str], str]:
        return [self.deploy_script, app, tag], str(self.apps_dir / app)

    def healthy(self) -> bool:
        try:
            self._run(["version", "--format", "{{json .Server.Version}}"], timeout=10)
            return True
        except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError):
            return False

    def deployable_apps(self) -> list[str]:
        if not self.apps_dir.is_dir():
            return []
        return sorted(
            p.name for p in self.apps_dir.iterdir() if p.is_dir() and p.name != "_template"
        )

    def tag_of(self, app: str) -> str | None:
        env = self.apps_dir / app / ".env"
        if not env.is_file():
            return None
        for line in env.read_text().splitlines():
            if line.startswith("IMAGE_TAG="):
                return line.split("=", 1)[1].strip()
        return None

    def host_of_env(self, app: str) -> str | None:
        env = self.apps_dir / app / ".env"
        if not env.is_file():
            return None
        for line in env.read_text().splitlines():
            if line.startswith(("PANEL_APP_HOST=", "APP_HOST=")):
                return line.split("=", 1)[1].strip()
        return None


def build_apps(
    client: DockerClient,
) -> tuple[dict[str, Any], list[AppView], dict[str, dict[str, Any]]]:
    """Stato del server + lista app con container e stats."""
    containers = client.containers()
    stats = client.stats()
    info = client.info()
    df = client.system_df()
    server = {
        "version": info.get("ServerVersion"),
        "containers": info.get("Containers"),
        "running": info.get("ContainersRunning"),
        "images": info.get("Images"),
        "df": [{**d, "bytes": parse_size(str(d.get("Size", "")))} for d in df],
    }
    apps: dict[str, AppView] = {}
    for name in client.deployable_apps():
        apps[name] = AppView(name=name, deployable=True, tag=client.tag_of(name), host=None)
    for c in containers:
        key = c.project or c.name
        av = apps.setdefault(key, AppView(name=key, deployable=False, tag=None, host=None))
        c.stats = stats.get(c.name, {})
        av.containers.append(c)
        # l'host reale è quello instradato da Traefik (label sul container)
        if c.host and not av.host:
            av.host = c.host
    for name in client.deployable_apps():
        if not apps[name].host:
            apps[name].host = client.host_of_env(name)
    return server, sorted(apps.values(), key=lambda a: (not a.deployable, a.name)), stats
