"""Termux auf Android. Nur hier stehen Termux-Befehle und Android-Pfade."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from .base import Platform, check

DEFAULT_PREFIX = "/data/data/com.termux/files/usr"
DEFAULT_HOME = "/data/data/com.termux/files/home"


class TermuxPlatform(Platform):
    name = "termux"
    can_open_external = True

    def __init__(self) -> None:
        self.prefix = Path(os.environ.get("PREFIX") or DEFAULT_PREFIX)
        self.home = Path(os.environ.get("HOME") or DEFAULT_HOME)

    @staticmethod
    def is_current() -> bool:
        return "TERMUX_VERSION" in os.environ or "com.termux" in os.environ.get("PREFIX", "")

    def files_root(self) -> Path:
        return Path(os.environ.get("TABDESK_FILES") or "/storage/emulated/0/TabDesk")

    def state_dir(self) -> Path:
        return Path(os.environ.get("TABDESK_STATE") or self.home / ".tabdesk")

    def proot_runtime_dir(self) -> Path:
        return self.prefix / "var/lib/proot-distro"

    def login_flags(self) -> list[str]:
        # --isolated blendet den übrigen Tablet-Speicher und das Termux-Home aus.
        # Das verhindert Versehen, ist aber KEINE Sandbox.
        return ["--isolated"]

    def _run(self, *argv: str, timeout: float = 10) -> subprocess.CompletedProcess | None:
        try:
            return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            return None

    def open_url(self, url: str) -> bool:
        result = self._run(str(self.prefix / "bin/termux-open-url"), url)
        return result is not None and result.returncode == 0

    def open_external(self, path: Path) -> None:
        result = self._run(str(self.prefix / "bin/termux-open"), "--chooser", str(path))
        if result is None or result.returncode:
            raise OSError("termux-open fehlgeschlagen")

    def keep_awake(self, on: bool) -> None:
        # Der Wake-Lock hält auch den Termux-Dienst am Leben, wenn kein Terminal offen ist.
        self._run(str(self.prefix / "bin" / ("termux-wake-lock" if on else "termux-wake-unlock")))

    def checks(self) -> list[dict]:
        return [*super().checks(), self._check_phantom(), self._check_widget()]

    def _check_phantom(self) -> dict:
        title = "Untergeordnete Prozesse"
        hint = "Entwickleroptionen → „Beschränkungen für untergeordnete Prozesse deaktivieren“ einschalten."
        result = self._run("/system/bin/settings", "get", "global", "settings_enable_monitor_phantom_procs")
        value = result.stdout.strip() if result and result.returncode == 0 else ""
        if value in ("false", "0"):
            return check("phantom", title, True, "Android beendet keine Programme von TabDesk.")
        if value in ("true", "1"):
            return check("phantom", title, False, "Android kann Programme plötzlich beenden (signal 9).", hint)
        return check("phantom", title, None, "Nicht verfügbar: Android verrät diese Einstellung nicht.",
                     "Bitte selbst nachsehen: " + hint)

    def _check_widget(self) -> dict:
        if (self.home / ".shortcuts/tasks/TabDesk").is_file():
            return check("widget", "Startknopf", True, "Das Startskript für Termux:Widget ist angelegt.")
        return check("widget", "Startknopf", False, "Das Startskript fehlt.", "Starte install.sh noch einmal.")
