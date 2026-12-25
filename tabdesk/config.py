"""Pfade, Ordnernamen und gespeicherte Einstellungen."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path

from .platforms import Platform

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
WEB_DIR = Path(__file__).resolve().parent.parent / "web"

# Reihenfolge = Reihenfolge in der Seitenleiste
STANDARD_FOLDERS = ["Downloads", "Dokumente", "Bilder", "Videos", "Musik", "Ergebnisse"]
TRASH_NAME = ".Papierkorb"

DEFAULT_SETTINGS = {"theme": "auto", "view": "grid", "sort": "name", "desc": False, "scale": 1, "wall": "lagune", "desktop": "normal", "display": "sicher", "sound": "an"}
_ALLOWED = {
    "theme": ("auto", "light", "dark"),
    "view": ("grid", "list"),
    "sort": ("name", "mtime", "size", "type"),
    "desc": (True, False),
    "wall": ("lagune", "abendrot", "nordlicht", "graphit"),
    "desktop": ("klein", "normal", "gross"),
    "display": ("sicher", "schnell"),
    "sound": ("an", "anders", "aus"),
    "scale": (0.9, 1, 1.15, 1.3),
}


def port() -> int:
    try:
        value = int(os.environ.get("TABDESK_PORT", DEFAULT_PORT))
    except ValueError:
        return DEFAULT_PORT
    return value if 1024 <= value <= 65535 else DEFAULT_PORT


def write_private(path: Path, data: str) -> None:
    """Schreibt eine Datei vollständig oder gar nicht, lesbar nur für uns."""
    tmp = path.with_name(path.name + ".neu")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(data)
    os.replace(tmp, path)


@dataclass
class Settings:
    path: Path
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def load(self) -> dict:
        try:
            saved = json.loads(self.path.read_text("utf-8"))
        except (OSError, ValueError):
            saved = {}
        return {**DEFAULT_SETTINGS, **self._valid(saved)}

    def update(self, changes: dict) -> dict:
        with self._lock:
            data = {**self.load(), **self._valid(changes)}
            write_private(self.path, json.dumps(data))
            return data

    @staticmethod
    def _valid(data) -> dict:
        if not isinstance(data, dict):
            return {}
        return {k: v for k, v in data.items() if k in _ALLOWED and not isinstance(v, (list, dict)) and v in _ALLOWED[k]}


def prepare(platform: Platform) -> tuple[Path, Path]:
    """Legt fehlende Ordner an. Darf beliebig oft laufen."""
    state = platform.state_dir()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    root = platform.files_root()
    for name in STANDARD_FOLDERS:
        (root / name).mkdir(parents=True, exist_ok=True)
    return root, state
