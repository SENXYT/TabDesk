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
# In diesem Ordner liegt in Debian der Anschluss für den Ton.
GUEST_SOUND = "/tmp/tabdesk-ton"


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

    def debian_command(self, argv: list[str], cwd: str = GUEST_FILES, env: dict[str, str] | None = None, mode: str = "") -> list[str]:
        """Befehl als Liste, nie als Shell-Text: Dateinamen können so nichts ausführen."""
        if not argv or argv[0].startswith("-"):
            raise ValueError("ungültiger Programmname")
        host_env, flags = self.start_mode(mode or self.x11_mode) if (env or {}).get("DISPLAY") else ([], [])
        cmd = [*(["env", *host_env] if host_env else []), "proot-distro", "login", CONTAINER, *self.login_flags(), *flags]
        cmd += ["--bind", f"{self.files_root()}:{GUEST_FILES}", "--work-dir", cwd]
        if (env or {}).get("DISPLAY"):
            folder = self.x11_socket().parent
            folder.mkdir(parents=True, exist_ok=True)
            cmd += ["--bind", f"{folder}:/tmp/.X11-unix"]
        if (env or {}).get("PULSE_SERVER"):
            folder = self.sound_socket().parent
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            cmd += ["--bind", f"{folder}:{GUEST_SOUND}"]
        for key, value in (env or {}).items():
            cmd += ["--env", f"{key}={value}"]
        return [*cmd, "--", *argv]

    def programs_dir(self) -> Path | None:
        """Derselbe Ordner wie GUEST_PROGRAMS, von Termux aus gesehen."""
        rootfs = self.container_rootfs()
        return rootfs / GUEST_PROGRAMS.lstrip("/") if rootfs else None

    guest_programs = GUEST_PROGRAMS
    guest_files = GUEST_FILES

    guest_home = "/root"

    def debian_home(self) -> Path | None:
        rootfs = self.container_rootfs()
        return rootfs / "root" if rootfs else None

    def debian_has(self, *programs: str) -> bool:
        rootfs = self.container_rootfs()
        return bool(rootfs) and all(any((rootfs / d / p).is_symlink() or (rootfs / d / p).exists() for d in ("usr/bin", "usr/local/bin")) for p in programs)

    def debian_version(self) -> str:
        rootfs = self.container_rootfs()
        try:
            return (rootfs / "etc/debian_version").read_text("utf-8").strip() if rootfs else "nicht verfügbar"
        except OSError:
            return "nicht verfügbar"

    def debian_german(self) -> bool:
        rootfs = self.container_rootfs()
        return bool(rootfs) and any((rootfs / "usr/lib/locale" / n).exists() for n in ("locale-archive", "de_DE.utf8"))

    # --- Linux-Desktop: X-Server und seine Anzeige ---------------------------

    # Eigene Nummer, damit ein selbst gestarteter Desktop (:0, :1) nicht stört.
    display = 7

    # Startart, die auf diesem Gerät zuletzt geklappt hat. Sie gilt auch für die Programme im Desktop.
    x11_mode = "normal"

    def start_mode(self, mode: str) -> tuple[list[str], list[str]]:
        """Umgebung und Schalter für proot-distro bei dieser Startart: normal, einfach oder vorsichtig."""
        return [], []

    def x11_socket(self) -> Path:
        return Path(f"/tmp/.X11-unix/X{self.display}")

    def x11_env(self) -> dict[str, str]:
        return {"DISPLAY": f":{self.display}"}

    def x11_app(self) -> bool | None:
        """Ist die Anzeige-App installiert? None, wenn sich das nicht feststellen lässt."""
        return None

    def x11_apk(self) -> str:
        """Adresse der passenden Anzeige-App. Leer, wenn keine nötig ist."""
        return ""

    def has_x11_server(self) -> bool:
        return bool(shutil.which("Xvfb"))

    def x11_install(self) -> list[tuple[str, list[str]]]:
        return []

    def x11_server(self, fast: bool = False) -> list[str]:
        """fast: schnellere Anzeige, die auf manchen Tablets schwarz bleibt."""
        return ["Xvfb", f":{self.display}", "-screen", "0", "1555x973x24", "-nolisten", "tcp", "-noreset"]

    # --- Windows-Programme: Wine mit Übersetzern (Hangover) ----------------------

    def wine_home(self) -> Path | None:
        """Ordner von Wine mit bin/ und lib/. None, wenn es nicht installiert ist."""
        return None

    def wine_possible(self) -> bool:
        """Gibt es Wine für dieses Gerät?"""
        return False

    def wine_env(self) -> dict[str, str]:
        """Was Wine auf diesem Gerät zusätzlich braucht. PULSE_SERVER kommt nur dazu, wenn Ton gewünscht ist."""
        return {}

    def wine_language(self, library: Path) -> str:
        """Umgebungswert für LD_PRELOAD, damit Wine Deutsch erkennt. Leer, wenn das hier nicht nötig oder nicht möglich ist."""
        return ""

    def wine_install(self) -> list[tuple[str, list[str]]]:
        return []

    def wine_remove(self) -> list[str]:
        return []

    # --- Ton -------------------------------------------------------------------

    def sound_socket(self) -> Path:
        """Nur über diese Datei ist der Ton erreichbar, nicht über das Netz: Andere Apps kommen so nicht heran."""
        return self.state_dir() / "ton/native"

    def sound_env(self) -> dict[str, str]:
        return {"PULSE_SERVER": f"unix:{self.sound_socket()}"}

    def has_sound_server(self) -> bool:
        return bool(shutil.which("pulseaudio"))

    def sound_player(self) -> str:
        """Programm, das eine WAV-Datei ohne Debian abspielt."""
        return shutil.which("paplay") or "paplay"

    def sound_servers(self) -> list[tuple[str, list[str]]]:
        """Mögliche Ausgabewege als (Name, Befehl), der beste zuerst."""
        return [("Testausgabe", self._pulse(["module-null-sink"]))]

    def _pulse(self, sink: list[str]) -> list[str]:
        folder = self.sound_socket().parent
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Bewusst ohne „module-suspend-on-idle“: Aus dieser Pause wacht die Ausgabe auf Android oft nicht mehr auf,
        # und jedes Programm, das danach Ton abspielt, hängt.
        return ["pulseaudio", "-n", "--daemonize=no", "--use-pid-file=no", "--exit-idle-time=-1", "--disable-shm=yes", "--log-level=notice",
                "-L", " ".join(sink), "-L", f"module-native-protocol-unix auth-anonymous=1 socket={self.sound_socket()}"]

    def x11_facts(self) -> list[str]:
        """Angaben für den Bericht, wenn der Desktop nicht zu sehen ist."""
        return []

    def x11_preferences(self, scale: int, first: bool) -> bool:
        return True

    def show_x11(self) -> bool:
        return True

    def x11_hide(self) -> list[str]:
        """Befehl, der von der Anzeige zurück zu TabDesk führt."""
        return []

    def hide_x11(self) -> None:
        if command := self.x11_hide():
            try:
                subprocess.run(command, capture_output=True, timeout=15, stdin=subprocess.DEVNULL)
            except (OSError, subprocess.TimeoutExpired):
                pass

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

    def seven_zip(self) -> str | None:
        """Programm 7-Zip für 7Z, RAR und Archive mit Passwort."""
        return next((p for n in ("7zz", "7z", "7za") if (p := shutil.which(n))), None)

    def install_seven_zip(self) -> bool:
        return False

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
