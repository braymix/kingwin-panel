"""Parsing dell'output della CLI docker e costruzione della vista app."""

from __future__ import annotations

import json
from pathlib import Path

from app.docker import DockerClient, build_apps, parse_inspect, parse_stats_lines

IG_HOST = "igautopost.185-91-127-214.sslip.io"

INSPECT = [
    {
        "Id": "abc123",
        "Name": "/igautopost-app-1",
        "Config": {
            "Image": "ghcr.io/braymix/igautopost:sha-abc1234",
            "Labels": {
                "com.docker.compose.project": "igautopost",
                "com.docker.compose.service": "app",
                "traefik.http.routers.igautopost-app.rule": "Host(`" + IG_HOST + "`)",
            },
        },
        "State": {
            "Status": "running",
            "Health": {"Status": "healthy"},
            "StartedAt": "2026-12-14T13:00:00.5Z",
        },
    },
    {
        "Id": "def456",
        "Name": "/matrimonio-db-1",
        "Config": {
            "Image": "postgres:17-alpine",
            "Labels": {
                "com.docker.compose.project": "matrimonio",
                "com.docker.compose.service": "db",
            },
        },
        "State": {"Status": "exited", "StartedAt": "2026-12-10T08:00:00Z"},
    },
    {
        "Id": "ghi789",
        "Name": "/traefik",
        "Config": {"Image": "traefik:v3.7", "Labels": {"com.docker.compose.project": "platform"}},
        "State": {
            "Status": "running",
            "Health": {"Status": "healthy"},
            "StartedAt": "2026-12-04T10:00:00Z",
        },
    },
]


def test_parse_inspect_extracts_fields_and_host() -> None:
    cs = parse_inspect(INSPECT)
    assert [c.name for c in cs] == ["igautopost-app-1", "matrimonio-db-1", "traefik"]
    ig = cs[0]
    assert ig.project == "igautopost"
    assert ig.service == "app"
    assert ig.image == "ghcr.io/braymix/igautopost:sha-abc1234"
    assert ig.status == "running"
    assert ig.health == "healthy"
    assert ig.host == IG_HOST
    assert ig.started_at == "2026-12-14T13:00:00.5Z"
    assert cs[1].health is None
    assert cs[1].host is None
    assert cs[1].status == "exited"


def test_parse_stats_lines() -> None:
    row1 = (
        '{"Name":"igautopost-app-1","CPUPerc":"1.50%","MemPerc":"3.20%",'
        '"MemUsage":"120MiB/3.7GiB","NetIO":"1kB/2kB","BlockIO":"0B/0B","PIDs":"40"}'
    )
    row2 = (
        '{"Name":"traefik","CPUPerc":"0.10%","MemPerc":"0.50%",'
        '"MemUsage":"30MiB/3.7GiB","NetIO":"5kB/9kB","BlockIO":"1MB/2MB","PIDs":"12"}'
    )
    text = row1 + "\n" + row2 + "\n"
    stats = parse_stats_lines(text)
    assert stats["igautopost-app-1"]["cpu"] == "1.50%"
    assert stats["traefik"]["mem"] == "0.50%"
    assert stats["igautopost-app-1"]["mem_usage"] == "120MiB/3.7GiB"


class FakeDockerClient(DockerClient):
    """Risposte finte: niente CLI vera nei test."""

    def __init__(self, apps_dir: Path) -> None:
        super().__init__(apps_dir=apps_dir, deploy_script="/bin/true")
        self.calls: list[tuple[list[str], str | None]] = []

    def _run(self, args: list[str], cwd: str | None = None, timeout: int = 30) -> str:
        self.calls.append((args, cwd))
        if args[:1] == ["ps"]:
            return "abc123\ndef456\nghi789\n"
        if args[:1] == ["inspect"]:
            return json.dumps(INSPECT)
        if args[:1] == ["stats"]:
            return (
                '{"Name":"igautopost-app-1","CPUPerc":"1.50%","MemPerc":"3.20%",'
                '"MemUsage":"120MiB/3.7GiB","NetIO":"1kB/2kB","BlockIO":"0B/0B","PIDs":"40"}\n'
            )
        if args[:2] == ["system", "df"]:
            return '{"Name":"Images","TotalCount":22,"Size":"2.65GB"}\n'
        if args[:1] == ["info"]:
            return json.dumps(
                {
                    "ServerVersion": "27.5.1",
                    "Containers": 3,
                    "ContainersRunning": 2,
                    "Images": 22,
                    "NCPU": 4,
                    "MemTotal": 8 * 1024**3,
                }
            )
        if args[:1] == ["version"]:
            return json.dumps({"Server": {"Version": "27.5.1"}})
        if args[:1] == ["logs"]:
            return "2026-12-14T13:00:01Z log line di prova\n"
        return ""


def test_build_apps_groups_containers_and_dirs(apps_dir: Path) -> None:
    client = FakeDockerClient(apps_dir)
    server, apps, stats = build_apps(client)
    assert server["version"] == "27.5.1"
    assert server["running"] == 2
    assert server["containers"] == 3
    by_name = {a.name: a for a in apps}
    assert set(by_name) == {"igautopost", "pellewallet", "matrimonio", "platform"}
    ig = by_name["igautopost"]
    assert ig.deployable
    assert ig.tag == "sha-abc1234"
    assert ig.host == IG_HOST
    assert ig.status == "running"
    assert ig.containers[0].name == "igautopost-app-1"
    assert ig.containers[0].stats["cpu"] == "1.50%"
    assert stats["igautopost-app-1"]["cpu"] == "1.50%"
    assert by_name["pellewallet"].status == "empty"
    assert by_name["pellewallet"].tag == "latest"
    assert by_name["matrimonio"].status == "stopped"
    assert not by_name["platform"].deployable


def test_compose_runs_in_app_dir(apps_dir: Path) -> None:
    client = FakeDockerClient(apps_dir)
    client.compose("igautopost", "restart")
    args, cwd = client.calls[-1]
    assert args == ["compose", "restart"]
    assert cwd == str(apps_dir / "igautopost")


def test_redeploy_cmd_uses_deploy_script(apps_dir: Path) -> None:
    client = DockerClient(apps_dir=apps_dir, deploy_script="/srv/platform/bin/deploy-app.sh")
    args, cwd = client.redeploy_cmd("pellewallet", "sha-ff00ee1")
    assert args == ["/srv/platform/bin/deploy-app.sh", "pellewallet", "sha-ff00ee1"]
    assert cwd == str(apps_dir / "pellewallet")
