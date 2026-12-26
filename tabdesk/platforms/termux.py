"""Termux auf Android. Nur hier stehen Termux-Befehle und Android-Pfade."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .base import GUEST_SOUND, Platform, check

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

    def start_mode(self, mode: str) -> tuple[list[str], list[str]]:
        # Beides ersetzt proot durch eigene Technik, die auf neuen Android-Versionen hängen kann.
        # „vorsichtig“ ist langsam, umgeht dafür die Abkürzung über seccomp.
        return {"einfach": ([], ["--no-sysvipc"]), "vorsichtig": (["PROOT_NO_SECCOMP=1"], ["--no-sysvipc"])}.get(mode, ([], []))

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

    def install_seven_zip(self) -> bool:
        result = self._run(str(self.prefix / "bin/pkg"), "install", "-y", "-o", "Dpkg::Options::=--force-confold", "7zip", timeout=300)
        return result is not None and result.returncode == 0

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
        options, steps = ["-y", "-o", "Dpkg::Options::=--force-confold"], []
        if not self.has_x11_server():
            steps += [("Termux-Paketquelle für Fenster einschalten", ["pkg", "install", *options, "x11-repo"]),
                      ("Anzeige für Termux installieren", ["pkg", "install", *options, "termux-x11-nightly"])]
        if not self.has_sound_server():
            steps.append(("Tonausgabe für Termux installieren", ["pkg", "install", *options, "pulseaudio"]))
        return steps

    def x11_server(self, fast: bool = False) -> list[str]:
        # Ohne „-legacy-drawing“ zeigen manche Grafikchips nur ein schwarzes Bild (siehe README von Termux:X11).
        # DRI3 teilt Bilder mit dem Grafikchip. Programme in Debian haben keinen, der 3D-Treiber kann daran aber hängen.
        # Ohne „-noreset“ setzt sich der X-Server jedes Mal zurück, wenn der letzte Teilnehmer geht. Schon das
        # Nachsehen, ob er bereit ist, würde dann die Verbindung kappen, die XFCE gerade aufbaut.
        return ["env", f"TMPDIR={self.prefix / 'tmp'}", str(self.prefix / "bin/termux-x11"), f":{self.display}", "-noreset", "-disable-dri3", *([] if fast else ["-legacy-drawing"])]

    def x11_facts(self) -> list[str]:
        facts = []
        for name in ("ro.product.model", "ro.build.version.release", "ro.board.platform", "ro.hardware.egl"):
            result = self._run("/system/bin/getprop", name)
            facts.append(f"{name}: {result.stdout.strip() if result and result.stdout.strip() else 'nicht verfügbar'}")
        try:  # In dieser Gruppe bremst Android Apps, die nicht zu sehen sind.
            facts.append(f"Prozessgruppe: {Path('/proc/self/cpuset').read_text('utf-8').strip()}")
        except OSError:
            facts.append("Prozessgruppe: nicht verfügbar")
        facts.append(f"{self._check_phantom()['title']}: {self._check_phantom()['detail']}")
        result = self._run("dpkg-query", "-W", "-f", "${Package} ${Version}\n", "termux-x11-nightly", "pulseaudio", "proot", "proot-distro", "hangover-wine")
        facts += result.stdout.split("\n")[:-1] if result else []
        # Termux darf nur seine eigenen Meldungen lesen, dazu gehört der X-Server.
        result = self._run("/system/bin/logcat", "-d", "-t", "60", "-s", "LorieNative:V", "Lorie:V", "Xlorie:V", "LorieTransport:V", "CmdEntryPoint:V", timeout=8)
        return [*facts, *(["Meldungen von Termux:X11:", *result.stdout.splitlines()[-40:]] if result and result.stdout.strip() else [])]

    # --- Windows-Programme ------------------------------------------------

    WINE = ["hangover-wine", "hangover-wowbox64", "hangover-libwow64fex", "hangover-libarm64ecfex"]

    def wine_possible(self) -> bool:
        return self.arch() == "aarch64"

    def wine_home(self) -> Path | None:
        # Hangover läuft direkt in Termux, ohne Debian und ohne proot.
        home = self.prefix / "opt/hangover-wine"
        return home if (home / "bin/wine").exists() and (home / "lib/wine/aarch64-windows/libarm64ecfex.dll").exists() else None

    def wine_env(self) -> dict[str, str]:
        return {"TMPDIR": str(self.prefix / "tmp"), "PULSE_SERVER": f"unix:{self.sound_socket()}"}

    def wine_language(self, library: Path) -> str:
        # Eine Bibliothek, die sich nicht laden lässt, würde jeden Start verhindern. Deshalb erst ausprobieren.
        value = ":".join(filter(None, [str(library), os.environ.get("LD_PRELOAD", "")]))
        result = self._run("env", f"LD_PRELOAD={value}", str(self.prefix / "bin/true"), timeout=15)
        return value if result is not None and result.returncode == 0 and not result.stderr else ""

    def wine_install(self) -> list[tuple[str, list[str]]]:
        options = ["-y", "-o", "Dpkg::Options::=--force-confold"]
        steps = self.x11_install()
        if not steps or "x11-repo" not in steps[0][1]:
            steps.insert(0, ("Termux-Paketquelle für Fenster einschalten", ["pkg", "install", *options, "x11-repo"]))
        return [*steps, ("Hangover installieren (Wine mit Übersetzern)", ["pkg", "install", *options, "hangover"])]

    def wine_remove(self) -> list[str]:
        return ["apt-get", "remove", "-y", "hangover", *self.WINE]

    # --- Ton ------------------------------------------------------------

    def sound_socket(self) -> Path:
        return self.prefix / "tmp/tabdesk-ton/native"

    def sound_env(self) -> dict[str, str]:
        return {"PULSE_SERVER": f"unix:{GUEST_SOUND}/native"}

    def has_sound_server(self) -> bool:
        return (self.prefix / "bin/pulseaudio").exists()

    def sound_player(self) -> str:
        return str(self.prefix / "bin/paplay")

    def sound_servers(self) -> list[tuple[str, list[str]]]:
        ways = [("OpenSL ES", self._pulse(["module-sles-sink"])), ("AAudio", self._pulse(["module-aaudio-sink"]))]
        # Auf manchen Samsung-Geräten findet PulseAudio die Android-Tonbibliothek nur mit dieser Hilfe.
        helper = Path("/system/lib64/libskcodec.so")
        return ways + ([(f"{name} mit Samsung-Hilfe", ["env", f"LD_PRELOAD={helper}", *command]) for name, command in ways] if helper.exists() else [])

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
