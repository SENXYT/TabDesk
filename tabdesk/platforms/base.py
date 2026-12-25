"""Gemeinsame Schnittstelle für Termux und normales Linux."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

# Unter diesem Pfad sehen Programme in Debian den TabDesk-Ordner.
GUEST_FILES = "/TabDesk"
CONTAINER = "debian"
# Hier liegen installierte Programme innerhalb von Debian.
GUEST_PROGRAMS = "/root/tabdesk-programme"


class Platform:
    name = "base"
    can_open_external = False

    def files_root(self) -> Path:
        """Ordner mit den Dateien des Nutzers."""
        raise NotImplementedError

    def state_dir(self) -> Path:
        """Privater Ordner für Token, Einstellungen, Logs und Vorschaubilder."""
        raise NotImplementedError

    def open_url(self, url: str) -> bool:
        raise NotImplementedError

    def open_external(self, path: Path) -> None:
        raise NotImplementedError

    def keep_awake(self, on: bool) -> None:
        """Verhindert, dass Android den Server schlafen legt."""

    # --- Debian -----------------------------------------------------------

    def container_rootfs(self) -> Path | None:
        """Ordner der Debian-Installation, falls vorhanden."""
        base = self.proot_runtime_dir()
        for candidate in (
            base / "containers" / CONTAINER / "rootfs",
            base / "installed-rootfs" / CONTAINER,
        ):
            if (candidate / "etc").is_dir():
                return candidate
        return None

    def proot_runtime_dir(self) -> Path:
        data = os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share"
        return Path(data) / "proot-distro"

    def login_flags(self) -> list[str]:
        return []

    def debian_command(self, argv: list[str], cwd: str = GUEST_FILES, env: dict[str, str] | None = None) -> list[str]:
        """Befehl als Liste, nie als Shell-Text: Dateinamen können so nichts ausführen."""
        if not argv or argv[0].startswith("-"):
            raise ValueError("ungültiger Programmname")
        cmd = ["proot-distro", "login", CONTAINER, *self.login_flags()]
        cmd += ["--bind", f"{self.files_root()}:{GUEST_FILES}", "--work-dir", cwd]
        for key, value in (env or {}).items():
            cmd += ["--env", f"{key}={value}"]
        return [*cmd, "--", *argv]

    def programs_dir(self) -> Path | None:
        """Derselbe Ordner wie GUEST_PROGRAMS, von Termux aus gesehen."""
        rootfs = self.container_rootfs()
        return rootfs / GUEST_PROGRAMS.lstrip("/") if rootfs else None

    guest_programs = GUEST_PROGRAMS
    guest_files = GUEST_FILES

    def arch(self) -> str:
        return os.uname().machine

    def guest_python(self) -> str:
        """Python-Version in Debian, z. B. „3.13“. Leer, wenn unbekannt."""
        rootfs = self.container_rootfs()
        found = []
        for folder in ("usr/local/bin", "usr/bin"):
            for file in (rootfs / folder).glob("python3.*") if rootfs else ():
                if (match := re.fullmatch(r"python3\.(\d+)", file.name)):
                    found.append(int(match[1]))
            if found:
                break
        return f"3.{max(found)}" if found else ""

    def run_debian(self, argv: list[str], timeout: float = 60, **kw) -> subprocess.CompletedProcess:
        return subprocess.run(
            self.debian_command(argv, **kw), capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL
        )

    # --- Systemprüfung ----------------------------------------------------

    def checks(self) -> list[dict]:
        """Prüfungen für die Seite „Systemcheck“. ok=None heißt „nicht verfügbar“."""
        return [self._check_storage(), self._check_debian()]

    def _check_storage(self) -> dict:
        root = self.files_root()
        probe = root / ".tabdesk-test"
        try:
            probe.write_bytes(b"ok")
            probe.unlink()
            free = shutil.disk_usage(root).free
        except OSError as exc:
            return check("storage", "Speicherzugriff", False, f"Kein Zugriff auf {root} ({exc.strerror}).",
                         "Tippe in Termux: termux-setup-storage und erlaube den Zugriff.")
        if free < 2 * 1024**3:
            return check("storage", "Speicherzugriff", False, "Weniger als 2 GB frei.",
                         "Lösche große Dateien oder leere den Papierkorb.")
        return check("storage", "Speicherzugriff", True, f"{free / 1024**3:.0f} GB frei.")

    def _check_debian(self) -> dict:
        if not shutil.which("proot-distro"):
            return check("debian", "Debian", False, "proot-distro ist nicht installiert.",
                         "Starte install.sh noch einmal.")
        if not self.container_rootfs():
            return check("debian", "Debian", False, "Debian ist noch nicht eingerichtet.",
                         "Starte install.sh noch einmal.")
        try:
            result = self.run_debian(["test", "-d", f"{GUEST_FILES}/Downloads"], timeout=40)
        except (OSError, subprocess.TimeoutExpired):
            return check("debian", "Debian", False, "Debian antwortet nicht.",
                         "Starte das Tablet neu und prüfe die Einstellung für untergeordnete Prozesse.")
        if result.returncode:
            return check("debian", "Debian", False, "Debian sieht deinen TabDesk-Ordner nicht.",
                         "Starte install.sh noch einmal.")
        return check("debian", "Debian", True, "Läuft und sieht deinen TabDesk-Ordner.")


def check(id: str, title: str, ok: bool | None, detail: str, hint: str = "") -> dict:
    return {"id": id, "title": title, "ok": ok, "detail": detail, "hint": hint}
