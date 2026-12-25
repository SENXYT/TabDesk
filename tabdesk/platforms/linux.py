"""Normales Linux: für Entwicklung und Tests."""

from __future__ import annotations

import os
import webbrowser
from pathlib import Path

from .base import Platform


class LinuxPlatform(Platform):
    name = "linux"

    def files_root(self) -> Path:
        return Path(os.environ.get("TABDESK_FILES") or Path.home() / "TabDesk-Dateien")

    def state_dir(self) -> Path:
        return Path(os.environ.get("TABDESK_STATE") or Path.home() / ".tabdesk")

    def open_url(self, url: str) -> bool:
        if os.environ.get("TABDESK_NO_BROWSER"):
            return False
        return webbrowser.open(url)
