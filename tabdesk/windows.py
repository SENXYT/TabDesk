"""Windows-Programme (.exe, .msi) mit Hangover: Wine plus Übersetzer für Intel-Programme.

Läuft direkt in Termux, ohne Debian und ohne XFCE. Fenster zeigt Termux:X11 auf einem eigenen Windows-Schreibtisch.
Ein Lauf vom Typ „winhost“ hält Anzeige und Wine-Dienst am Leben, jedes Programm ist ein eigener Lauf vom Typ „windows“.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shlex
import shutil
import sys
import threading
import time
import urllib.request
from pathlib import Path

from . import __version__, pefile, winpatch, x11probe
from .config import write_private
from .desktop import Desktop
from .errors import NotFound, UserError
from .files import FileStore
from .platforms import Platform
from .runner import CommandFailed, Run, Runner, Step, Stopped, strip_ansi
from .winsession import reachable

log = logging.getLogger("tabdesk")

HERE = Path(__file__).resolve().parent
HELPERS = HERE.parent / "windows"
SETUP = "windows.setup"  # mit Punkt, damit kein Programm von GitHub so heißen kann
SPACE = 7 * 1024**3
KEEP = 40  # so viele zuletzt gestartete Dateien merkt sich TabDesk

FEX32 = {"HODLL": "libwow64fex.dll"}
# Lässt Wine glauben, es gäbe keinen 3D-Treiber. Hilft, wenn ein Programm beim Laden des Treibers hängt.
NO_3D = {"__EGL_VENDOR_LIBRARY_FILENAMES": "/dev/null", "__GLX_VENDOR_LIBRARY_NAME": "keiner", "VK_DRIVER_FILES": "/dev/null"}
# Startarten: (Name, Umgebung, über den eigenen .NET-Starter, Prüfung aus dem Selbsttest)
WAYS = {
    # Box64 bleibt bei Zugriffsfehlern in einer Schleife hängen, auch wenn das Programm sie selbst abfängt. Deshalb zuerst FEX.
    "x86": [("FEX", FEX32, False, "32-fex"), ("Box64", {}, False, "32-box64"), ("FEX ohne 3D", {**FEX32, **NO_3D}, False, "32-fex")],
    # Mono stürzte unter Box64 ab, unter FEX lief es.
    "net": [(".NET mit FEX", FEX32, False, "net-fex"), (".NET mit Box64", {}, False, "net-box64"), (".NET mit FEX, ohne 3D", {**FEX32, **NO_3D}, False, "net-fex")],
    # Als 64-Bit-Programm stürzte .NET ab, deshalb startet TabDesk es über net32.exe als 32-Bit-Programm.
    "anycpu": [(".NET mit FEX", FEX32, True, "net-fex"), (".NET mit Box64", {}, True, "net-box64"), (".NET als 64 Bit", {}, False, "64")],
    "x64": [("FEX", {}, False, "64"), ("FEX, vorsichtig", {"FEX_MULTIBLOCK": "0", "FEX_SMCCHECKS": "full", "FEX_VECTORTSOENABLED": "1", "FEX_MEMCPYSETTSOENABLED": "1"}, False, "64"),
            ("FEX ohne 3D", NO_3D, False, "64"), ("FEX, schnell", {"FEX_TSOENABLED": "0"}, False, "64")],
    "arm64": [("Direkt", {}, False, ""), ("Direkt, ohne 3D", NO_3D, False, "")],
}
TESTS = [("64", "64-Bit-Programme", "pruefung64.exe", {}), ("32-box64", "32-Bit-Programme mit Box64", "pruefung32.exe", {}), ("32-fex", "32-Bit-Programme mit FEX", "pruefung32.exe", FEX32),
         ("net-fex", ".NET-Programme mit FEX", "net32.exe", FEX32), ("net-box64", ".NET-Programme mit Box64", "net32.exe", {})]
TOOLS = {"winecfg": ("Wine-Einstellungen", ["winecfg"]), "uninstaller": ("Windows-Programme entfernen", ["uninstaller"]), "explorer": ("Windows-Explorer", ["winefile", "T:\\"]),
         "taskmgr": ("Windows-Task-Manager", ["taskmgr"])}
# Diese Ordner in Windows zeigen auf die TabDesk-Ordner.
FOLDERS = {"Documents": "Dokumente", "Downloads": "Downloads", "Pictures": "Bilder", "Videos": "Videos", "Music": "Musik"}
# „none“ gibt es nicht: So startet nach einem Absturz kein Debugger, und das Programm endet sofort.
REGISTRY = r"""REGEDIT4

[HKEY_CURRENT_USER\Control Panel\Desktop]
"LogPixels"=dword:00000078

[HKEY_CURRENT_USER\Software\Wine\WineDbg]
"ShowCrashDialog"=dword:00000000

[HKEY_LOCAL_MACHINE\Software\Microsoft\Windows NT\CurrentVersion\AeDebug]
"Debugger"="none"

[HKEY_LOCAL_MACHINE\Software\Wow6432Node\Microsoft\Windows NT\CurrentVersion\AeDebug]
"Debugger"="none"

[HKEY_CURRENT_USER\Software\Wine\Explorer]
"Desktop"="shell"

[HKEY_CURRENT_USER\Software\Wine\Explorer\Desktops]
"shell"="1555x973"
"""


def plain(data: bytes) -> str:
    """Ausgabe eines Windows-Programms als Text. Wine schreibt Leerzeichen im Terminal als Sprung nach rechts."""
    data = re.sub(rb"\x1b\[(\d{0,3})C", lambda m: b" " * int(m[1] or 1), bytes(data))
    return strip_ansi(data).decode("utf-8", "replace")


def split_args(text: object) -> list[str]:
    """Teilt Angaben wie in Windows: Anführungszeichen halten zusammen, der Rückstrich gehört zum Pfad."""
    if not text:
        return []
    if not isinstance(text, str) or len(text) > 4000 or any(ord(c) < 32 for c in text):
        raise UserError("Diese Angaben sind ungültig.")
    parser = shlex.shlex(text, posix=True, punctuation_chars=False)
    parser.whitespace_split, parser.escape, parser.commenters, parser.quotes = True, "", "", '"'
    try:
        return list(parser)
    except ValueError:
        raise UserError("In den Angaben fehlt ein Anführungszeichen.", "Setze Texte mit Leerzeichen in Anführungszeichen.") from None


class Windows:
    def __init__(self, platform: Platform, state: Path, store: FileStore, runner: Runner, desktop: Desktop, settings):
        self.platform, self.store, self.runner, self.desktop, self.settings = platform, store, runner, desktop, settings
        self.prefix = state / "windows"
        self.memory, self.progress = state / "windows.json", state / "windows-start.json"
        self.wanted, self.visible, self.sign = state / "windows-soll.json", state / "windows-da", state / "windows-zurueck"
        self.lock, self.writing = threading.Lock(), threading.Lock()
        desktop.make_room = self.make_room
        desktop.also_sound = lambda: self.host() is not None

    # --- Zustand ---------------------------------------------------------------

    @staticmethod
    def _json(path: Path) -> dict:
        try:
            data = json.loads(path.read_text("utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _remember(self, **values) -> None:
        with self.writing:
            write_private(self.memory, json.dumps({**self._json(self.memory), **values}))

    def host(self) -> Run | None:
        return next((r for r in self.runner.active() if r.kind == "winhost" and not r.stopping), None)

    def running(self) -> list[Run]:
        return [r for r in self.runner.active() if r.kind == "windows"]

    def _setup_run(self) -> Run | None:
        return next((r for r in self.runner.active() if r.program == SETUP), None)

    def ready(self) -> bool:
        return self.platform.wine_home() is not None and bool(self._json(self.memory).get("ready")) and (self.prefix / "system.reg").exists()

    def status(self) -> dict:
        memory, host, setup = self._json(self.memory), self.host(), self._setup_run()
        ready = self.ready()
        return {"possible": self.platform.wine_possible(), "arch": self.platform.arch(), "ready": ready, "app": self.platform.x11_app(), "apk": self.platform.x11_apk(), "setup": setup.id if setup else None,
                "running": host.id if host else None, "programs": self.programs() if ready else [], "tests": self._tests(), "broken": self._broken(), "net": memory.get("net"), "space": shutil.disk_usage(self.memory.parent).free}

    def _tests(self) -> list[dict]:
        found = self._json(self.memory).get("tests", {})
        return [{"title": title, "ok": found[key]} for key, title, _, _ in TESTS if key in found]

    def _broken(self) -> list[str]:
        """Programmarten, für die auf diesem Gerät kein einziger Übersetzer geht."""
        tests = self._json(self.memory).get("tests", {})
        kinds = {"64": "64-Bit-Programme", "32": "32-Bit-Programme", "net": ".NET-Programme"}
        return [title for kind, title in kinds.items() if (results := [ok for key, ok in tests.items() if key.split("-")[0] == kind]) and not any(results)]

    def require(self) -> None:
        if not self.ready():
            raise UserError("Windows-Programme sind noch nicht eingerichtet.", "Das Einrichten ist nur einmal nötig.", 409, "windows_setup")
        if self.platform.x11_app() is False:
            raise UserError("Die App Termux:X11 fehlt.", "Sie zeigt die Windows-Fenster an. Installiere sie im Fenster „Windows-Programme“.", 409, "windows_setup")

    # --- Wine aufrufen -----------------------------------------------------------

    def _env(self, more: dict[str, str] | None = None) -> dict[str, str]:
        env = {**self.platform.x11_env(), **self.platform.wine_env(), "WINEPREFIX": str(self.prefix), "WINEDEBUG": "-all,err+module", "WINEDLLOVERRIDES": "winemenubuilder.exe=d",
               "LC_ALL": "de_DE.UTF-8", "LIBGL_ALWAYS_SOFTWARE": "1", "BOX64_NOBANNER": "1", "BOX64_LOG": "0"}
        # Fehlt die Datei, würde gar kein Programm mehr starten.
        if (language := self._json(self.memory).get("language")) and Path(language.split(":")[0]).is_file():
            env["LD_PRELOAD"] = language
        if self.settings.load()["sound"] == "aus" or not self.platform.has_sound_server():
            env.pop("PULSE_SERVER", None)
        return {**env, **(more or {})}

    def _call(self, *argv: str, env: dict[str, str] | None = None, tool: str = "wine") -> list[str]:
        return ["env", *(f"{k}={v}" for k, v in self._env(env).items()), str(self.platform.wine_home() / "bin" / tool), *argv]

    def _execute(self, run: Run, argv: list[str]) -> int:
        code = self.runner.execute(run, argv)
        if run.stopping:
            raise Stopped
        return code

    # --- Einrichten -----------------------------------------------------------------

    def setup(self) -> Run:
        if not self.platform.wine_possible():
            raise UserError("Windows-Programme gehen auf diesem Gerät nicht.", "Nötig ist ein Tablet mit ARM64-Prozessor und TabDesk in Termux.", 409, "unsupported")
        with self.lock:
            if self._setup_run():
                raise UserError("Das Einrichten läuft schon.", "Sieh unter „Laufende Programme“ nach.", 409, "running")
            if self.running():
                raise UserError("Es laufen noch Windows-Programme.", "Beende sie zuerst.", 409, "running")
            if not self.platform.wine_home() and shutil.disk_usage(self.memory.parent).free < SPACE:
                raise UserError("Dafür ist zu wenig Platz.", "Windows braucht etwa 6 GB. Unter „Speicher“ siehst du, was viel Platz belegt.", 507, "no_space")
            self._stop_host()
            steps = [Step(title, argv) for title, argv in self.platform.wine_install()]
            steps += [Step(".NET-Baustein laden", self._load_net), Step("Windows einrichten", self._create), Step(".NET-Baustein einrichten", self._install_net),
                      Step("Selbsttest", self._test), Step("Fertigstellen", lambda run: self._remember(ready=True))]
            return self.runner.start(Run("Windows-Programme einrichten", "install", steps, program=SETUP))

    def _wanted_net(self) -> tuple[str, str] | None:
        """Welchen .NET-Baustein (Wine Mono) erwartet dieses Wine? Name und Prüfsumme stehen in seinem eigenen Programm."""
        try:
            data = (self.platform.wine_home() / "lib/wine/aarch64-windows/appwiz.cpl").read_bytes()
        except OSError:
            return None
        name = re.search(rb"w\0i\0n\0e\0-\0m\0o\0n\0o\0-\0(?:[0-9.]\0)+-\0a\0r\0m\x006\x004\0\.\0m\0s\0i\0", data)
        if not name:
            return None
        file = name[0].decode("utf-16-le")
        # Die Prüfsumme steht als Text daneben. Mehrere Kandidaten: Einer davon muss zur geladenen Datei passen.
        sums = re.findall(rb"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])", data)
        return file, " ".join(s.decode() for s in sums)

    def _load_net(self, run: Run) -> None:
        self._remember(net=False)
        say = lambda text: self.runner.write(run, f"{text}\r\n".encode())  # noqa: E731
        wanted = self._wanted_net()
        target = self.memory.parent / "windows-net.msi"
        if not wanted:
            return say("Dieses Wine nennt keinen .NET-Baustein. .NET-Programme gehen dann nicht, alle anderen schon.")
        file, sums = wanted
        version = file.split("-")[2]
        say(f"Lädt {file} von GitHub (Projekt wine-mono), etwa 90 MB.")
        try:
            with urllib.request.urlopen(f"https://github.com/wine-mono/wine-mono/releases/download/wine-mono-{version}/{file}", timeout=60) as response, open(target, "wb") as out:
                digest, size, shown = hashlib.sha256(), 0, 0
                while chunk := response.read(1 << 18):
                    if run.stopping:
                        raise Stopped
                    out.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
                    if size - shown > 10_000_000:
                        shown = size
                        say(f"{size // 1_000_000} MB")
        except OSError as error:
            target.unlink(missing_ok=True)
            return say(f"Der .NET-Baustein ließ sich nicht laden ({error}). Alles andere geht trotzdem. Tippe später noch einmal auf „Neu einrichten“.")
        except Stopped:
            target.unlink(missing_ok=True)
            raise
        if digest.hexdigest() not in sums.split():
            target.unlink(missing_ok=True)
            return say("Die geladene Datei hat eine falsche Prüfsumme und wird nicht benutzt. .NET-Programme gehen deshalb nicht.")
        say("Prüfsumme stimmt.")

    def _create(self, run: Run) -> None:
        self._patch()
        self.prefix.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._remember(language=self.platform.wine_language(HELPERS / "sprache.so"))
        # Ohne diese Sperre fragt Wine mitten im Einrichten nach .NET und nach einem Browser-Baustein.
        code = self._execute(run, self._call("-i" if not (self.prefix / "system.reg").exists() else "-u", tool="wineboot", env={"WINEDLLOVERRIDES": "winemenubuilder.exe=d;mscoree,mshtml="}))
        self._flush()
        if code and self._json(self.memory).get("patch") == "neu":
            self._judge_patch(False)
            return self._create(run)
        if code or not (self.prefix / "drive_c/windows/system32").is_dir():
            raise CommandFailed(code or 1)
        settings = self.prefix / "tabdesk.reg"
        settings.write_text(REGISTRY, "ascii")
        if self._execute(run, self._call("regedit", "/S", self._outside(settings))):
            raise CommandFailed(1)
        self.link_folders()
        self.runner.write(run, "Windows ist eingerichtet. Laufwerk T: ist dein TabDesk-Ordner.\r\n".encode())

    def _patch(self) -> None:
        """Rüstet fehlende Windows-Funktionen nach. Startet Wine damit nicht, nimmt TabDesk es zurück und lässt es bleiben."""
        if self._json(self.memory).get("patch") == "aus":
            return
        try:
            if winpatch.apply(self.platform.wine_home()):
                self._remember(patch="neu")
        except (OSError, winpatch.Unsuitable) as error:
            log.warning("Wine lässt sich nicht nachrüsten: %s", error)
            self._remember(patch=f"nicht möglich: {error}")

    def _judge_patch(self, works: bool) -> None:
        if self._json(self.memory).get("patch") == "neu":
            if not works:
                winpatch.undo(self.platform.wine_home())
            self._remember(patch="an" if works else "aus")

    def _flush(self) -> None:
        """Wartet, bis der Wine-Dienst alles gespeichert hat."""
        for _ in range(60):
            if (self.prefix / "user.reg").exists() and (self.prefix / "system.reg").exists():
                return
            time.sleep(0.5)

    @staticmethod
    def _outside(path: Path) -> str:
        """Pfad einer Datei außerhalb von Windows, wie Windows-Programme ihn schreiben."""
        return "Z:" + str(path).replace("/", "\\")

    def link_folders(self) -> None:
        """Laufwerk T: und die Ordner „Documents“, „Downloads“ und so weiter zeigen auf TabDesk."""
        drives = self.prefix / "dosdevices"
        drive = drives / "t:"
        if drives.is_dir() and not (drive.is_symlink() and os.readlink(drive) == str(self.store.root)):
            drive.unlink(missing_ok=True)
            drive.symlink_to(self.store.root)
        for user in (self.prefix / "drive_c/users").glob("*"):
            if user.name == "Public" or not user.is_dir():
                continue
            for name, ours in FOLDERS.items():
                folder, target = user / name, self.store.root / ours
                try:
                    if folder.is_symlink():
                        if os.readlink(folder) == str(target):
                            continue
                        folder.unlink()
                    elif folder.exists():
                        for inner in folder.iterdir():  # Wine legt in „Pictures“ einen leeren Ordner an
                            inner.rmdir()
                        folder.rmdir()  # klappt nur, wenn er leer ist
                    folder.symlink_to(target)
                except OSError:
                    continue  # nicht leer: Was darin liegt, gehört dem Nutzer

    def _install_net(self, run: Run) -> None:
        file = self.memory.parent / "windows-net.msi"
        if not file.exists():
            return self.runner.write(run, "Übersprungen.\r\n".encode())
        try:
            code = self._execute(run, self._call("msiexec", "/i", self._outside(file), "/qn"))
        finally:
            file.unlink(missing_ok=True)
        self._remember(net=(self.prefix / "drive_c/windows/mono/mono-2.0").is_dir())
        self.runner.write(run, ("Fertig.\r\n" if code == 0 else f"Nicht geklappt (Code {code}). Alles andere geht trotzdem.\r\n").encode())

    def _test(self, run: Run) -> None:
        """Startet kleine eigene Windows-Programme und merkt sich, welcher Übersetzer auf diesem Gerät geht."""
        found = {}
        has_net = bool(self._json(self.memory).get("net"))
        for key, title, name, env in TESTS:
            if name == "net32.exe" and not has_net:
                continue
            self.runner.write(run, f"{title} … ".encode())
            before = run.total
            # Hängt ein Übersetzer, soll das Einrichten trotzdem fertig werden.
            self._execute(run, ["timeout", "-k", "3", "90", *self._call(self._outside(HELPERS / name), env=env)])
            text = plain(run.data[max(0, before - run.base):])
            found[key] = "TabDesk-Test" in text and re.search(r"TabDesk-Test .*Bit ok", text) is not None
            self.runner.write(run, f"{title}: {'geht' if found[key] else 'geht nicht'}\r\n".encode())
            self._remember(tests=found)
        if not any(found.values()) and self._json(self.memory).get("patch") == "neu":
            self._judge_patch(False)
            return self._test(run)
        self._judge_patch(True)
        if not any(found.values()):
            self.runner.write(run, "\r\nKein Windows-Programm läuft. Tippe im Fenster „Windows-Programme“ auf „Bericht ansehen“ und schicke ihn weiter.\r\n".encode())
            raise CommandFailed(1)

    def test(self) -> Run:
        if not self.platform.wine_home() or not (self.prefix / "system.reg").exists():
            self.require()
        if self._setup_run():
            raise UserError("Das läuft schon.", "Sieh unter „Laufende Programme“ nach.", 409, "running")
        return self.runner.start(Run("Windows prüfen", "install", [Step("Selbsttest", self._test)], program=SETUP))

    def remove(self) -> None:
        """Löscht Windows samt allen darin installierten Programmen. Die Dateien in TabDesk bleiben."""
        if self.running() or self._setup_run():
            raise UserError("Es laufen noch Windows-Programme.", "Beende sie zuerst.", 409, "running")
        self._stop_host()
        # Verknüpfungen zu den TabDesk-Ordnern folgt rmtree nicht, es entfernt nur die Verknüpfung selbst.
        shutil.rmtree(self.prefix, ignore_errors=True)
        for file in (self.memory, self.progress, self.wanted, self.visible, self.sign):
            file.unlink(missing_ok=True)
        if home := self.platform.wine_home():
            winpatch.undo(home)
        if self.platform.wine_home() and (command := self.platform.wine_remove()):
            run = self.runner.start(Run("Hangover entfernen", "install", [Step("Entfernen", command)], program=SETUP))
            run.done.wait(300)

    # --- Programme finden -----------------------------------------------------------------

    def _inside(self, path: str) -> Path | None:
        """Datei zu einem Windows-Pfad wie C:\\Program Files\\…, Groß- und Kleinschreibung egal."""
        drive, _, rest = path.partition(":\\")
        now = {"c": self.prefix / "drive_c", "t": self.store.root}.get(drive.lower())
        for part in rest.split("\\") if now else ():
            if part in ("", ".", ".."):
                return None
            if not (now / part).exists():
                try:
                    part = next(n for n in os.listdir(now) if n.lower() == part.lower())
                except (OSError, StopIteration):
                    return None
            now = now / part
        return now if now and now.is_file() else None

    def _menu(self) -> dict[str, dict]:
        """In Windows installierte Programme: alles, was ihr Installationsprogramm ins Startmenü oder auf den Desktop gelegt hat."""
        drive, found = self.prefix / "drive_c", {}
        places = [drive / "ProgramData/Microsoft/Windows/Start Menu", *(drive / "users").glob("*/AppData/Roaming/Microsoft/Windows/Start Menu"), *(drive / "users").glob("*/Desktop")]
        for place in places:
            for file in sorted(place.rglob("*.lnk")) if not place.is_symlink() else ():
                try:
                    link = pefile.shortcut(file.read_bytes()[:65536])
                    real = self._inside(link["target"]) if link else None
                    if not real or re.search(r"(?i)unins|deinst|remove|entfern", f"{file.stem} {real.name}"):
                        continue
                    info = pefile.look(real)
                except (OSError, UserError):
                    continue
                key = "menu:" + hashlib.sha256((link["target"].lower() + "\0" + link["args"]).encode()).hexdigest()[:16]
                found.setdefault(key, {"id": key, "name": file.stem, "place": "In Windows installiert", "info": info, "real": real, "target": link["target"], "args": link["args"], "folder": link["folder"]})
        return found

    def programs(self) -> list[dict]:
        used = self._json(self.memory).get("used", {})
        items = [{**p, "last": used.get(p["id"], {}).get("last", 0), "ways": self._ways_view(p)} for p in self._menu().values()]
        for path, entry in used.items():
            if path.startswith("/"):
                try:
                    items.append({**(found := self._file(path)), "last": entry.get("last", 0), "ways": self._ways_view(found)})
                except (UserError, OSError):
                    continue  # verschoben oder gelöscht
        keep = ("id", "name", "place", "last", "ways")
        return [{**{k: p[k] for k in keep}, "about": pefile.describe(p["info"]), "gui": p["info"]["gui"]} for p in sorted(items, key=lambda p: (-p["last"], p["name"].lower()))]

    def _file(self, path: object) -> dict:
        real = self.store.resolve(path)
        if not real.is_file():
            raise NotFound(real.name)
        virtual = self.store.virtual(real)
        return {"id": virtual, "name": real.name.rsplit(".", 1)[0], "place": f"Datei in „{real.parent.name}“", "info": pefile.look(real), "real": real, "target": "T:" + virtual.replace("/", "\\"), "args": "", "folder": ""}

    def find(self, id: object) -> dict:
        if isinstance(id, str) and id.startswith("menu:"):
            found = self._menu().get(id)
            if not found:
                raise UserError("Dieses Programm ist nicht mehr da.", "Vielleicht hast du es in Windows entfernt.", 404, "not_found")
            return found
        return self._file(id)

    def _ways(self, info: dict) -> list[tuple]:
        """Startarten für dieses Programm. Was im Selbsttest nicht lief, kommt zuletzt."""
        kind = "anycpu" if info["anycpu"] else "net" if info["net"] and info["machine"] == "x86" else info["machine"]
        tests = self._json(self.memory).get("tests", {})
        return sorted(WAYS[kind], key=lambda way: tests.get(way[3]) is False)

    def _way(self, program: dict) -> int:
        """Nummer der gemerkten Startart. Gemerkt ist der Name, denn die Reihenfolge kann sich ändern."""
        name = self._json(self.memory).get("used", {}).get(program["id"], {}).get("way")
        return next((i for i, way in enumerate(self._ways(program["info"])) if way[0] == name), 0)

    def _ways_view(self, program: dict) -> dict:
        return {"names": [way[0] for way in self._ways(program["info"])], "now": self._way(program)}

    def inspect(self, path: object) -> dict:
        program = self._file(path)
        return {"id": program["id"], "name": program["name"], "about": pefile.describe(program["info"]), "gui": program["info"]["gui"], "known": program["id"] in self._json(self.memory).get("used", {}),
                "warning": ".NET ließ sich beim Einrichten nicht installieren. Dieses Programm startet deshalb wahrscheinlich nicht." if program["info"]["net"] and self._json(self.memory).get("net") is False else ""}

    def _use(self, id: str, **values) -> None:
        with self.writing:
            memory = self._json(self.memory)
            used = memory.get("used", {})
            used[id] = {**used.get(id, {}), **values}
            memory["used"] = dict(sorted(used.items(), key=lambda item: -item[1].get("last", 0))[:KEEP])
            write_private(self.memory, json.dumps(memory))

    def forget(self, id: object) -> None:
        with self.writing:
            memory = self._json(self.memory)
            memory.get("used", {}).pop(id if isinstance(id, str) else "", None)
            write_private(self.memory, json.dumps(memory))

    # --- Starten -----------------------------------------------------------------------------

    def start(self, id: object, args: object = "", way: object = None) -> Run:
        self.require()
        program = self.find(id)
        more, ways = split_args(args), self._ways(program["info"])
        number = way if type(way) is int and 0 <= way < len(ways) else self._way(program)
        name, env, helper, _ = ways[number]
        self._use(program["id"], last=time.time(), way=name)
        target, info = program["target"], program["info"]
        given = [*split_args(program["args"]), *more]
        if info["type"] == "msi":
            argv = ["msiexec", "/i", target, *given]
        elif info["type"] == "bat":
            if re.search(r'[&|<>^%!"]', target):  # cmd würde diese Zeichen als Befehle lesen
                raise UserError("Der Name dieser Befehlsdatei enthält Sonderzeichen.", "Benenne sie und ihren Ordner ohne & | < > ^ % ! um.")
            argv = [target, *given]  # Wine ruft cmd selbst richtig auf, „cmd /c“ scheitert an Leerzeichen
        else:
            argv = [*([self._outside(HELPERS / "net32.exe")] if helper else []), target, *given]
        folder = self._inside_folder(program["folder"]) or program["real"].parent
        run = self._start(program["name"], argv, info["gui"], env, folder, lambda: self.start(id, args))
        run.windows = (program["id"], args, number, len(ways))
        run.extra["way"] = name
        return run

    def _inside_folder(self, path: str) -> Path | None:
        drive, _, rest = path.partition(":\\")
        folder = self.prefix / "drive_c" / rest.replace("\\", "/")
        return folder if drive.lower() == "c" and ".." not in rest and folder.is_dir() else None

    def tool(self, name: object) -> Run:
        self.require()
        if name not in TOOLS:
            raise UserError("Diese Funktion gibt es nicht.")
        title, argv = TOOLS[name]
        return self._start(title, argv, True, {}, self.prefix / "drive_c", lambda: self.tool(name))

    def _start(self, title: str, argv: list[str], gui: bool, env: dict[str, str], folder: Path, again) -> Run:
        def work(run: Run) -> None:
            plain = NO_3D if self._json(self.memory).get("plain") else {}
            code = self._execute(run, [sys.executable, "-I", str(HERE / "winrun.py"), str(folder), *self._call(*argv, env={**plain, **env})])
            if code:
                raise CommandFailed(code)

        def on_end(run: Run) -> None:
            if gui:
                self.desktop.back(run)
            if not run.extra["ok"] and not run.stopping:
                self._advise(run)

        run = Run(title, "windows", [Step("Windows starten", lambda run: self.ensure(run, gui)), Step(f"{title} starten", work)], again=again, on_end=on_end)
        run.extra["gui"] = gui
        return self.runner.start(run)

    def make_room(self) -> None:
        """Der Linux-Desktop will die Anzeige haben."""
        self._settle("winhost")
        if not self.host():
            return
        if self.running():
            raise UserError("Gerade laufen Windows-Programme.", "Sie benutzen dieselbe Anzeige wie der Linux-Desktop. Beende sie zuerst.", 409, "running")
        self._stop_host()

    def _stop_host(self) -> None:
        if host := self.host():
            self.runner.stop(host.id, wait=True)
        self._settle("winhost")

    def _settle(self, *kinds: str) -> None:
        """Wartet, bis ein Desktop, der sich gerade beendet, wirklich weg ist. Beide benutzen dieselbe Anzeige."""
        for run in self.runner.active():
            if run.kind in kinds and run.stopping:
                run.done.wait(20)

    def stop(self) -> None:
        """Beendet Windows mit allen Programmen."""
        threads = [threading.Thread(target=self.runner.stop, args=(r.id, True)) for r in self.running()]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(15)
        self._stop_host()

    def _launch(self) -> Run:
        host = self.host()
        if host:
            return host
        self._settle("winhost", "desktop")
        linux = self.desktop.session()
        if linux and not self.desktop.status()["ready"]:
            raise UserError("Der Linux-Desktop startet gerade.", "Warte, bis er fertig ist, oder beende ihn. Windows braucht ihn nicht.", 409, "busy")
        if linux and not reachable(str(self.platform.x11_socket()), 8):
            # Darin ist nichts mehr zu retten: Ohne Anzeige sieht und bedient man auch seine Programme nicht.
            log.warning("Die Anzeige des Linux-Desktops antwortet nicht, Windows startet eine eigene")
            self.runner.write(linux, "\r\nDie Anzeige antwortet nicht mehr. TabDesk beendet den Linux-Desktop und startet Windows allein.\r\n".encode())
            self.runner.stop(linux.id, wait=True)
            self._settle("desktop")
            linux = None
        self._patch()
        self.link_folders()
        for file in (self.progress, self.wanted, self.visible):
            file.unlink(missing_ok=True)
        fast = self.settings.load()["display"] == "schnell"
        order = {"socket": str(self.platform.x11_socket()), "limit": 25, "sign": str(self.sign), "back": self.platform.x11_hide(), "state": str(self.progress), "wanted": str(self.wanted), "visible": str(self.visible),
                 "server": None if linux else self.platform.x11_server(fast), "wine": self._call(), "wineserver": self._call("-f", "-p", tool="wineserver"),
                 "bar": [self._outside(HELPERS / "leiste.exe"), self._outside(self.sign), self._outside(self.visible)],
                 "plain": [f"{k}={v}" for k, v in NO_3D.items()], "is_plain": bool(self._json(self.memory).get("plain"))}

        def work(run: Run) -> None:
            code = self.runner.execute(run, [sys.executable, "-I", str(HERE / "winsession.py"), json.dumps(order)])
            if code and not run.stopping:
                raise CommandFailed(code)

        host = Run("Windows", "winhost", [Step("Start", work)], on_end=lambda run: None if self.desktop.session() else self.desktop.sound.stop())
        host.shared = linux is not None
        self.runner.start(host)
        threading.Thread(target=self.desktop.sound.ensure, args=(lambda: self.host() is not None, False), daemon=True).start()
        return host

    def _wait(self, run: Run | None, host: Run, patience: float, done) -> None:
        until, told = time.monotonic() + patience, ""
        while not done():
            if run and run.stopping:
                raise Stopped
            if host.done.is_set() or host.stopping:
                raise UserError("Windows ist nicht gestartet.", "Öffne „Windows-Programme“ und tippe auf „Bericht ansehen“.", 409, "windows")
            if time.monotonic() > until:
                raise UserError("Windows antwortet nicht.", "Beende Windows im Fenster „Windows-Programme“ und versuche es noch einmal.", 409, "windows")
            text = {"wine": "Wine startet. Beim ersten Mal dauert das etwas länger …", "server": "Die Anzeige startet …"}.get(self._json(self.progress).get("stage"), "")
            if run and text and text != told:
                told = text
                self.runner.write(run, f"{text}\r\n".encode())
            time.sleep(0.2)

    def ensure(self, run: Run | None, gui: bool) -> None:
        """Startet Windows, wenn es nicht läuft. gui: auch den Schreibtisch, passend zur Größe des Bildschirms."""
        if self._setup_run():
            raise UserError("Windows wird gerade eingerichtet.", "Warte, bis das fertig ist.", 409, "running")
        with self.lock:
            host = self._launch()
        try:
            self._wait(run, host, 300, lambda: self._json(self.progress).get("stage") == "ready")
        except UserError:
            if self._json(self.progress).get("stage") == "wine":  # die Anzeige lief, Wine nicht
                self._stop_host()
                self._judge_patch(False)
            raise
        self._judge_patch(True)
        if not gui:
            return
        self.show(run)
        size = self._size(host)
        now = self._json(self.progress)
        # Eine andere Größe hieße, den Schreibtisch zu schließen. Das geht nur, wenn kein Fenster offen ist.
        if now.get("desktop") and (now["desktop"] == size or any(r.extra.get("gui") for r in self.running() if r is not run)):
            return
        write_private(self.wanted, json.dumps({"size": size, "time": time.time()}))
        self.progress_reset()
        self._wait(run, host, 130, lambda: (state := self._json(self.progress)).get("desktop") == size or state.get("problem") == size)
        now = self._json(self.progress)
        if now.get("problem"):
            raise UserError("Der Windows-Schreibtisch öffnet sich nicht.", "Öffne „Windows-Programme“ und tippe auf „Bericht ansehen“.", 409, "windows")
        if now.get("plain") and not self._json(self.memory).get("plain"):
            self._remember(plain=True)

    def progress_reset(self) -> None:
        """Ein altes Ergebnis soll nicht für den neuen Versuch gelten. Das Schreiben selbst übernimmt winsession.py."""
        until = time.monotonic() + 1.5
        while time.monotonic() < until and self._json(self.progress).get("problem"):
            time.sleep(0.1)

    def _size(self, host: Run) -> str:
        """Größe des Bildschirms, sobald sie sich nicht mehr ändert: Termux:X11 stellt sie erst beim Öffnen ein."""
        last, same = None, 0
        for _ in range(20):
            now = x11probe.look(str(self.platform.x11_socket()), rows=0)
            size = (now["width"], now["height"]) if now else None
            same = same + 1 if size and size == last else 0
            last = size
            if same >= 3:
                break
            time.sleep(0.4)
        if not last:
            raise UserError("Die Anzeige antwortet nicht.", "Beende Windows im Fenster „Windows-Programme“ und versuche es noch einmal.", 409, "windows")
        width, height = last
        return f"{width}x{height - 90 if host.shared else height}"  # neben der Leiste von XFCE bleibt weniger Platz

    def show(self, run: Run | None = None) -> None:
        if not self.desktop.show():
            if not run:
                raise UserError("Android hat Termux:X11 nicht nach vorne geholt.", "Öffne die App „Termux:X11“ selbst. Erlaube Termux außerdem „Über anderen Apps einblenden“.", 409, "desktop")
            self.runner.write(run, "Android hat Termux:X11 nicht nach vorne geholt. Öffne die App „Termux:X11“ bitte selbst.\r\n".encode())

    def open(self) -> None:
        """Den Windows-Schreibtisch öffnen, ohne ein Programm zu starten."""
        self.require()
        self.ensure(None, True)

    # --- Wenn etwas nicht klappt -----------------------------------------------------------------

    def _advise(self, run: Run) -> None:
        advice = explain(plain(run.data))
        _, _, number, count = getattr(run, "windows", (None, None, 0, 1))
        if advice and advice.pop("retry") and number + 1 < count:
            advice["fix"] = {"kind": "windows", "name": "Andere Startart probieren"}
            advice["text"] += f" Das war Startart {number + 1} von {count}."
        if advice:
            run.extra["advice"] = advice

    def fix(self, run_id: str) -> Run:
        run = self.runner.get(run_id)
        if not hasattr(run, "windows"):
            raise UserError("Hier gibt es nichts zu ändern.")
        id, args, number, count = run.windows
        return self.start(id, args, (number + 1) % count)

    def report(self) -> dict:
        """Alles, was zum Finden eines Fehlers nötig ist, als Text zum Weitergeben."""
        runs = list(self.runner.runs.values())
        host, last = next((r for r in reversed(runs) if r.kind == "winhost"), None), next((r for r in reversed(runs) if r.kind == "windows"), None)
        setup = next((r for r in reversed(runs) if r.program == SETUP), None)
        now, state = x11probe.look(str(self.platform.x11_socket())), self._json(self.progress)
        lines = [f"TabDesk {__version__}, {self.platform.name}, {self.platform.arch()}", "Windows-Programme", f"Eingerichtet: {'ja' if self.ready() else 'nein'}, .NET: {self._json(self.memory).get('net')}, ohne 3D: {bool(self._json(self.memory).get('plain'))}, nachgerüstet: {self._json(self.memory).get('patch', 'nein')}",
                 "Selbsttest: " + (", ".join(f"{t['title']}: {'geht' if t['ok'] else 'geht nicht'}" for t in self._tests()) or "nicht gelaufen"), f"Prozessor-Angaben für den Übersetzer: {self._processor()}",
                 f"X-Server: {json.dumps(now)}", f"Stand: {json.dumps(state)}", *self.platform.x11_facts(), self.desktop.sound.report()]
        linux = next((r for r in reversed(runs) if r.kind == "desktop"), None)
        for title, run, count in (("Einrichten", setup, 25), ("Linux-Desktop", linux, 25), ("Windows", host, 40), ("Letztes Programm", last, 60)):
            if run:
                lines += [f"--- {title}: {run.title}, {run.state}, Code {run.code}, Startart {run.extra.get('way', '-')}", *plain(run.data[-12000:]).splitlines()[-count:]]
        problem = last and last.state == "error" and last.extra.get("advice")
        return {"title": problem["title"] if problem else "Bericht über Windows-Programme", "hint": problem["text"] if problem else "Klappt etwas nicht, kopiere den Bericht und schicke ihn weiter.", "text": "\n".join(lines)}

    @staticmethod
    def _processor() -> str:
        """Wine liest hier, was der Prozessor kann, und gibt es an FEX weiter. Fehlt es, startet kein 64-Bit-Programm."""
        try:
            return Path("/sys/devices/system/cpu/cpu0/regs/identification/midr_el1").read_text("ascii").strip()
        except (OSError, ValueError) as error:
            return f"nicht verfügbar ({getattr(error, 'strerror', None) or error})"


def explain(output: str) -> dict | None:
    """Übersetzt typische Meldungen von Wine. retry: Eine andere Startart könnte helfen."""
    if match := re.search(r"Library (\S+) \(which is needed by[^\n]*not found", output):
        return {"title": f"Dem Programm fehlt der Baustein „{match[1]}“", "text": "Oft liegt er im selben Ordner wie das Programm. Hast du nur die .exe kopiert, nimm den ganzen Ordner mit. Sonst suche nach einer „portable“-Version.", "retry": False}
    if re.search(r"(?i)you must install (or update )?\.net|hostfxr", output):
        return {"title": "Das Programm braucht eine neuere .NET-Version", "text": "Suche beim Hersteller nach einer Version, die .NET schon mitbringt. Sie heißt oft „self-contained“ oder „portable“.", "retry": False}
    if re.search(r"(?i)couldn't detect cpu features", output):
        return {"title": "Der Übersetzer erkennt den Prozessor nicht", "text": "Schicke den Bericht aus „Windows-Programme“ weiter.", "retry": False}
    if re.search(r"(?i)unhandled (exception|page fault|illegal|division|privileged)|native crash reporting|assertion at|stack overflow", output):
        return {"title": "Das Windows-Programm ist abgestürzt", "text": "Manchmal klappt es mit einem anderen Übersetzer.", "retry": True}
    if re.search(r"(?i)failed to start|bad exe format|c000007b", output):
        return {"title": "Wine kann dieses Programm nicht starten", "text": "Vielleicht ist die Datei unvollständig, oder das Programm braucht etwas, das Wine nicht kann.", "retry": True}
    return None
