"""Sampler di metriche: aggregazione docker stats in serie temporale (ring buffer)."""

from __future__ import annotations

import time

from app.metrics import MetricsSampler, parse_mem_usage, parse_size


def test_parse_size_to_bytes() -> None:
    assert parse_size("2.65GB") == int(2.65 * 1e9)
    assert parse_size("239.4MB") == int(239.4 * 1e6)
    assert parse_size("512B") == 512
    assert parse_size("1.5KiB") == 1536
    assert parse_size("") == 0
    assert parse_size("abc") == 0


def test_parse_mem_usage_used_bytes() -> None:
    assert parse_mem_usage("150MiB / 3.7GiB") == 150 * 1024 * 1024
    assert parse_mem_usage("120MiB/3.7GiB") == 120 * 1024 * 1024
    assert parse_mem_usage("") == 0


class FakeStatsClient:
    def stats(self) -> dict:
        return {
            "igautopost-app-1": {
                "cpu": "50.00%",
                "cpu_pct": 50.0,
                "mem": "10.00%",
                "mem_pct": 10.0,
                "mem_usage": "1GiB / 8GiB",
            },
            "traefik": {
                "cpu": "10.00%",
                "cpu_pct": 10.0,
                "mem": "2.00%",
                "mem_pct": 2.0,
                "mem_usage": "100MiB / 8GiB",
            },
        }

    def info(self) -> dict:
        return {"NCPU": 4, "MemTotal": 8 * 1024**3}


def test_sample_once_aggregates_cpu_mem_per_container() -> None:
    s = MetricsSampler(FakeStatsClient(), interval_s=5, max_samples=10)  # type: ignore[arg-type]
    sample = s.sample_once()
    # cpu: (50+10)/4 core = 15% del server
    assert sample["cpu"] == 15.0
    # mem: (1GiB + 100MiB) / 8GiB ≈ 14.06%
    assert abs(sample["mem"] - ((1024 + 100) * 1024 * 1024) / (8 * 1024**3) * 100) < 0.01
    assert sample["containers"]["igautopost-app-1"] == 50.0
    assert sample["containers"]["traefik"] == 10.0
    assert "t" in sample
    assert isinstance(sample["t"], float)
    assert s.snapshot() == [sample]


def test_sample_caps_cpu_at_100_and_handles_errors() -> None:
    class Full(FakeStatsClient):
        def stats(self) -> dict:
            return {"a": {"cpu": "400.00%", "cpu_pct": 400.0, "mem_usage": "0B / 8GiB"}}

    s = MetricsSampler(Full(), interval_s=5, max_samples=10)  # type: ignore[arg-type]
    assert s.sample_once()["cpu"] == 100.0

    class Down:
        def stats(self) -> dict:
            raise RuntimeError("docker giu")

        def info(self) -> dict:
            return {"NCPU": 4, "MemTotal": 8 * 1024**3}

    s2 = MetricsSampler(Down(), interval_s=5, max_samples=10)  # type: ignore[arg-type]
    assert s2.sample_once() is None
    assert s2.snapshot() == []


def test_ring_buffer_trims_old_samples() -> None:
    s = MetricsSampler(FakeStatsClient(), interval_s=5, max_samples=3)  # type: ignore[arg-type]
    for _ in range(5):
        s.sample_once()
        time.sleep(0.001)
    snap = s.snapshot()
    assert len(snap) == 3
    assert snap[-1]["t"] >= snap[0]["t"]
