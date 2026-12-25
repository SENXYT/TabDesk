"""Termux auf Android. Nur hier stehen Termux-Befehle und Android-Pfade."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .base import Platform, check

DEFAULT_PREFIX = "/data/data/com.termux/files/usr"
DEFAULT_HOME = "/data/data/com.termux/files/home"
X11 = "com.termux.x11"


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

    # --- Linux-Desktop: Termux:X11 ---------------------------------------

    def x11_socket(self) -> Path:
        return self.prefix / f"tmp/.X11-unix/X{self.display}"

    def x11_app(self) -> bool | None:
        result = self._run("/system/bin/sh", "-c", f"/system/bin/pm path {X11}")
        if result is None:
            return None
        if result.stdout.startswith("package:"):
            return True
        # Unbekanntes Paket: keine Ausgabe, auch keine Fehlermeldung.
        return False if not result.stdout.strip() and not result.stderr.strip() else None

    def x11_apk(self) -> str:
        # Die Variante „sharedUid“ wird im Hintergrund nicht gebremst, passt aber nur zu Termux von GitHub.
        source = os.environ.get("TERMUX_APP__APK_RELEASE") or os.environ.get("TERMUX_APK_RELEASE") or ""
        kind = "sharedUid" if source.upper() == "GITHUB" else "default"
        return f"https://github.com/termux/termux-x11/releases/download/nightly/termux-x11-{kind}-release.apk"

    def has_x11_server(self) -> bool:
        return (self.prefix / "bin/termux-x11").exists()

    def x11_install(self) -> list[tuple[str, list[str]]]:
        if self.has_x11_server():
            return []
        options = ["-y", "-o", "Dpkg::Options::=--force-confold"]
        return [("Termux-Paketquelle für Fenster einschalten", ["pkg", "install", *options, "x11-repo"]),
                ("Anzeige für Termux installieren", ["pkg", "install", *options, "termux-x11-nightly"])]

    def x11_server(self) -> list[str]:
        return ["env", f"TMPDIR={self.prefix / 'tmp'}", str(self.prefix / "bin/termux-x11"), f":{self.display}"]

    def x11_preferences(self, scale: int, first: bool) -> bool:
        wanted = ["displayResolutionMode:scaled", f"displayScale:{scale}"]
        if first:  # später gehören diese Einstellungen dem Nutzer
            wanted += ["touchMode:2", "fullscreen:true", "showAdditionalKbd:false"]
        result = self._run(str(self.prefix / "bin/termux-x11-preference"), *wanted, timeout=15)
        return result is not None and result.returncode == 0

    def show_x11(self) -> bool:
        am = shutil.which("am") or "/system/bin/am"
        result = self._run(am, "start", "--user", "0", "-n", f"{X11}/{X11}.MainActivity", timeout=15)
        return result is not None and result.returncode == 0 and "Error" not in result.stdout + result.stderr

    def x11_hide(self) -> list[str]:
        # Schließt nur die Ansicht. X-Server und Programme laufen weiter, Android zeigt wieder die App davor.
        am = shutil.which("am") or "/system/bin/am"
        return [am, "broadcast", "--user", "0", "-a", f"{X11}.ACTION_STOP", "-p", X11]

    def checks(self) -> list[dict]:
        return [*super().checks(), self._check_phantom(), self._check_widget(), self._check_desktop()]

    def _check_desktop(self) -> dict:
        title, hint = "Linux-Desktop", "Nur nötig für Programme mit eigenem Fenster. Öffne „Linux-Desktop“ auf dem Schreibtisch."
        app = self.x11_app()
        if app is None:
            return check("desktop", title, None, "Nicht verfügbar: Android verrät nicht, ob Termux:X11 installiert ist.", hint)
        if app and self.has_x11_server() and self.debian_has("xfce4-session"):
            return check("desktop", title, True, "Termux:X11 und XFCE sind eingerichtet.")
        return check("desktop", title, None, "Noch nicht eingerichtet.", hint)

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
