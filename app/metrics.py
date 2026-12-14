"""Campionamento periodico di `docker stats` in serie temporale (ring buffer in memoria).

Un thread daemon campiona ogni `interval_s` e tiene gli ultimi `max_samples` campioni
(default 720 = 60 min a 5 s). L'endpoint /api/metrics li espone ai grafici del pannello.
"""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from typing import Any, Protocol

_SIZE_RE = re.compile(r"([\d.]+)\s*([KMGT]?I?B?)", re.IGNORECASE)
_UNITS = {
    "": 1,
    "B": 1,
    "K": 1e3,
    "KB": 1e3,
    "KIB": 1024,
    "M": 1e6,
    "MB": 1e6,
    "MIB": 1024**2,
    "G": 1e9,
    "GB": 1e9,
    "GIB": 1024**3,
    "T": 1e12,
    "TB": 1e12,
    "TIB": 1024**4,
}
_MEM_USED_RE = re.compile(r"([\d.]+)\s*([KMGT]?I?B?)\s*/", re.IGNORECASE)


def parse_size(text: str) -> int:
    """ "2.65GB" -> byte (unità decimali docker; KiB/MiB/GiB in base 2)."""
    m = _SIZE_RE.search(text.strip())
    if not m:
        return 0
    try:
        val = float(m.group(1))
    except ValueError:
        return 0
    return int(val * _UNITS.get(m.group(2).upper(), 1))


def parse_mem_usage(text: str) -> int:
    """ "150MiB / 3.7GiB" -> byte usati (la parte prima della /)."""
    m = _MEM_USED_RE.search(text)
    if not m:
        return 0
    try:
        val = float(m.group(1))
    except ValueError:
        return 0
    return int(val * _UNITS.get(m.group(2).upper(), 1))


class StatsSource(Protocol):
    def stats(self) -> dict[str, dict[str, Any]]: ...

    def info(self) -> dict[str, Any]: ...


class MetricsSampler:
    def __init__(self, source: StatsSource, interval_s: float = 5, max_samples: int = 720) -> None:
        self.source = source
        self.interval_s = interval_s
        self.samples: deque[dict[str, Any]] = deque(maxlen=max_samples)
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._ncores = 1
        self._mem_total = 0
        try:
            info = source.info()
        except Exception:
            info = {}  # docker non raggiungibile all'avvio: si riprova a ogni campionamento
        self._ncores = max(1, int(info.get("NCPU") or 1))
        self._mem_total = int(info.get("MemTotal") or 0)

    def sample_once(self) -> dict[str, Any] | None:
        """Un campione: cpu% server (somma container / n. core, max 100), mem% e per-container."""
        try:
            stats = self.source.stats()
        except Exception:
            return None  # docker giu: il buco nella serie si vede dal salto temporale
        cpu_sum = 0.0
        mem_used = 0
        containers: dict[str, float] = {}
        for name, s in stats.items():
            cpu = float(s.get("cpu_pct") or 0.0)
            cpu_sum += cpu
            containers[name] = round(cpu, 2)
            mem_used += parse_mem_usage(str(s.get("mem_usage") or ""))
        cpu = min(100.0, cpu_sum / self._ncores)
        mem = (mem_used / self._mem_total * 100) if self._mem_total else 0.0
        sample = {
            "t": time.time(),
            "cpu": round(cpu, 2),
            "mem": round(mem, 2),
            "containers": containers,
        }
        with self._lock:
            self.samples.append(sample)
        return sample

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self.samples)

    def ensure_started(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop() -> None:
            while not self._stop.is_set():
                self.sample_once()
                self._stop.wait(self.interval_s)

        self._thread = threading.Thread(target=loop, daemon=True, name="metrics-sampler")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
