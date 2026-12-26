"""Der Linux-Desktop für Programme mit eigenem Fenster: XFCE in Debian, angezeigt von Termux:X11."""

from __future__ import annotations

import json
import logging
import shutil
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import quoteattr

import psutil

from . import __version__, procs, x11probe
from .config import STANDARD_FOLDERS, write_private
from .errors import UserError
from .files import Cancelled
from .platforms import Platform
from .runner import RUN_ENV, CommandFailed, Run, Runner, Step, Stopped, strip_ansi
from .sound import Sound

log = logging.getLogger("tabdesk")

SESSION = str(Path(__file__).with_name("x11session.py"))
CHECK = Path(__file__).with_name("guestcheck.py")
# Startarten, die normale zuerst. „einfach“ und „vorsichtig“ lassen den Sitzungsmanager von XFCE weg.
MODES = ["normal", "einfach", "vorsichtig"]
_FOLDER = 'mkdir -p -m 700 "$XDG_RUNTIME_DIR" && exec dbus-run-session -- '
FULL = _FOLDER + "xfce4-session"
SIMPLE = _FOLDER + "sh -c 'xfsettingsd & xfdesktop & xfce4-panel & exec xfwm4 --compositor=off'"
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
# GTK lädt sonst bei jedem Programmstart den ganzen 3D-Treiber, nur um eine Farbtiefe nachzusehen. Auf dem Tab S10+
# blieb dabei jedes GTK-Programm für immer stehen. Ohne Grafikchip bringt 3D hier ohnehin nichts.
NO_3D = {"GDK_GL": "disable", "GDK_DISABLE": "gl,vulkan", "GSK_RENDERER": "cairo", "LIBGL_ALWAYS_SOFTWARE": "1", "LIBGL_DRI3_DISABLE": "1"}
CONFIG = "tabdesk-desktop"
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
        self.progress = state / "desktop-start.json"
        self.sound = Sound(platform, state, runner, settings)
        mode = self._marks().get("mode")
        platform.x11_mode = mode if mode in MODES else "normal"
        self.lock = threading.Lock()
        # Von windows.py gesetzt: Windows und XFCE können sich nur eine Anzeige teilen, wenn XFCE sie gestartet hat.
        self.make_room = lambda: None
        self.also_sound = lambda: False

    # --- Zustand ---------------------------------------------------------------

    def _marks(self) -> dict:
        try:
            data = json.loads(self.marks.read_text("utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _mark(self, **values) -> None:
        write_private(self.marks, json.dumps({**self._marks(), **values}))

    def _progress(self) -> dict:
        """Wie weit der Start ist. Schreibt x11session.py."""
        try:
            data = json.loads(self.progress.read_text("utf-8"))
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
                "apk": self.platform.x11_apk(), "size": settings["desktop"], "display": settings["display"], "sound": settings["sound"], "has_sound": self.sound.available(), "ready": bool(run and self._progress().get("ready")), "stage": stage_text(self._progress()) if run else "",
                "stale": bool(run and run.extra.get("setup") != self._wanted())}  # läuft noch mit alten Einstellungen

    def _wanted(self) -> str:
        return self.settings.load()["display"]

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

    def _launch(self) -> Run:
        run = self.session()
        if run:
            return run
        self.require()
        self.make_room()
        self.configure()
        config = f"{self.platform.guest_home}/.config/{CONFIG}"
        env = {procs.MARK: "{run}", **self._look(), **self.sound.env(), "XDG_CONFIG_HOME": config, "XDG_CURRENT_DESKTOP": "XFCE", "XDG_RUNTIME_DIR": "/tmp/tabdesk-desktop"}

        def guest(argv: list[str], mode: str) -> list[str]:
            return self.platform.debian_command(argv, cwd=self.platform.guest_files, env=env, mode=mode)

        # Was zuletzt geklappt hat, kommt zuerst.
        modes = sorted(MODES, key=lambda mode: mode != self.platform.x11_mode)
        order = {"socket": str(self.platform.x11_socket()), "limit": 25, "sign": str(self.platform.debian_home() / ".config" / CONFIG / "zurueck"), "state": str(self.progress),
                 "server": self.platform.x11_server(self._wanted() == "schnell"), "back": self.platform.x11_hide(),
                 "attempts": [{"key": mode, "argv": guest(["sh", "-c", FULL if mode == "normal" else SIMPLE], mode)} for mode in modes],
                 "check": guest(["dbus-run-session", "--", "python3", "-c", CHECK.read_text("utf-8")], "normal"),
                 "graphics": guest(["python3", "-c", CHECK.read_text("utf-8"), "3d"], self.platform.x11_mode)}
        self.progress.unlink(missing_ok=True)
        run = Run("Linux-Desktop", "desktop", [Step("Start", lambda run: self._session(run, order))], on_end=lambda run: None if self.also_sound() else self.sound.stop())
        run.extra["setup"] = self._wanted()
        run = self.runner.start(run)
        self._start_sound()
        return run

    def _start_sound(self) -> None:
        # Nebenbei: Findet sich kein Ausgabeweg, soll niemand darauf warten.
        threading.Thread(target=self.sound.ensure, args=(lambda: self.session() is not None,), daemon=True).start()

    def _session(self, run: Run, order: dict) -> None:
        # Der Auftrag ist ein einziger Text, deshalb setzt nicht der Runner die Kennung ein.
        text = json.dumps(order).replace(RUN_ENV, f"{procs.MARK}={run.id}")
        code = self.runner.execute(run, [sys.executable, "-I", SESSION, text])
        if code and not run.stopping:
            raise CommandFailed(code)

    def ensure(self, waiter: Run | None = None) -> None:
        """Startet den Desktop, wenn er nicht läuft, und wartet, bis er wirklich zu sehen ist."""
        with self.lock:
            run = self._launch()
        told = ""
        while not (now := self._progress()).get("ready"):
            if waiter and waiter.stopping:
                raise Stopped
            if run.stopping:
                raise Stopped if waiter else Cancelled
            if run.done.is_set():
                raise UserError(*explain_start(bytes(run.data[-8000:]).decode("utf-8", "replace")), 409, "desktop")
            text = stage_text(now)
            if waiter and text != told:
                told = text
                self.runner.write(waiter, f"{text}\r\n".encode())
            time.sleep(0.3)
        run.extra["ready"] = now["ready"]
        if now["attempt"] != self.platform.x11_mode or self._marks().get("mode") is None:
            self.platform.x11_mode = now["attempt"]
            self._mark(mode=now["attempt"])
        self._start_sound()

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
        now, start = x11probe.look(str(self.platform.x11_socket())), self._progress()
        settings = self.settings.load()
        text = strip_ansi(bytes(run.data[-12000:])).decode("utf-8", "replace") if run else ""
        if not run or run.done.is_set():
            title, hint = explain_start(text) if run and run.state == "error" else ("Der Linux-Desktop läuft gerade nicht.", "Öffne ihn und tippe dann noch einmal hier.")
            state = "aus"
        elif not self.painted(now) and not start.get("ready"):
            state, title, hint = "laedt", "Der Linux-Desktop startet noch.", "Bis er fertig ist, bleibt das Bild schwarz. TabDesk wechselt von selbst dorthin. Hängt eine Startart, probiert TabDesk die nächste."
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
                    processes.append(f"{process.name()} ({process.status()}, {sum(process.cpu_times()[:2]):.1f} s)")
                except psutil.Error:
                    continue
        lines = [f"TabDesk {__version__}, {self.platform.name}, {self.platform.arch()}", f"Ergebnis: {title}", f"Anzeigeart: {settings['display']}, Größe: {settings['desktop']}, Ton: {settings['sound']}",
                 f"X-Server: {json.dumps(now)}", f"Bereit nach: {start.get('ready') or 'nie'}, Startart: {start.get('attempt') or '-'}, von Android angehalten: {start.get('frozen', 0)} s", f"Zustand: {run.state if run else '-'}, Code {run.code if run else '-'}",
                 f"Prozesse: {', '.join(sorted(processes)) or '-'}", *self.platform.x11_facts(), f"Debian: {self.platform.debian_version()}", self.sound.report(), "Ausgabe:", *text.splitlines()[-60:]]
        return {"state": state, "title": title, "hint": hint, "text": "\n".join(lines)}

    def show(self) -> bool:
        shown = self.platform.show_x11()
        # Erst danach einstellen: Eine App, die noch nie offen war, hört nicht zu.
        size, marks = self.settings.load()["desktop"], self._marks()
        if shown and marks.get("size") != size:
            def adjust() -> None:
                if self.platform.x11_preferences(SCALES[size], first="size" not in marks):
                    self._mark(size=size)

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
        return {**language, **self.platform.x11_env(), "GSETTINGS_BACKEND": "keyfile", "NO_AT_BRIDGE": "1", **NO_3D}

    def program_env(self) -> dict[str, str]:
        """Umgebung für ein Programm, das in den Desktop hinein öffnet."""
        return {**self._look(), **self.sound.env(), "GDK_BACKEND": "x11", "QT_QPA_PLATFORM": "xcb", "SDL_VIDEODRIVER": "x11",
                "ELECTRON_DISABLE_SANDBOX": "1", "QTWEBENGINE_DISABLE_SANDBOX": "1", "XDG_CURRENT_DESKTOP": "XFCE", "_JAVA_AWT_WM_NONREPARENTING": "0"}

    def back(self, ended: Run) -> None:
        """Zurück zu TabDesk, wenn kein anderes Fensterprogramm mehr läuft."""
        if not any(r.extra.get("gui") for r in self.runner.active() if r is not ended):
            self.platform.hide_x11()


def stage_text(progress: dict) -> str:
    stage, number, of = progress.get("stage"), progress.get("number", 0), progress.get("of", 0)
    if stage == "ready":
        return "Der Linux-Desktop ist bereit."
    if stage == "check":
        return "Keine Startart hat geklappt. TabDesk sucht die Ursache …"
    if stage == "xfce":
        return "XFCE lädt. Beim ersten Mal kann das ein bis zwei Minuten dauern …" if number == 1 else f"Das hat gehangen. TabDesk probiert eine andere Startart ({number} von {of}) …"
    return "Die Anzeige startet …"


def explain_start(output: str) -> tuple[str, str]:
    if "application is not found" in output:
        return "Die App Termux:X11 fehlt.", "Installiere sie unter „Linux-Desktop“."
    if "Signature verification" in output:
        return "Termux:X11 und Termux passen nicht zusammen.", "Lösche die App Termux:X11 und lade sie unter „Linux-Desktop“ neu."
    if "already has an active X server" in output:
        return "Termux:X11 wird schon von einem anderen Desktop benutzt.", "Beende den anderen Desktop in Termux und versuche es noch einmal."
    if "XFCE startet nicht." in output:
        return "Der Linux-Desktop ließ sich nicht starten.", "TabDesk hat alle Startarten probiert und die Ursache gesucht. Tippe im Fenster „Linux-Desktop“ auf „Bericht ansehen“ und schicke den Bericht weiter."
    log.error("X-Server: %s", output[-2000:])
    return "Der Linux-Desktop ist nicht gestartet.", "Sieh unter „Laufende Programme“ in der Ausgabe nach. Hilft das nicht, starte das Tablet neu."
