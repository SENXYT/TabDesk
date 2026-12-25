"""Der Linux-Desktop für Programme mit eigenem Fenster: XFCE in Debian, angezeigt von Termux:X11."""

from __future__ import annotations

import json
import logging
import math
import shutil
import struct
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import quoteattr

import psutil

from . import __version__, procs, x11probe
from .config import STANDARD_FOLDERS, write_private
from .errors import UserError
from .platforms import Platform
from .runner import Run, Runner, Step, Stopped, strip_ansi
from .x11session import answers

log = logging.getLogger("tabdesk")

SESSION = str(Path(__file__).with_name("x11session.py"))
# Alternativen: Debian 13 hat manche Bibliotheken umbenannt (t64). Genommen wird die erste vorhandene.
CORE = ["xfce4", "xfce4-terminal", "dbus-x11", "dbus", "adwaita-icon-theme", "fonts-dejavu-core", "fonts-noto-color-emoji", "locales"]
LIBRARIES = [
    "libgl1", "libegl1", "libgl1-mesa-dri", "libxcb-cursor0", "libxkbcommon-x11-0", "libxcb-icccm4", "libxcb-image0", "libxcb-keysyms1", "libxcb-randr0", "libxcb-render-util0", "libxcb-shape0", "libxcb-xinerama0",
    "libnss3", "libgbm1", "libxss1", "libxtst6", "libsm6", ("libgtk-3-0t64", "libgtk-3-0"), ("libatk-bridge2.0-0t64", "libatk-bridge2.0-0"), ("libasound2t64", "libasound2"), "python3-tk",
    "libpulse0", "pulseaudio-utils", "libasound2-plugins",
]
APT_ENV = {"DEBIAN_FRONTEND": "noninteractive", "LC_ALL": "C.UTF-8"}
# Vergrößerung in Prozent. Das Tab S10+ hat sehr feine Pixel, ohne sie wäre alles winzig.
SCALES = {"klein": 150, "normal": 180, "gross": 210}
CONFIG = "tabdesk-desktop"
LOADING = 90  # Sekunden, die XFCE beim ersten Start auf dem Tablet brauchen darf
SETUP = "linux.desktop"  # mit Punkt, damit kein Programm von GitHub so heißen kann


def _channel(name: str, body: str) -> str:
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<channel name="{name}" version="1.0">\n{body}\n</channel>\n'


def _prop(name: str, kind: str, value: object = None, inner: str = "") -> str:
    text = "true" if value is True else "false" if value is False else value
    return f'<property name={quoteattr(name)} type="{kind}"' + (f" value={quoteattr(str(text))}" if value is not None else "") + (f">{inner}</property>" if inner else "/>")


def _array(name: str, kind: str, values: list) -> str:
    return _prop(name, "array", None, "".join(f'<value type="{kind}" value={quoteattr(str(v))}/>' for v in values))


def session_files(dark: bool, sign: str) -> dict[str, str]:
    """Einstellungen für XFCE: große Knöpfe, eine Leiste unten, kein Sperrbildschirm."""
    theme = "Adwaita-dark" if dark else "Adwaita"
    panel = _prop("panels", "array", None, '<value type="int" value="1"/>' + _prop("dark-mode", "bool", dark) + _prop("panel-1", "empty", None, "".join([
        _prop("position", "string", "p=8;x=0;y=0"), _prop("length", "uint", 100), _prop("position-locked", "bool", True), _prop("size", "uint", 44), _prop("icon-size", "uint", 28), _array("plugin-ids", "int", [1, 7, 5, 8, 2, 3, 4, 6])])))
    plugins = _prop("plugins", "empty", None, "".join([
        _prop("plugin-1", "string", "applicationsmenu", _prop("button-title", "string", "Linux") + _prop("show-button-title", "bool", True)),
        _prop("plugin-6", "string", "clock", _prop("digital-layout", "uint", 3) + _prop("digital-time-format", "string", "%H:%M") + _prop("digital-time-font", "string", "Sans Bold 12")),
        _prop("plugin-7", "string", "separator", _prop("style", "uint", 1)),
        _prop("plugin-8", "string", "separator", _prop("style", "uint", 1)),
        _prop("plugin-5", "string", "launcher", _array("items", "string", ["zurueck.desktop"]) + _prop("show-label", "bool", True)),
        _prop("plugin-2", "string", "tasklist", _prop("grouping", "uint", 0)),
        _prop("plugin-3", "string", "separator", _prop("expand", "bool", True) + _prop("style", "uint", 0)),
        _prop("plugin-4", "string", "systray"),
    ]))
    screen = "".join([_prop("color-style", "int", 1), _prop("image-style", "int", 0), _array("rgba1", "double", [0.04, 0.16, 0.29, 1]), _array("rgba2", "double", [0.10, 0.47, 0.55, 1])])
    monitors = "".join(_prop(m, "empty", None, _prop("workspace0", "empty", None, screen)) for m in ("monitorscreen", "monitorbuiltin", "monitor0"))
    kiosk = "xfce4/xfconf/xfce-perchannel-xml"
    return {
        "xfce4/panel/launcher-5/zurueck.desktop": f"[Desktop Entry]\nType=Application\nName=← Zurück zu TabDesk\nComment=Linux-Programme laufen weiter\nIcon=go-previous\nExec=touch {sign}\nTerminal=false\n",
        f"{kiosk}/xfce4-panel.xml": _channel("xfce4-panel", _prop("configver", "int", 2) + panel + plugins),
        f"{kiosk}/xfwm4.xml": _channel("xfwm4", _prop("general", "empty", None, "".join([
            _prop("theme", "string", "Default-hdpi"), _prop("title_font", "string", "Sans Bold 11"), _prop("button_layout", "string", "O|HMC"), _prop("workspace_count", "int", 1), _prop("use_compositing", "bool", False),
            _prop("click_to_focus", "bool", True), _prop("placement_mode", "string", "center"), _prop("easy_click", "string", "Alt"), _prop("snap_to_border", "bool", True), _prop("tile_on_move", "bool", True)]))),
        f"{kiosk}/xsettings.xml": _channel("xsettings", _prop("Net", "empty", None, _prop("ThemeName", "string", theme) + _prop("IconThemeName", "string", "Adwaita")) + _prop("Xft", "empty", None, _prop("DPI", "int", 96))
                                           + _prop("Gtk", "empty", None, _prop("FontName", "string", "Sans 10") + _prop("CursorThemeSize", "int", 32))),
        f"{kiosk}/xfce4-desktop.xml": _channel("xfce4-desktop", _prop("backdrop", "empty", None, _prop("screen0", "empty", None, monitors)) + _prop("desktop-icons", "empty", None, _prop("style", "int", 0))),
        f"{kiosk}/xfce4-session.xml": _channel("xfce4-session", _prop("general", "empty", None, _prop("SaveOnExit", "bool", False) + _prop("PromptOnLogout", "bool", False))
                                               + _prop("startup", "empty", None, _prop("ssh-agent", "empty", None, _prop("enabled", "bool", False)) + _prop("gpg-agent", "empty", None, _prop("enabled", "bool", False)))
                                               + _prop("compat", "empty", None, _prop("LaunchGNOME", "bool", False))),
    }


class Desktop:
    """Startet den Desktop bei Bedarf und wechselt zwischen TabDesk und Termux:X11."""

    def __init__(self, platform: Platform, state: Path, runner: Runner, settings):
        self.platform, self.runner, self.settings = platform, runner, settings
        self.marks = state / "desktop.json"
        self.lock = threading.Lock()

    # --- Zustand ---------------------------------------------------------------

    def _marks(self) -> dict:
        try:
            data = json.loads(self.marks.read_text("utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def session(self) -> Run | None:
        return next((r for r in self.runner.active() if r.kind == "desktop" and not r.stopping), None)

    def installed(self) -> bool:
        return self.platform.has_x11_server() and self.platform.debian_has("xfce4-session", "xfwm4", "dbus-run-session")

    def status(self) -> dict:
        run = self.session()
        setup = next((r for r in self.runner.active() if r.kind == "install" and r.program == SETUP), None)
        settings = self.settings.load()
        return {"app": self.platform.x11_app(), "installed": self.installed(), "running": run.id if run else None, "setup": setup.id if setup else None,
                "apk": self.platform.x11_apk(), "size": settings["desktop"], "display": settings["display"], "sound": settings["sound"], "has_sound": self.has_sound(),
                "stale": bool(run and run.extra.get("setup") != self._wanted())}  # läuft noch mit alten Einstellungen

    def has_sound(self) -> bool:
        return self.platform.has_sound_server() and self.platform.debian_has("paplay")

    def _wanted(self) -> list[str]:
        settings = self.settings.load()
        return [settings["display"], settings["sound"]]

    def require(self) -> None:
        if self.platform.x11_app() is False or not self.installed():
            raise UserError("Der Linux-Desktop ist noch nicht eingerichtet.", "Programme mit eigenem Fenster brauchen ihn. Das Einrichten ist nur einmal nötig.", 409, "desktop_setup")

    # --- Einrichten -----------------------------------------------------------------

    def setup(self, apt_names: set[str] | None) -> Run:
        with self.lock:
            if any(r.kind == "install" and r.program == SETUP for r in self.runner.active()):
                raise UserError("Das Einrichten läuft schon.", "Sieh unter „Laufende Programme“ nach.", 409, "running")
            debian = [p for item in [*CORE, *LIBRARIES] for p in [next((n for n in ([item] if isinstance(item, str) else item) if not apt_names or n in apt_names), None)] if p]

            def in_debian(argv: list[str]) -> list[str]:
                return self.platform.debian_command(argv, cwd="/", env={procs.MARK: "{run}", **APT_ENV})

            steps = [Step(title, argv) for title, argv in self.platform.x11_install()]
            steps += [Step("Debian-Paketliste laden", in_debian(["apt-get", "update"])),
                      Step("Linux-Desktop installieren", in_debian(["apt-get", "install", "-y", "--no-install-recommends", *debian])),
                      Step("Deutsche Texte", in_debian(["localedef", "-i", "de_DE", "-f", "UTF-8", "de_DE.UTF-8"])),
                      Step("Einstellungen anlegen", lambda run: self.configure())]
            return self.runner.start(Run("Linux-Desktop einrichten", "install", steps, program=SETUP))

    def configure(self) -> None:
        """Schreibt die Einstellungen. Was der Nutzer in XFCE geändert hat, bleibt."""
        home = self.platform.debian_home()
        if home is None:
            raise UserError("Debian ist noch nicht eingerichtet.", "Öffne Termux und starte: bash ~/TabDesk/install.sh", 409, "no_debian")
        dark = self.settings.load()["theme"] == "dark"
        for name, text in session_files(dark, f"{self.platform.guest_home}/.config/{CONFIG}/zurueck").items():
            file = home / ".config" / CONFIG / name
            if not file.exists():
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text(text, "utf-8")
        self.bookmarks(home)

    def bookmarks(self, home: Path) -> None:
        """TabDesk-Ordner als Lesezeichen in den Dateifenstern von GTK- und Qt-Programmen."""
        base = self.platform.guest_files
        places = [("TabDesk", base), *((f, f"{base}/{f}") for f in STANDARD_FOLDERS)]
        lines = [f"file://{quote(path)} {name}" for name, path in places]
        for name in (".config/gtk-3.0/bookmarks", f".config/{CONFIG}/gtk-3.0/bookmarks", ".gtk-bookmarks"):
            file = home / name
            try:
                old = file.read_text("utf-8").splitlines()
            except (OSError, ValueError):
                old = []
            missing = [line for line in lines if line.split(" ")[0] not in {o.split(" ")[0] for o in old}]
            if missing:
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("\n".join([*missing, *old]) + "\n", "utf-8")
        # Qt merkt sich die Seitenleiste in dieser Datei. Eine vorhandene gehört dem Nutzer.
        qt = home / ".config/QtProject.conf"
        if not qt.exists():
            qt.write_text("[FileDialog]\nshortcuts=" + ", ".join(f"file://{quote(p)}" for _, p in places) + "\n", "utf-8")
        # „Downloads“, „Bilder“ und so weiter in allen Programmen auf die TabDesk-Ordner legen.
        dirs = home / ".config/user-dirs.dirs"
        if not dirs.exists():
            names = {"DOWNLOAD": "Downloads", "DOCUMENTS": "Dokumente", "PICTURES": "Bilder", "VIDEOS": "Videos", "MUSIC": "Musik", }
            # Ein eigener „Schreibtisch“-Ordner wäre hier nur verwirrend.
            dirs.write_text('XDG_DESKTOP_DIR="$HOME/"\n' + "".join(f'XDG_{key}_DIR="{base}/{folder}"\n' for key, folder in names.items()), "utf-8")
            shutil.copyfile(dirs, home / f".config/{CONFIG}/user-dirs.dirs")
        # Dateifenster im Arbeitsordner öffnen statt in einer leeren Liste, und so klein, dass „Öffnen“ zu sehen ist.
        for folder in (".config", f".config/{CONFIG}"):
            file = home / folder / "glib-2.0/settings/keyfile"
            if not file.exists():
                file.parent.mkdir(parents=True, exist_ok=True)
                values = "startup-mode='cwd'\nsort-directories-first=true\nwindow-size=(1040, 720)\n"
                file.write_text(f"[org/gtk/settings/file-chooser]\n{values}\n[org/gtk/gtk4/settings/file-chooser]\n{values}", "utf-8")
        # Ältere Programme kennen nur ALSA. Ihr Ton geht damit auch an PulseAudio.
        alsa = home / ".asoundrc"
        if not alsa.exists() and not alsa.is_symlink():
            alsa.write_text("pcm.!default { type pulse }\nctl.!default { type pulse }\n", "utf-8")
        # Tk kennt keine Lesezeichen, zeigt aber den Inhalt des Startordners.
        link = home / "TabDesk"
        if not link.exists() and not link.is_symlink():
            link.symlink_to(base)

    # --- Starten und wechseln -------------------------------------------------------------

    def ready(self) -> bool:
        return answers(str(self.platform.x11_socket()))

    def _launch(self) -> Run:
        run = self.session()
        if run:
            return run
        self.require()
        self.configure()
        config = f"{self.platform.guest_home}/.config/{CONFIG}"
        env = {procs.MARK: "{run}", **self._look(), **self._sound_env(), "XDG_CONFIG_HOME": config, "XDG_CURRENT_DESKTOP": "XFCE", "XDG_RUNTIME_DIR": "/tmp/tabdesk-desktop"}
        session = self.platform.debian_command(["sh", "-c", 'mkdir -p -m 700 "$XDG_RUNTIME_DIR" && exec dbus-run-session -- xfce4-session'], cwd=self.platform.guest_files, env=env)
        sign = self.platform.debian_home() / ".config" / CONFIG / "zurueck"
        settings = self.settings.load()
        sounds = self.platform.sound_servers(settings["sound"] == "anders") if self._sound_env() else []
        argv = [sys.executable, "-I", SESSION, str(self.platform.x11_socket()), "25", str(sign), *self.platform.x11_server(settings["display"] == "schnell"), "---", *session, "---", *self.platform.x11_hide()]
        run = Run("Linux-Desktop", "desktop", [Step("Start", [*argv, *(part for command in sounds for part in ("---", *command))])])
        run.extra["setup"] = self._wanted()
        return self.runner.start(run)

    def ensure(self, waiter: Run | None = None) -> None:
        """Startet den Desktop, wenn er nicht läuft, und wartet, bis er wirklich zu sehen ist."""
        with self.lock:
            run = self._launch()
        deadline = time.monotonic() + 30
        while not self.ready():
            if waiter and waiter.stopping:
                raise Stopped
            if run.done.is_set() or time.monotonic() > deadline:
                raise UserError(*explain_start(bytes(run.data[-8000:]).decode("utf-8", "replace")), 409, "desktop")
            time.sleep(0.2)
        # Der X-Server allein ist nur eine schwarze Fläche. Erst wechseln, wenn XFCE sie gefüllt hat.
        begin, told = time.monotonic(), False
        while "ready" not in run.extra and not self.painted(now := x11probe.look(str(self.platform.x11_socket()))):
            if waiter and waiter.stopping:
                raise Stopped
            if run.done.is_set():
                raise UserError(*explain_start(bytes(run.data[-8000:]).decode("utf-8", "replace")), 409, "desktop")
            waited = time.monotonic() - begin
            if waited > 8 and now and now["wm"] and now["windows"] or waited > 25 and now is None:
                break  # schwarzer Hintergrund des Nutzers, oder der X-Server gibt keine Auskunft
            if waited > LOADING:
                log.error("XFCE nach %d s nicht zu sehen: %s", waited, now)
                if waiter and now:  # Fenster kann der X-Server trotzdem zeigen
                    self.runner.write(waiter, "Der Linux-Desktop lädt noch. Das Programm startet trotzdem.\r\n".encode())
                    return
                raise UserError("Der Linux-Desktop lädt noch oder hängt.", "Warte eine Minute und versuche es noch einmal. Hilft das nicht, tippe im Fenster „Linux-Desktop“ auf „Ich sehe nur Schwarz“.", 409, "desktop")
            if not told and waited > 1.5:
                told = True
                if waiter:
                    self.runner.write(waiter, "Der Linux-Desktop lädt. Beim ersten Mal kann das eine Minute dauern …\r\n".encode())
            time.sleep(0.4)
        if "ready" not in run.extra:
            run.extra["ready"] = round(time.time() - run.started, 1)
            self.runner.write(run, f"Der Linux-Desktop ist bereit nach {run.extra['ready']} Sekunden.\r\n".encode())

    @staticmethod
    def painted(now: dict | None) -> bool:
        """Leiste und Hintergrund sind da, und das Bild ist nicht schwarz."""
        return bool(now and now["wm"] and now["windows"] and (now["black"] is None or now["black"] < 0.9))

    def restart(self) -> dict:
        """Neu starten, damit Anzeigeart oder Ton gelten. Offene Fensterprogramme enden dabei."""
        run = self.session()
        if run:
            self.runner.stop(run.id, wait=True)
        return self.open()

    def report(self) -> dict:
        """Findet heraus, warum nichts zu sehen ist, und schreibt einen Bericht zum Weitergeben."""
        run = self.session() or next((r for r in reversed(list(self.runner.runs.values())) if r.kind == "desktop"), None)
        now = x11probe.look(str(self.platform.x11_socket()))
        settings = self.settings.load()
        text = strip_ansi(bytes(run.data[-6000:])).decode("utf-8", "replace") if run else ""
        if not run or run.done.is_set():
            title, hint = explain_start(text) if run and run.state == "error" else ("Der Linux-Desktop läuft gerade nicht.", "Öffne ihn und tippe dann noch einmal hier.")
            state = "aus"
        elif not self.painted(now) and "ready" not in run.extra and time.time() - run.started < LOADING:
            state, title, hint = "laedt", "Der Linux-Desktop startet noch.", "Bis er fertig ist, bleibt das Bild schwarz. Beim ersten Mal dauert das bis zu einer Minute. Schau dann noch einmal nach."
        elif not now:
            state, title, hint = "server", "Die Anzeige antwortet nicht.", "Beende den Linux-Desktop und öffne ihn neu."
        elif not self.painted(now):
            state, title, hint = "xfce", "Termux:X11 läuft, aber XFCE zeichnet nichts.", "Dann hilft die andere Anzeigeart nicht. Kopiere den Bericht und schicke ihn weiter."
        else:
            state, title, hint = "anzeige", "XFCE läuft und zeichnet richtig. Nur Termux:X11 zeigt das Bild nicht.", "Probiere die andere Anzeigeart."
        processes = []
        if run and not run.done.is_set():
            for process in procs.by_run().get(run.id, []):
                try:
                    processes.append(process.name())
                except psutil.Error:
                    continue
        lines = [f"TabDesk {__version__}, {self.platform.name}, {self.platform.arch()}", f"Ergebnis: {title}", f"Anzeigeart: {settings['display']}, Größe: {settings['desktop']}, Ton: {settings['sound']}",
                 f"X-Server: {json.dumps(now)}", f"Bereit nach: {run.extra.get('ready', 'nie') if run else '-'}", f"Zustand: {run.state if run else '-'}, Code {run.code if run else '-'}",
                 f"Prozesse: {', '.join(sorted(processes)) or '-'}", *self.platform.x11_facts(), "Ausgabe:", *text.splitlines()[-40:]]
        return {"state": state, "title": title, "hint": hint, "text": "\n".join(lines)}

    # --- Ton --------------------------------------------------------------------------

    def _sound_env(self) -> dict[str, str]:
        return self.platform.sound_env() if self.settings.load()["sound"] != "aus" and self.has_sound() else {}

    def test_sound(self) -> None:
        """Spielt einen kurzen Dreiklang aus Debian heraus, also auf demselben Weg wie die Programme."""
        env = self._sound_env()
        if not env:
            raise UserError("Der Ton ist ausgeschaltet oder noch nicht eingerichtet.", "Sieh im Fenster „Linux-Desktop“ nach.", 409, "sound")
        self.ensure()
        file = self.platform.debian_home() / ".config" / CONFIG / "ton.wav"
        rate = 22050
        with wave.open(str(file), "wb") as out:
            out.setparams((1, 2, rate, 0, "NONE", ""))
            for tone in (523, 659, 784):
                out.writeframes(b"".join(struct.pack("<h", int(9000 * math.sin(2 * math.pi * tone * i / rate) * min(1, i / 400, (rate // 3 - i) / 2000))) for i in range(rate // 3)))
        try:
            done = self.platform.run_debian(["paplay", f"{self.platform.guest_home}/.config/{CONFIG}/ton.wav"], timeout=20, cwd="/", env=env)
        except subprocess.TimeoutExpired:
            done = None
        if done is None or done.returncode:
            log.error("Ton: %s", done.stderr[-500:] if done else "Zeit abgelaufen")
            raise UserError("Der Ton ließ sich nicht abspielen.", "Wähle bei „Ton“ die Einstellung „Andere Ausgabe“ und starte den Linux-Desktop neu.", 409, "sound")

    def show(self) -> bool:
        shown = self.platform.show_x11()
        # Erst danach einstellen: Eine App, die noch nie offen war, hört nicht zu.
        size, marks = self.settings.load()["desktop"], self._marks()
        if shown and marks.get("size") != size:
            def adjust() -> None:
                if self.platform.x11_preferences(SCALES[size], first=not marks):
                    write_private(self.marks, json.dumps({"size": size}))

            # Antwortet die App nicht, soll das Programm trotzdem gleich starten.
            thread = threading.Thread(target=adjust, daemon=True)
            thread.start()
            thread.join(4)
        return shown

    def open(self) -> dict:
        self.ensure()
        if not self.show():
            raise UserError("Android hat Termux:X11 nicht nach vorne geholt.", "Öffne die App „Termux:X11“ selbst. Erlaube Termux außerdem „Über anderen Apps einblenden“.", 409, "desktop")
        return self.status()

    def _look(self) -> dict[str, str]:
        # Zahlen bleiben mit Punkt: Manche Programme lesen „0,5“ sonst falsch.
        german = self.platform.debian_home() is not None and self.platform.debian_german()
        language = {"LANG": "de_DE.UTF-8", "LC_NUMERIC": "C.UTF-8"} if german else {"LANG": "C.UTF-8"}
        return {**language, **self.platform.x11_env(), "GSETTINGS_BACKEND": "keyfile", "NO_AT_BRIDGE": "1"}

    def program_env(self) -> dict[str, str]:
        """Umgebung für ein Programm, das in den Desktop hinein öffnet."""
        return {**self._look(), **self._sound_env(), "GDK_BACKEND": "x11", "QT_QPA_PLATFORM": "xcb", "SDL_VIDEODRIVER": "x11", "LIBGL_ALWAYS_SOFTWARE": "1",
                "ELECTRON_DISABLE_SANDBOX": "1", "QTWEBENGINE_DISABLE_SANDBOX": "1", "XDG_CURRENT_DESKTOP": "XFCE", "_JAVA_AWT_WM_NONREPARENTING": "0"}

    def back(self, ended: Run) -> None:
        """Zurück zu TabDesk, wenn kein anderes Fensterprogramm mehr läuft."""
        if not any(r.extra.get("gui") for r in self.runner.active() if r is not ended):
            self.platform.hide_x11()


def explain_start(output: str) -> tuple[str, str]:
    if "application is not found" in output:
        return "Die App Termux:X11 fehlt.", "Installiere sie unter „Linux-Desktop“."
    if "Signature verification" in output:
        return "Termux:X11 und Termux passen nicht zusammen.", "Lösche die App Termux:X11 und lade sie unter „Linux-Desktop“ neu."
    if "already has an active X server" in output:
        return "Termux:X11 wird schon von einem anderen Desktop benutzt.", "Beende den anderen Desktop in Termux und versuche es noch einmal."
    log.error("X-Server: %s", output[-2000:])
    return "Der Linux-Desktop ist nicht gestartet.", "Sieh unter „Laufende Programme“ in der Ausgabe nach. Hilft das nicht, starte das Tablet neu."
