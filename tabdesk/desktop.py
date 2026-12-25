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

from . import procs
from .config import STANDARD_FOLDERS, write_private
from .errors import UserError
from .platforms import Platform
from .runner import Run, Runner, Step, Stopped
from .x11session import answers

log = logging.getLogger("tabdesk")

SESSION = str(Path(__file__).with_name("x11session.py"))
# Alternativen: Debian 13 hat manche Bibliotheken umbenannt (t64). Genommen wird die erste vorhandene.
CORE = ["xfce4", "xfce4-terminal", "dbus-x11", "dbus", "adwaita-icon-theme", "fonts-dejavu-core", "fonts-noto-color-emoji", "locales"]
LIBRARIES = [
    "libgl1", "libegl1", "libgl1-mesa-dri", "libxcb-cursor0", "libxkbcommon-x11-0", "libxcb-icccm4", "libxcb-image0", "libxcb-keysyms1", "libxcb-randr0", "libxcb-render-util0", "libxcb-shape0", "libxcb-xinerama0",
    "libnss3", "libgbm1", "libxss1", "libxtst6", "libsm6", ("libgtk-3-0t64", "libgtk-3-0"), ("libatk-bridge2.0-0t64", "libatk-bridge2.0-0"), ("libasound2t64", "libasound2"), "python3-tk",
]
APT_ENV = {"DEBIAN_FRONTEND": "noninteractive", "LC_ALL": "C.UTF-8"}
# Vergrößerung in Prozent. Das Tab S10+ hat sehr feine Pixel, ohne sie wäre alles winzig.
SCALES = {"klein": 150, "normal": 180, "gross": 210}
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
        return {"app": self.platform.x11_app(), "installed": self.installed(), "running": run.id if run else None, "setup": setup.id if setup else None,
                "apk": self.platform.x11_apk(), "size": self.settings.load()["desktop"]}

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
        env = {procs.MARK: "{run}", **self._look(), "XDG_CONFIG_HOME": config, "XDG_CURRENT_DESKTOP": "XFCE", "XDG_RUNTIME_DIR": "/tmp/tabdesk-desktop"}
        session = self.platform.debian_command(["sh", "-c", 'mkdir -p -m 700 "$XDG_RUNTIME_DIR" && exec dbus-run-session -- xfce4-session'], cwd=self.platform.guest_files, env=env)
        sign = self.platform.debian_home() / ".config" / CONFIG / "zurueck"
        argv = [sys.executable, "-I", SESSION, str(self.platform.x11_socket()), "25", str(sign), *self.platform.x11_server(), "---", *session, "---", *self.platform.x11_hide()]
        return self.runner.start(Run("Linux-Desktop", "desktop", [Step("Start", argv)]))

    def ensure(self, waiter: Run | None = None) -> None:
        """Startet den Desktop, wenn er nicht läuft, und wartet, bis er Fenster anzeigen kann."""
        with self.lock:
            run = self._launch()
        deadline = time.monotonic() + 30
        while not self.ready():
            if waiter and waiter.stopping:
                raise Stopped
            if run.done.is_set() or time.monotonic() > deadline:
                raise UserError(*explain_start(bytes(run.data[-8000:]).decode("utf-8", "replace")), 409, "desktop")
            time.sleep(0.2)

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
        return {**self._look(), "GDK_BACKEND": "x11", "QT_QPA_PLATFORM": "xcb", "SDL_VIDEODRIVER": "x11", "LIBGL_ALWAYS_SOFTWARE": "1",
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
