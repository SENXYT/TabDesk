"""Windows-Programme. Wine ist hier ein kleines Ersatzprogramm: Es zeigt, was TabDesk aufruft."""

import json
import struct
import sys
import time
from pathlib import Path

import pytest

from tabdesk import pefile, windows, winpatch, winrun
from tabdesk.errors import UserError

HELPERS = Path(__file__).resolve().parent.parent / "windows"

WINE = r'''#!{python}
import os, sys, time, subprocess
name, args = os.path.basename(sys.argv[0]), sys.argv[1:]
home, prefix = os.path.dirname(os.path.dirname(os.path.abspath(sys.argv[0]))), os.environ["WINEPREFIX"]
with open(os.path.join(home, "aufrufe"), "a") as log:
    log.write(repr([name, args, os.getcwd(), {{k: v for k, v in os.environ.items() if k in ("HODLL", "PULSE_SERVER", "FEX_TSOENABLED", "VK_DRIVER_FILES", "LC_ALL")}}]) + "\n")
real = lambda p: "/" + p[3:].replace("\\", "/")
if name == "wineserver":
    if "-k" in args:
        sys.exit(0)
    time.sleep(1000)
if name == "wineboot" or args[:1] == ["wineboot"]:
    for folder in ("dosdevices", "drive_c/windows/system32", "drive_c/users/u0_a1/Documents", "drive_c/users/u0_a1/Downloads", "drive_c/users/u0_a1/Pictures/Screenshots", "drive_c/users/Public"):
        os.makedirs(os.path.join(prefix, folder), exist_ok=True)
    for file in ("system.reg", "user.reg"):
        open(os.path.join(prefix, file), "a").close()
elif args and args[0].endswith("leiste.exe"):
    if os.path.exists(os.path.join(home, "haengt")) and "VK_DRIVER_FILES" not in os.environ:
        time.sleep(1000)
    open(real(args[2]), "w").close()
    time.sleep(1000)
elif args and "pruefung" in args[0]:
    if os.environ.get("HODLL") and os.path.exists(os.path.join(home, "kein-fex")):
        sys.exit("kaputt")
    # Wine schreibt Leerzeichen so ins Terminal.
    print("\x1b[?25lTabDesk-Test\x1b[K\x1b[1C\x1b[?25h%s Bit ok" % (64 if "64" in args[0] else 32))
elif args and "absturz" in " ".join(args):
    print("wine: Unhandled page fault on read access to 0000000000000000 at address 0000000140001000 (thread 0024), starting debugger...")
    sys.exit(5)
elif args and "dauert" in " ".join(args):
    subprocess.Popen(["sh", "-c", "sleep 2; echo Nachzuegler"])
    print("gleich fertig")
elif args:
    print("GESTARTET", args)
'''


def pe(machine=0x8664, subsystem=2, clr=None, dll=False):
    """Kleinste Datei, die wie ein Windows-Programm aussieht."""
    wide = machine != 0x14C
    size = 240 if wide else 224
    optional = bytearray(size)
    struct.pack_into("<H", optional, 0, 0x20B if wide else 0x10B)
    struct.pack_into("<H", optional, 68, subsystem)
    struct.pack_into("<I", optional, 108 if wide else 92, 16)
    if clr is not None:
        struct.pack_into("<II", optional, (112 if wide else 96) + 14 * 8, 0x2000, 72)
    head = b"MZ" + bytes(58) + struct.pack("<I", 64) + b"PE\0\0" + struct.pack("<HHIIIHH", machine, 1, 0, 0, 0, size, 0x2002 if dll else 2)
    section = b".text\0\0\0" + struct.pack("<IIII", 512, 0x2000, 512, 1024) + bytes(16)
    data = (head + bytes(optional) + section).ljust(1024, b"\0")
    return data + bytes(16) + struct.pack("<I", clr or 0) + bytes(492)


def link(target, args="", folder=""):
    """Windows-Verknüpfung, wie Installationsprogramme sie anlegen."""
    flags = 2 | 0x80 | (16 if folder else 0) | (32 if args else 0)
    path = target.encode("cp1252") + b"\0"
    info = struct.pack("<IIIIIII", 28 + len(path) + 1, 28, 1, 0, 28, 0, 28 + len(path)) + path + b"\0"
    text = lambda t: struct.pack("<H", len(t) + 1) + t.encode("utf-16-le") + b"\0\0"  # noqa: E731  (manche Installationsprogramme zählen die Null mit)
    return struct.pack("<I16sI", 0x4C, bytes(16), flags).ljust(0x4C, b"\0") + info + (text(folder) if folder else b"") + (text(args) if args else b"")


def wait(client, run, seconds=30):
    until = time.monotonic() + seconds
    while time.monotonic() < until:
        now = next(r for r in client.post("/api/runs/poll", seen={}, rev=None).json["runs"] if r["id"] == run["id"])
        if now["state"] != "running":
            return now
        time.sleep(0.05)
    raise AssertionError("dauert zu lange")


def text_of(parts, run):
    return bytes(parts["runner"].get(run["id"]).data).decode("utf-8", "replace")


@pytest.fixture
def wine(platform, tmp_path, monkeypatch):
    home = tmp_path / "wine"
    (home / "bin").mkdir(parents=True)
    for name in ("wine", "wineboot", "wineserver"):
        (home / "bin" / name).write_text(WINE.format(python=sys.executable))
        (home / "bin" / name).chmod(0o755)
    import os
    monkeypatch.setattr(platform, "display", 100 + os.getpid() % 800, raising=False)
    monkeypatch.setattr(platform, "wine_home", lambda: home)
    monkeypatch.setattr(platform, "wine_possible", lambda: True)
    monkeypatch.setattr(platform, "x11_app", lambda: True)
    monkeypatch.setattr(platform, "has_sound_server", lambda: False)
    return home


def calls(home):
    return [eval(line) for line in (home / "aufrufe").read_text().splitlines()]  # noqa: S307 (selbst geschrieben)


@pytest.fixture
def ready(client, parts, wine):
    yield wait(client, client.post("/api/windows/setup").json)
    parts["runner"].stop_all()


# --- Dateien erkennen --------------------------------------------------------------


@pytest.mark.parametrize("data,expected", [
    (pe(), ("x64", True, False, False)), (pe(0x14C, 3), ("x86", False, False, False)), (pe(0xAA64), ("arm64", True, False, False)),
    (pe(0x14C, clr=1), ("x86", True, True, True)), (pe(0x14C, clr=3), ("x86", True, True, False)), (pe(0x8664, clr=1), ("x64", True, True, False)),
])
def test_reads_what_kind_of_program_it_is(tmp_path, data, expected):
    (tmp_path / "a.EXE").write_bytes(data)
    info = pefile.look(tmp_path / "a.EXE")
    assert (info["machine"], info["gui"], info["net"], info["anycpu"]) == expected


def test_own_helpers_are_what_they_should_be():
    kinds = {f.name: pefile.look(f) for f in HELPERS.glob("*.exe")}
    assert {n: (k["machine"], k["net"]) for n, k in kinds.items()} == {"leiste.exe": ("arm64", False), "net32.exe": ("x86", True), "pruefung32.exe": ("x86", False), "pruefung64.exe": ("x64", False)}
    assert not kinds["net32.exe"]["anycpu"], "muss immer als 32 Bit starten"


@pytest.mark.parametrize("name,data,word", [
    ("a.exe", b"", "beschädigt"), ("a.exe", b"MZ" + bytes(200), "DOS"), ("a.exe", pe()[:150], "beschädigt"), ("a.exe", pe(0x1C4), "Prozessor"), ("a.exe", pe(dll=True), "DLL"), ("a.exe", pe(subsystem=1), "Treiber"),
    ("a.exe", b"MZ" + bytes(58) + struct.pack("<I", 64) + b"NE" + bytes(100), "16 Bit"), ("a.msi", b"kein msi", "beschädigt"), ("a.txt", b"x", "kein Windows-Programm"),
])
def test_says_why_a_file_cannot_run(tmp_path, name, data, word):
    (tmp_path / name).write_bytes(data)
    with pytest.raises(UserError) as error:
        pefile.look(tmp_path / name)
    assert word in error.value.message + error.value.hint


def test_reads_shortcuts():
    assert pefile.shortcut(link(r"C:\Program Files\7-Zip\7zFM.exe", "-x", r"C:\Program Files")) == {"target": r"C:\Program Files\7-Zip\7zFM.exe", "args": "-x", "folder": r"C:\Program Files"}
    assert pefile.shortcut(b"kaputt") is None and pefile.shortcut(bytes(200)) is None


def test_splits_arguments_like_windows():
    assert windows.split_args(r'-o "C:\Mein Ordner\x.txt" T:\a\b') == ["-o", r"C:\Mein Ordner\x.txt", r"T:\a\b"]
    assert windows.split_args("") == windows.split_args(None) == [] and windows.split_args("it's #1") == ["it's", "#1"]
    for bad in ('"offen', "a\nb", 5):
        with pytest.raises(UserError):
            windows.split_args(bad)


# --- Einrichten -----------------------------------------------------------------------


def test_needs_the_right_device(client):
    status = client.get("/api/windows").json
    assert not status["possible"] and not status["ready"]
    assert client.post("/api/windows/setup").status_code == 409
    assert client.post("/api/windows/start", id="/x.exe").json["code"] == "windows_setup"


def test_setup_links_folders_and_finds_working_translators(client, parts, wine, root):
    (wine / "kein-fex").touch()
    run = wait(client, client.post("/api/windows/setup").json)
    assert run["state"] == "done", text_of(parts, run)
    prefix = parts["windows"].prefix
    assert (prefix / "dosdevices/t:").resolve() == root and (prefix / "drive_c/users/u0_a1/Documents").resolve() == root / "Dokumente"
    assert (prefix / "drive_c/users/u0_a1/Pictures").resolve() == root / "Bilder"
    status = client.get("/api/windows").json
    assert status["ready"] and {t["title"]: t["ok"] for t in status["tests"]} == {"64-Bit-Programme": True, "32-Bit-Programme mit Box64": True, "32-Bit-Programme mit FEX": False}
    assert status["broken"] == [], "Box64 springt ein"
    # Eigene Dateien im Windows-Ordner bleiben, auch bei erneutem Einrichten.
    (prefix / "drive_c/users/u0_a1/Documents").unlink()
    (prefix / "drive_c/users/u0_a1/Documents").mkdir()
    (prefix / "drive_c/users/u0_a1/Documents/wichtig.txt").write_text("x")
    parts["windows"].link_folders()
    assert (prefix / "drive_c/users/u0_a1/Documents/wichtig.txt").exists()


def test_net_package_must_match_the_checksum(parts, wine, tmp_path, monkeypatch):
    import hashlib
    import io
    folder = wine / "lib/wine/aarch64-windows"
    folder.mkdir(parents=True)
    data = b"mono" * 1000
    sum_ = hashlib.sha256(data).hexdigest()
    (folder / "appwiz.cpl").write_bytes(b"\0\1" + "wine-mono-11.3.0-arm64.msi".encode("utf-16-le") + b"\0\0" + sum_.encode() + b"\0")
    asked = []
    monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout: asked.append(url) or io.BytesIO(data))
    from tabdesk.runner import Run
    target = parts["windows"].memory.parent / "windows-net.msi"
    run = Run("x", "install", [])
    run.logfile = tmp_path / "log"
    parts["windows"]._load_net(run)
    assert target.read_bytes() == data and asked == ["https://github.com/wine-mono/wine-mono/releases/download/wine-mono-11.3.0/wine-mono-11.3.0-arm64.msi"]
    data = b"falsch"
    parts["windows"]._load_net(run)
    assert not target.exists() and "falsche Prüfsumme" in run.data.decode()


# --- Starten -----------------------------------------------------------------------------


@pytest.mark.skipif(not __import__("shutil").which("Xvfb"), reason="Xvfb fehlt")
def test_starts_programs_on_the_windows_desktop(client, parts, wine, ready, root):
    (root / "Downloads/Mein Programm.exe").write_bytes(pe())
    info = client.post("/api/windows/inspect", path="/Downloads/Mein Programm.exe").json
    assert info["gui"] and "64 Bit" in info["about"] and not info["known"]
    run = client.post("/api/windows/start", id="/Downloads/Mein Programm.exe").json
    assert run["kind"] == "windows" and run["gui"]
    assert wait(client, run)["state"] == "done", text_of(parts, run)
    started = [c for c in calls(wine) if c[1] == ["T:\\Downloads\\Mein Programm.exe"]]
    assert len(started) == 1 and started[0][2] == str(root / "Downloads") and started[0][3]["LC_ALL"] == "de_DE.UTF-8"
    assert any("leiste.exe" in a for c in calls(wine) for a in c[1]) and ["shell", "/d", "1555x973", "/f"] == next(c[1][-4:] for c in calls(wine) if c[1][:2] == ["reg", "add"])
    status = client.get("/api/windows").json
    assert status["running"] and status["programs"][0]["name"] == "Mein Programm"
    # Der zweite Start benutzt dasselbe Windows.
    again = wait(client, client.post("/api/windows/start", id="/Downloads/Mein Programm.exe").json)
    assert again["state"] == "done" and client.get("/api/windows").json["running"] == status["running"]
    assert client.job(client.post("/api/windows/stop"), 2000)["state"] == "done"
    assert client.get("/api/windows").json["running"] is None
    client.post("/api/windows/forget", id="/Downloads/Mein Programm.exe")
    assert client.get("/api/windows").json["programs"] == []


@pytest.mark.skipif(not __import__("shutil").which("Xvfb"), reason="Xvfb fehlt")
def test_crash_offers_another_translator_and_remembers_it(client, parts, wine, ready, root):
    (root / "absturz.exe").write_bytes(pe(0x14C, 3))
    run = wait(client, client.post("/api/windows/start", id="/absturz.exe", args='-a "b c"').json)
    assert run["state"] == "error" and run["advice"]["fix"]["kind"] == "windows" and run["way"] == "FEX"
    second = wait(client, client.post(f"/api/runs/{run['id']}/fix").json)
    assert second["way"] == "Box64"
    last = [c for c in calls(wine) if "absturz" in str(c)]
    assert "HODLL" not in last[1][3] and last[0][3]["HODLL"] == "libwow64fex.dll" and last[1][1] == ["T:\\absturz.exe", "-a", "b c"]
    ways = client.get("/api/windows").json["programs"][0]["ways"]
    assert ways["names"][ways["now"]] == "Box64", "bleibt gemerkt"
    third = wait(client, client.post(f"/api/runs/{second['id']}/fix").json)
    assert "fix" not in third["advice"], "nach der letzten Startart kommt keine mehr"


@pytest.mark.skipif(not __import__("shutil").which("Xvfb"), reason="Xvfb fehlt")
def test_waits_for_everything_an_installer_starts(client, parts, wine, ready, root):
    (root / "dauert.exe").write_bytes(pe(subsystem=3))
    run = client.post("/api/windows/start", id="/dauert.exe").json
    assert wait(client, run)["state"] == "done" and "Nachzuegler" in text_of(parts, run)


@pytest.mark.skipif(not __import__("shutil").which("Xvfb"), reason="Xvfb fehlt")
def test_desktop_that_hangs_with_3d_opens_without(client, parts, wine, ready, root, monkeypatch):
    monkeypatch.setattr("tabdesk.windows.json.dumps", (lambda real: lambda data, **k: real({**data, "show": 2} if isinstance(data, dict) and "bar" in data else data, **k))(json.dumps))
    (wine / "haengt").touch()
    (root / "a.exe").write_bytes(pe())
    run = client.post("/api/windows/start", id="/a.exe").json
    assert wait(client, run)["state"] == "done", text_of(parts, run)
    assert "VK_DRIVER_FILES" in next(c for c in calls(wine) if c[1] == ["T:\\a.exe"])[3], "gilt danach für alle Programme"
    report = client.post("/api/windows/report").json["text"]
    assert "hängt" in report and "ohne 3D: True" in report


def test_linux_desktop_gets_the_display_when_windows_is_idle(parts, wine, monkeypatch):
    windows = parts["windows"]
    stopped = []
    monkeypatch.setattr(windows, "host", lambda: object())
    monkeypatch.setattr(windows, "_stop_host", lambda: stopped.append(True))
    monkeypatch.setattr(windows, "running", lambda: [])
    parts["desktop"].make_room()
    assert stopped
    monkeypatch.setattr(windows, "running", lambda: [object()])
    with pytest.raises(UserError):
        parts["desktop"].make_room()
    assert parts["desktop"].also_sound(), "Windows braucht den Ton weiter"


def test_language_library_is_only_used_when_it_loads(parts, wine, monkeypatch):
    assert "LD_PRELOAD" not in parts["windows"]._env()
    parts["windows"]._remember(language="/gibt/es/nicht.so")
    assert "LD_PRELOAD" not in parts["windows"]._env()
    library = f"{HELPERS / 'sprache.so'}:/andere.so"
    parts["windows"]._remember(language=library)
    assert parts["windows"]._env()["LD_PRELOAD"] == library
    from tabdesk.platforms.termux import TermuxPlatform
    termux = TermuxPlatform()
    result = lambda code, error: lambda *a, **k: __import__("subprocess").CompletedProcess(a, code, "", error)  # noqa: E731
    monkeypatch.setattr(termux, "_run", result(0, ""))
    assert "sprache.so" in termux.wine_language(HELPERS / "sprache.so")
    monkeypatch.setattr(termux, "_run", result(1, "CANNOT LINK EXECUTABLE"))
    assert termux.wine_language(HELPERS / "sprache.so") == ""


def test_termux_installs_only_what_was_shown():
    from tabdesk.platforms.termux import TermuxPlatform
    steps = [argv for _, argv in TermuxPlatform().wine_install()]
    assert "x11-repo" in steps[0] and steps[-1][-1] == "hangover" and all(s[0] in ("pkg", "apt-get") for s in steps)


def test_net_programs_run_as_32_bit(parts, wine, root):
    parts["windows"]._remember(tests={"net-fex": True, "net-box64": False, "64": True})
    (root / "n.exe").write_bytes(pe(0x14C, clr=1))
    ways = parts["windows"]._ways(parts["windows"].find("/n.exe")["info"])
    assert ways[0][0] == ".NET mit FEX" and ways[0][2] and ways[0][1]["HODLL"] == "libwow64fex.dll" and ways[-1][0] == ".NET mit Box64"


def test_installed_programs_come_from_the_start_menu(client, parts, wine, ready):
    drive = parts["windows"].prefix / "drive_c"
    (drive / "Program Files/7-Zip").mkdir(parents=True)
    (drive / "Program Files/7-Zip/7zFM.exe").write_bytes(pe())
    (drive / "Program Files/7-Zip/Uninstall.exe").write_bytes(pe())
    menu = drive / "ProgramData/Microsoft/Windows/Start Menu/Programs/7-Zip"
    menu.mkdir(parents=True)
    (menu / "7-Zip File Manager.lnk").write_bytes(link(r"C:\PROGRAM FILES\7-Zip\7zFM.exe"))
    (menu / "Entfernen.lnk").write_bytes(link(r"C:\Program Files\7-Zip\Uninstall.exe"))
    (menu / "Hilfe.lnk").write_bytes(link(r"C:\Program Files\7-Zip\7-zip.chm"))
    (menu / "Boese.lnk").write_bytes(link("C:\\..\\..\\..\\etc\\passwd.exe"))
    found = client.get("/api/windows").json["programs"]
    assert [(p["name"], p["gui"]) for p in found] == [("7-Zip File Manager", True)] and found[0]["id"].startswith("menu:")
    assert client.post("/api/windows/start", id="menu:gibtsnicht").status_code == 404


def test_only_files_from_tabdesk_and_no_command_injection(client, parts, wine, ready, root):
    for bad in ("/../../etc/passwd", "../x.exe", None, 5, "/Downloads"):
        assert client.post("/api/windows/start", id=bad).status_code in (400, 403, 404), bad
    (root / "a&calc.bat").write_text("echo")
    assert "Sonderzeichen" in client.post("/api/windows/start", id="/a&calc.bat").json["error"]
    assert client.post("/api/windows/tool", name="cmd /c del").status_code == 400


def test_removing_needs_a_yes_and_keeps_own_files(client, parts, wine, ready, root):
    (root / "Dokumente/brief.txt").write_text("bleibt")
    assert client.post("/api/windows/remove").status_code == 400
    assert client.job(client.post("/api/windows/remove", confirm=True), 2000)["state"] == "done"
    assert not parts["windows"].prefix.exists() and (root / "Dokumente/brief.txt").read_text() == "bleibt"
    assert not client.get("/api/windows").json["ready"]


def test_explains_typical_messages():
    missing = windows.explain('0024:err:module:import_dll Library MFC42.DLL (which is needed by L"T:\\\\a.exe") not found')
    assert "MFC42.DLL" in missing["title"] and not missing["retry"]
    assert windows.explain("wine: Unhandled illegal instruction at address 1")["retry"]
    assert ".NET" in windows.explain("You must install .NET to run this application.")["title"]
    assert windows.explain("alles gut") is None


def test_finds_processes_with_the_same_mark(monkeypatch):
    import subprocess
    process = subprocess.Popen(["sleep", "5"], env={"TABDESK_RUN": "wintest"})
    try:
        time.sleep(0.2)
        assert winrun.others(b"TABDESK_RUN=wintest") and not winrun.others(b"TABDESK_RUN=anders")
    finally:
        process.kill()
        process.wait()


@pytest.mark.skipif(not __import__("shutil").which("Xvfb"), reason="Xvfb fehlt")
def test_gives_the_keyboard_back_from_the_wine_bar(platform):
    """Baut die Fenster von Wine nach: Schreibtisch mit Leiste, Knopf, Programm und Startmenü."""
    import os
    import subprocess

    from tabdesk import x11probe, x11session
    display = 1000 + os.getpid() % 800
    path = f"/tmp/.X11-unix/X{display}"
    server = subprocess.Popen(["Xvfb", f":{display}", "-screen", "0", "800x600x24", "-nolisten", "tcp"], stderr=subprocess.DEVNULL)
    try:
        until = time.monotonic() + 10
        while not x11session.answers(path):
            assert time.monotonic() < until
            time.sleep(0.05)
        x = x11probe._X(path, 5)
        # Eigene Fensternummern: Der Server nennt den erlaubten Bereich beim Verbinden.
        probe = __import__("socket").socket(__import__("socket").AF_UNIX)
        probe.connect(path)
        probe.sendall(struct.pack("<BxHHHHxx", ord("l"), 11, 0, 0, 0))
        time.sleep(0.2)
        hello = probe.recv(65536)
        base = struct.unpack("<I", hello[12:16])[0]
        numbers = iter(range(base + 1, base + 100))

        def window(parent, name, height=100):
            new = next(numbers)
            probe.sendall(struct.pack("<BBHIIhhHHHHII", 1, 0, 8, new, parent, 0, 0, 200, height, 0, 1, 0, 0))
            text = name.encode() + b"\0" + name.encode() + b"\0"
            probe.sendall(struct.pack("<BBHIIIBxxxI", 18, 0, 6 + (len(text) + 3) // 4, new, 67, 31, 8, len(text)) + text + b"\0" * (-len(text) % 4))
            probe.sendall(struct.pack("<BBHI", 8, 0, 2, new))
            time.sleep(0.05)
            return new

        focus = lambda w: (probe.sendall(struct.pack("<BBHII", 42, 2, 3, w, 0)), time.sleep(0.05))  # noqa: E731
        now = lambda: struct.unpack("<I", x.ask(43, 0, b"")[0][8:12])[0]  # noqa: E731
        desk = window(x.root, "explorer.exe", 600)
        bar = window(desk, "explorer.exe", 24)
        window(desk, "leiste.exe", 40)
        keyboard = x11probe.Keyboard(path)
        focus(bar)
        assert not keyboard.check() and not keyboard.check() and now() == bar, "kein Programm offen"
        program = window(desk, "setup.exe")
        window(desk, "setup.exe", 1)  # unsichtbares Hilfsfenster
        assert not keyboard.check() and now() == bar, "erst beim zweiten Mal"
        assert keyboard.check() and now() == program
        assert not keyboard.check() and now() == program
        focus(desk)
        assert not keyboard.check() and keyboard.check() and now() == program, "auch vom leeren Schreibtisch"
        window(desk, "explorer.exe", 80)
        focus(bar)
        assert not keyboard.check() and not keyboard.check() and now() == bar, "das Startmenü bleibt offen"
    finally:
        server.kill()
        server.wait()
    assert not keyboard.check(), "ohne X-Server passiert nichts"


# --- Fehlende Funktionen nachrüsten ---------------------------------------------------------


def dll(machine=0x14C):
    """Kleine advapi32.dll mit Export-Tabelle, bei ARM64X mit einer zweiten für Intel-Programme."""
    wide = machine != 0x14C
    size, names = 240 if wide else 224, sorted(["RegCloseKey", "RegDeleteKeyExA", "RegDeleteKeyExW", "RegOpenKeyExA", "RegOpenKeyExW"])

    def table(at):
        n = len(names)
        functions, listed, ordinals = at + 40, at + 40 + n * 4, at + 40 + n * 8
        texts, where = b"", []
        for name in ["advapi32.dll", *names]:
            where.append(ordinals + n * 2 + len(texts))
            texts += name.encode() + b"\0"
        return (struct.pack("<10I", 0, 0, 0, where[0], 1, n, n, functions, listed, ordinals) + b"".join(struct.pack("<I", 0x1000 + i * 16) for i in range(n))
                + b"".join(struct.pack("<I", w) for w in where[1:]) + b"".join(struct.pack("<H", i) for i in range(n)) + texts)

    body = table(0x2000).ljust(0x202, b"\0") + (table(0x2202) if wide else b"")
    optional = bytearray(size)
    struct.pack_into("<H", optional, 0, 0x20B if wide else 0x10B)
    struct.pack_into("<II", optional, 32, 0x1000, 0x200)
    struct.pack_into("<II", optional, 112 if wide else 96, 0x2000, 0x200)
    head = b"MZ" + bytes(58) + struct.pack("<I", 64) + b"PE\0\0" + struct.pack("<HHIIIHH", machine, 1, 0, 0, 0, size, 0x2002) + bytes(optional)
    head += b".rdata\0\0" + struct.pack("<IIII", 0x600, 0x2000, 0x600, 0x400) + bytes(16)
    return head.ljust(0x400, b"\0") + body.ljust(0x600, b"\0")


def exports(data, table):
    """{Name: Adresse} aus der Tabelle an dieser Stelle im Speicherbild."""
    sections = [struct.unpack_from("<IIII", data, 64 + 24 + struct.unpack_from("<H", data, 84)[0] + i * 40 + 8) for i in range(struct.unpack_from("<H", data, 70)[0])]
    at = lambda rva: next(raw + rva - start for _, start, size, raw in sections if start <= rva < start + size)  # noqa: E731
    _, functions, count, f, n, o = struct.unpack_from("<6I", data, at(table) + 16)
    names = [data[at(rva):data.index(b"\0", at(rva))].decode() for rva in struct.unpack_from(f"<{count}I", data, at(n))]
    assert names == sorted(names) and count == functions, "Windows sucht darin mit Halbieren"
    return {name: struct.unpack_from("<I", data, at(f) + i * 4)[0] for name, i in zip(names, struct.unpack_from(f"<{count}H", data, at(o)))}, at


@pytest.mark.parametrize("machine,table", [(0x14C, 0x2000), (0xA64E, 0x2202)])
def test_adds_missing_functions_to_wine(machine, table):
    old = dll(machine)
    new = winpatch.extend(old)
    before, (found, at) = exports(old, table)[0], exports(new, table)
    assert set(found) - set(before) == set(winpatch.WANTED) and all(found[n] == before[n] for n in before)
    code = new[at(found["RegOpenKeyTransactedW"]):][:32]
    jump = 20 if machine == 0x14C else 0  # davor liegen fünf Angaben auf dem Stapel
    assert code[jump] == (0xE8 if jump else 0xE9)
    assert found["RegOpenKeyTransactedW"] + jump + 5 + struct.unpack_from("<i", code, jump + 1)[0] == before["RegOpenKeyExW"]
    if machine == 0x14C:
        assert code[:20] == b"\xff\x74\x24\x14" * 5 and code[25:28] == b"\xc2\x1c\x00"
    else:
        assert exports(new, 0x2000)[0] == exports(old, 0x2000)[0], "ARM-Programme behalten ihre Tabelle"
    assert winpatch.extend(new) is None, "nur einmal"


def test_strange_files_stay_as_they_are(tmp_path):
    for bad in (b"", b"MZ" + bytes(500), pe(), dll()[:700]):
        with pytest.raises(winpatch.Unsuitable):
            winpatch.extend(bad)
    file = tmp_path / "lib/wine/i386-windows/advapi32.dll"
    file.parent.mkdir(parents=True)
    file.write_bytes(dll())
    assert winpatch.apply(tmp_path) == ["i386-windows"] and winpatch.apply(tmp_path) == []
    winpatch.undo(tmp_path)
    assert file.read_bytes() == dll() and [f.name for f in file.parent.iterdir()] == ["advapi32.dll"]


def test_patch_is_taken_back_when_wine_fails_with_it(parts, wine):
    file = wine / "lib/wine/i386-windows/advapi32.dll"
    file.parent.mkdir(parents=True)
    file.write_bytes(dll())
    parts["windows"]._patch()
    assert file.read_bytes() != dll() and parts["windows"]._json(parts["windows"].memory)["patch"] == "neu"
    parts["windows"]._judge_patch(False)
    parts["windows"]._patch()
    assert file.read_bytes() == dll(), "wird nicht noch einmal versucht"


@pytest.mark.skipif(not __import__("shutil").which("Xvfb"), reason="Xvfb fehlt")
def test_starts_alone_when_the_linux_desktop_lost_its_display(client, parts, wine, ready, root, platform, monkeypatch):
    """So war es auf dem Tablet: XFCE galt als bereit, aber die Anzeige antwortete nicht mehr."""
    from tabdesk.runner import Run, Step
    monkeypatch.setattr(windows, "reachable", lambda path, patience: False)
    linux = parts["runner"].start(Run("Linux-Desktop", "desktop", [Step("Start", ["sleep", "600"])]))
    parts["desktop"].progress.write_text('{"ready": 5, "stage": "ready"}')
    (root / "a.exe").write_bytes(pe())
    run = client.post("/api/windows/start", id="/a.exe").json
    assert wait(client, run)["state"] == "done", text_of(parts, run)
    assert linux.done.is_set() and "TabDesk beendet den Linux-Desktop" in bytes(linux.data).decode()
    report = client.post("/api/windows/report").json["text"]
    assert "--- Linux-Desktop: Linux-Desktop, stopped" in report


def test_desktop_ends_when_its_socket_is_gone(tmp_path):
    from tabdesk.x11session import Session
    session = Session({"socket": str(tmp_path / "X7"), "attempts": [], "state": str(tmp_path / "s")})
    (tmp_path / "X7").touch()
    assert not any(session.gone() for _ in range(9))
    (tmp_path / "X7").unlink()
    assert [session.gone() for _ in range(5)] == [False] * 4 + [True]
