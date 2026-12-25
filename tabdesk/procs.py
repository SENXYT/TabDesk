"""Prozesse eines Programms finden, messen und beenden.

Jedes Programm bekommt die Umgebungsvariable TABDESK_RUN. Alle Unterprozesse
erben sie, auch solche, die sich von ihrem Elternprozess lösen.
"""

from __future__ import annotations

import os
import signal
import threading
import time

import psutil

MARK = "TABDESK_RUN"
# 100 % heißt: alle Kerne voll ausgelastet.
CORES = os.cpu_count() or 1


def by_run() -> dict[str, list[psutil.Process]]:
    """Alle laufenden Prozesse, sortiert nach Programm."""
    found: dict[str, dict[int, psutil.Process]] = {}
    parents: dict[int, list[int]] = {}
    every: dict[int, psutil.Process] = {}
    for pid in psutil.pids():
        try:
            proc = psutil.Process(pid)
            if proc.status() == psutil.STATUS_ZOMBIE:
                continue
            every[pid] = proc
            parents.setdefault(proc.ppid(), []).append(pid)
            run = proc.environ().get(MARK)
            if run:
                found.setdefault(run, {})[pid] = proc
        except (psutil.Error, OSError):
            continue
    # Kinder, die ihre Umgebung gelöscht haben, über den Elternprozess finden.
    for members in found.values():
        stack = list(members)
        while stack:
            for child in parents.get(stack.pop(), ()):
                if child not in members and child in every:
                    members[child] = every[child]
                    stack.append(child)
    return {run: list(members.values()) for run, members in found.items()}


def signal_all(run_id: str, sig: int) -> int:
    members = by_run().get(run_id, [])
    for proc in members:
        try:
            proc.send_signal(sig)
        except (psutil.Error, OSError):
            pass
    return len(members)


def stop(run_id: str, first: int = signal.SIGTERM, patience: float = 3) -> bool:
    """Bittet erst freundlich, beendet dann hart. True, wenn nichts übrig ist."""
    if not signal_all(run_id, first):
        return True
    deadline = time.monotonic() + patience
    while time.monotonic() < deadline:
        time.sleep(0.1)
        if not by_run().get(run_id):
            return True
    for _ in range(20):
        if not signal_all(run_id, signal.SIGKILL):
            return True
        time.sleep(0.1)
    return False


class Meter:
    """CPU und RAM pro Programm. Was Android sperrt, bleibt None."""

    def __init__(self) -> None:
        self._last: dict[int, tuple[float, float]] = {}
        self._cache: tuple[float, dict] = (0.0, {})
        self._lock = threading.Lock()

    def sample(self) -> dict[str, dict]:
        with self._lock:
            now = time.monotonic()
            if now - self._cache[0] < 1.5:
                return self._cache[1]
            seen: dict[int, tuple[float, float]] = {}
            result = {}
            for run, members in by_run().items():
                cpu: float | None = None
                fresh = False
                ram: int | None = None
                for proc in members:
                    try:
                        ram = (ram or 0) + proc.memory_info().rss
                    except (psutil.Error, OSError):
                        pass
                    try:
                        times = proc.cpu_times()
                        used = times.user + times.system
                    except (psutil.Error, OSError):
                        continue
                    seen[proc.pid] = (now, used)
                    fresh = True
                    if proc.pid in self._last:
                        before, old = self._last[proc.pid]
                        cpu = (cpu or 0) + max(0.0, used - old) / (now - before) * 100
                result[run] = {"cpu": None if cpu is None else round(min(100, cpu / CORES), 1), "measuring": cpu is None and fresh, "ram": ram, "count": len(members)}
            self._last = seen
            self._cache = (now, result)
            return result


def system() -> dict:
    """Werte des ganzen Tablets. None heißt „nicht verfügbar“."""
    try:
        memory = psutil.virtual_memory()
        ram = {"total": memory.total, "available": memory.available} if memory.total else None
    except Exception:  # Android sperrt je nach Version verschiedene Dateien
        ram = None
    try:
        # Ohne lesbares /proc/stat liefert psutil sonst Fantasiewerte.
        with open("/proc/stat", "rb") as handle:
            handle.read(1)
        cpu = psutil.cpu_percent(interval=0.2)
    except Exception:
        cpu = None
    return {"ram": ram, "cpu": cpu}
