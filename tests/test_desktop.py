"""Linux-Desktop: echter XFCE-Start mit Xvfb, wenn vorhanden, und die Termux-Befehle."""

import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import threading
import time
import zipfile

import pytest

from direct import DirectPlatform
from tabdesk import analyze, web, x11probe, x11session
from tabdesk.desktop import CHECK, MODES, explain_start, session_files
from tabdesk.platforms.termux import TermuxPlatform
from tabdesk.runner import Run, Step
from test_programs import github, install  # noqa: F401

XFCE = all(shutil.which(p) for p in ("Xvfb", "xfce4-session", "dbus-run-session", "xprop"))
ELF = b"\x7fELF\2\1\1" + bytes(9) + b"\2\0\xb7\0" + os.urandom(3000)


@pytest.fixture
def platform(tmp_path, monkeypatch):
    monkeypatch.setenv("TABDESK_FILES", str(tmp_path / "TabDesk"))
    monkeypatch.setenv("TABDESK_STATE", str(tmp_path / "state"))
    return DirectPlatform(tmp_path)


@pytest.fixture(autouse=True)
def tidy(parts):
    """Auch nach einem Fehler nichts weiterlaufen lassen, sonst scheitern die nächsten Tests mit."""
    yield
    parts["runner"].stop_all()


def until(check, seconds=20):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "Zeit abgelaufen"
        time.sleep(0.1)


@pytest.mark.skipif(not XFCE, reason="XFCE fehlt")
def test_window_program_opens_and_everything_stops(client, parts, platform, github, monkeypatch):
    shown = []
    monkeypatch.setattr(platform, "show_x11", lambda: shown.append("hin") or True)
    monkeypatch.setattr(platform, "hide_x11", lambda: shown.append("zurück"))
    monkeypatch.setattr(platform, "x11_preferences", lambda scale, first: shown.append((scale, first)) or True)
    monkeypatch.setattr(platform, "x11_hide", lambda: ["touch", str(platform.base / "zurueck")])
    runner, desktop = parts["runner"], parts["desktop"]
    xprop = lambda *args: subprocess.run(["xprop", "-display", f":{platform.display}", *args], capture_output=True, text=True).stdout  # noqa: E731
    install(client, parts, github({"demo.sh": "#!/bin/bash\nexec xprop -root -spy\n"}))
    client.http.put("/api/programs/demo", json={"gui": True}, headers=client.headers)
    response = client.post("/api/programs/demo/start")
    assert response.status_code == 200, response.json
    run = runner.get(response.json["id"])
    until(lambda: b"_NET_SUPPORTING_WM_CHECK" in run.data)
    assert response.json["gui"] and shown == ["hin", (180, True)]
    session = desktop.session()
    assert client.get("/api/desktop").json["running"] == session.id
    until(lambda: "_NET_CLIENT_LIST" in xprop("-root"))
    # „Zurück zu TabDesk“ in der Leiste legt nur eine Datei an.
    subprocess.run(["touch", str(platform.debian_home() / ".config/tabdesk-desktop/zurueck")], check=True)
    until((platform.base / "zurueck").exists)
    assert run.state == session.state == "running"
    client.job(client.post("/api/desktop/open"))
    assert shown[-1] == "hin", "Größe wird nur einmal eingestellt"
    runner.stop(run.id, wait=True)
    assert run.state == "stopped" and shown[-1] == "zurück" and session.state == "running"
    runner.stop(session.id, wait=True)
    assert session.state == "stopped" and not x11session.answers(str(platform.x11_socket()))


def wait(client, response):
    return client.job(response, patience=9000)


@pytest.mark.skipif(not XFCE or not shutil.which("pulseaudio"), reason="XFCE oder PulseAudio fehlt")
def test_opens_only_when_painted_and_plays_sound(client, parts, platform, monkeypatch):
    runner, desktop, seen = parts["runner"], parts["desktop"], []
    monkeypatch.setattr(platform, "show_x11", lambda: seen.append(x11probe.look(str(platform.x11_socket()))) or True)
    first, second = client.post("/api/desktop/open"), client.post("/api/desktop/open")
    assert first.json["id"] == second.json["id"], "zweimal tippen startet nur einmal"
    assert wait(client, first)["state"] == "done"
    assert desktop.painted(seen[0]), "erst wechseln, wenn etwas zu sehen ist"
    status = client.get("/api/desktop").json
    assert status["ready"] and status["stage"] == "Der Linux-Desktop ist bereit." and not status["stale"]
    session = desktop.session()
    until(lambda: desktop.sound.running())
    until(platform.sound_socket().exists)
    # Beim Ton-Dienst nachsehen statt aufnehmen: Die Aufnahme des stummen Testgeräts bleibt manchmal stehen.
    player = subprocess.Popen(["paplay", "-v", str(tone(parts))], env={**os.environ, **desktop.program_env()}, stderr=subprocess.PIPE, text=True)
    playing = lambda: subprocess.run(["pactl", "list", "sink-inputs"], env={**os.environ, **platform.sound_env()}, capture_output=True, text=True).stdout  # noqa: E731
    until(lambda: str(tone_file(parts)) in (now := playing()) and "Corked: no" in now and "Mute: no" in now)
    assert "Playback stream drained" in player.communicate(timeout=20)[1] and player.returncode == 0, "Ton kommt an"
    report = client.post("/api/desktop/report").json
    assert report["state"] == "anzeige" and "xfwm4" in report["text"] and "Startart: normal" in report["text"] and "Testausgabe: läuft" in report["text"]
    client.http.put("/api/settings", json={"display": "schnell"}, headers=client.headers)
    assert client.get("/api/desktop").json["stale"]
    assert wait(client, client.post("/api/desktop/restart"))["result"]["stale"] is False and session.done.is_set()
    runner.stop(desktop.session().id, wait=True)
    until(lambda: not desktop.sound.running())
    assert client.post("/api/desktop/report").json["state"] == "aus"


def tone_file(parts):
    return parts["desktop"].sound.tone


def tone(parts):
    parts["desktop"].sound._write_tone()
    return parts["desktop"].sound.tone


@pytest.mark.skipif(not XFCE, reason="XFCE fehlt")
def test_simple_start_works_and_is_remembered(client, parts, platform, monkeypatch):
    """Die normale Startart hängt: TabDesk nimmt die nächste und merkt sie sich."""
    desktop, real, used = parts["desktop"], platform.debian_command, []
    def command(argv, cwd="", env=None, mode=""):
        used.append(mode)
        return ["sleep", "600"] if mode == "normal" and "sh" in argv else real(argv, cwd, env)

    monkeypatch.setattr(platform, "debian_command", command)
    launch = desktop._session
    monkeypatch.setattr(desktop, "_session", lambda run, order: launch(run, {**order, "stall": 3}))
    assert wait(client, client.post("/api/desktop/open"))["state"] == "done"
    run = desktop.session()
    assert b"XFCE h\xc3\xa4ngt" in run.data and desktop._progress()["attempt"] == platform.x11_mode == "einfach"
    windows = subprocess.run(["xprop", "-display", f":{platform.display}", "-root", "_NET_CLIENT_LIST"], capture_output=True, text=True).stdout
    assert windows.count("0x") >= 2, "Leiste und Hintergrund"
    parts["runner"].stop(run.id, wait=True)
    assert run.state == "stopped"
    platform.x11_mode = "normal"
    type(desktop)(platform, desktop.marks.parent, desktop.runner, desktop.settings)
    assert platform.x11_mode == "einfach" and set(MODES) <= set(used)


@pytest.mark.skipif(not shutil.which("Xvfb"), reason="Xvfb fehlt")
def test_nothing_starts_finds_the_cause(client, parts, platform, monkeypatch):
    desktop, launch = parts["desktop"], parts["desktop"]._session
    monkeypatch.setattr(desktop, "require", lambda: None)
    monkeypatch.setattr(platform, "debian_command", lambda argv, cwd="", env=None, mode="": ["echo", "Prüfung: GTK"] if "python3" in argv else ["false"] if mode == "einfach" else ["sleep", "600"])
    monkeypatch.setattr(desktop, "_session", lambda run, order: launch(run, {**order, "stall": 3}))
    job = wait(client, client.post("/api/desktop/open"))
    assert job["state"] == "error" and "ließ sich nicht starten" in job["error"]["error"]
    report = client.post("/api/desktop/report").json
    assert report["state"] == "aus" and "ließ sich nicht" in report["title"]
    assert "Prüfung: GTK" in report["text"] and report["text"].count("XFCE hängt") == 2 and "beendet (Code 1)" in report["text"] and "Bereit nach: nie" in report["text"]


@pytest.mark.skipif(not shutil.which("Xvfb"), reason="Xvfb fehlt")
def test_stopping_while_loading_is_no_error(client, parts, platform, monkeypatch):
    desktop = parts["desktop"]
    monkeypatch.setattr(desktop, "require", lambda: None)
    monkeypatch.setattr(platform, "debian_command", lambda *args, **kw: ["sleep", "600"])
    job = client.post("/api/desktop/open")
    until(lambda: desktop._progress().get("stage") == "xfce")
    status = client.get("/api/desktop").json
    assert not status["ready"] and "XFCE lädt" in status["stage"]
    run = desktop.session()
    parts["runner"].stop(run.id, wait=True)
    assert wait(client, job)["state"] == "cancelled" and run.state == "stopped" and "bereit" not in run.data.decode()


@pytest.mark.skipif(not shutil.which("Xvfb"), reason="Xvfb fehlt")
def test_looking_does_not_reset_the_server(platform):
    """Früher setzte sich der X-Server nach jedem Nachsehen zurück und warf dabei andere hinaus."""
    server = subprocess.Popen(platform.x11_server())
    try:
        until(lambda: x11session.answers(str(platform.x11_socket())))
        xprop = ["xprop", "-display", f":{platform.display}", "-root"]
        subprocess.run([*xprop, "-f", "TEST", "8s", "-set", "TEST", "da"], check=True)
        x11probe.look(str(platform.x11_socket()))
        time.sleep(0.3)
        assert '"da"' in subprocess.run([*xprop, "TEST"], capture_output=True, text=True).stdout
    finally:
        server.terminate()
        server.wait()


@pytest.mark.skipif(not XFCE, reason="XFCE fehlt")
def test_guest_check_names_every_layer(platform):
    server = subprocess.Popen(platform.x11_server())
    try:
        until(lambda: x11session.answers(str(platform.x11_socket())))
        out = subprocess.run(["dbus-run-session", "--", sys.executable, "-c", CHECK.read_text("utf-8")], capture_output=True, text=True, timeout=60, env={**os.environ, **platform.x11_env()}).stdout
    finally:
        server.terminate()
        server.wait()
    for name in ("Verbindung zur Anzeige", "Gemeinsamer Speicher", "D-Bus", "GTK", "3D-Grafik"):
        assert f"Prüfung: {name}: ok" in out, out


@pytest.mark.skipif(not shutil.which("pulseaudio"), reason="PulseAudio fehlt")
def test_sound_test_needs_no_desktop_and_finds_a_way(client, parts, platform, monkeypatch, tmp_path):
    desktop = parts["desktop"]
    works = platform._pulse(["module-null-sink"])
    silent = tmp_path / "haengt.py"  # nimmt Verbindungen an und schweigt, wie eine eingeschlafene Ausgabe
    silent.write_text(f"import socket, time\ns = socket.socket(socket.AF_UNIX)\ns.bind({str(platform.sound_socket())!r})\ns.listen()\ntime.sleep(600)\n")
    monkeypatch.setattr("tabdesk.sound.PLAY", 4)
    monkeypatch.setattr(platform, "sound_servers", lambda: [("kaputt", ["false"]), ("stumm", [sys.executable, str(silent)]), ("gut", works), ("auch gut", works)])
    job = wait(client, client.post("/api/desktop/sound"))
    assert job["state"] == "done", job
    assert job["result"]["variant"] == 3 and "kaputt: startet nicht" in job["result"]["text"] and "stumm: nimmt den Ton an" in job["result"]["text"]
    assert not desktop.sound.running() and not desktop.session(), "danach läuft nichts weiter"
    assert wait(client, client.post("/api/desktop/sound", other=True))["result"]["variant"] == 4
    assert wait(client, client.post("/api/desktop/sound"))["result"]["variant"] == 4, "gemerkt"
    monkeypatch.setattr(platform, "sound_servers", lambda: [("kaputt", ["false"])])
    failed = wait(client, client.post("/api/desktop/sound"))
    assert "keinen Ton" in failed["error"]["error"] and "kaputt" in failed["error"]["text"]
    client.http.put("/api/settings", json={"sound": "aus"}, headers=client.headers)
    assert wait(client, client.post("/api/desktop/sound"))["error"]["code"] == "sound"


@pytest.mark.skipif(not shutil.which("Xvfb"), reason="Xvfb fehlt")
def test_report_tells_black_screen_apart(client, parts, platform):
    runner = parts["runner"]
    run = runner.start(Run("Linux-Desktop", "desktop", [Step("Start", platform.x11_server())]))
    until(lambda: x11session.answers(str(platform.x11_socket())))
    now = x11probe.look(str(platform.x11_socket()))
    assert (now["width"], now["height"], now["wm"], now["black"]) == (1555, 973, False, 1.0)
    assert client.post("/api/desktop/report").json["state"] == "laedt"
    parts["desktop"].progress.write_text(json.dumps({"ready": 1}))
    assert client.post("/api/desktop/report").json["state"] == "xfce"
    runner.stop(run.id, wait=True)
    assert x11probe.look(str(platform.x11_socket())) is None


def test_only_one_apt_at_a_time(parts):
    runner, order = parts["runner"], []
    make = lambda name: Run(name, "install", [Step("apt", ["sh", "-c", "sleep 0.4", "apt-get"]), Step("x", lambda run: order.append(run.title))])  # noqa: E731
    with runner.apt:
        first, second = runner.start(make("a")), runner.start(make("b"))
        until(lambda: b"Wartet" in first.data and b"Wartet" in second.data)
        runner.stop(second.id)
        assert second.done.wait(5) and second.state == "stopped"
    assert first.done.wait(5) and first.state == "done" and order == ["a"] and not runner.apt.locked()


def test_window_setting_survives_updates(client, parts, github):
    url = github({"main.py": "import argparse\np = argparse.ArgumentParser()\np.add_argument('x')\n"})
    install(client, parts, url)
    client.http.put("/api/programs/demo", json={"gui": True}, headers=client.headers)
    (parts["store"].root.parent / "github/ich/demo/neu.txt").write_text("x")
    github({"neu.txt": "y"})
    plan = client.job(client.post("/api/programs/inspect", update="demo"))["result"]
    run = parts["runner"].get(client.post("/api/programs/install", plan=plan["plan"], start=0, apt=[]).json["id"])
    assert run.done.wait(60) and run.state == "done"
    assert client.get("/api/programs/demo").json["gui"]


def test_settings_and_bookmarks_keep_user_changes(parts, platform):
    home, desktop = platform.debian_home(), parts["desktop"]
    marks = home / ".config/gtk-3.0/bookmarks"
    marks.parent.mkdir(parents=True)
    marks.write_text("file:///meins Meins\n")
    desktop.configure()
    desktop.configure()
    lines = marks.read_text().splitlines()
    assert lines[-1] == "file:///meins Meins" and len(lines) == 8 and lines[0].endswith("/TabDesk TabDesk")
    assert "Downloads" in (home / ".config/QtProject.conf").read_text() and (home / "TabDesk").is_symlink()
    panel = home / ".config/tabdesk-desktop/xfce4/xfconf/xfce-perchannel-xml/xfce4-panel.xml"
    panel.write_text("geändert")
    desktop.configure()
    assert panel.read_text() == "geändert"


def test_session_files_are_valid_xml():
    import xml.etree.ElementTree as ElementTree
    for name, text in session_files(True, "/x/zurueck").items():
        if name.endswith(".xml"):
            ElementTree.fromstring(text)


def test_setup_needs_termux_x11(client, parts, platform, monkeypatch):
    monkeypatch.setattr(platform, "x11_app", lambda: False)
    assert client.post("/api/desktop/open").json["code"] == "desktop_setup"
    assert client.http.post("/api/desktop/open").status_code in (401, 403)
    seen = []
    monkeypatch.setattr(platform, "x11_install", lambda: [("Anzeige", ["true"])])
    monkeypatch.setattr(platform, "debian_command", lambda argv, cwd="", env=None, mode="": seen.append(argv) or ["true"])
    parts["programs"].apt_names = lambda: {"libgtk-3-0", "xfce4"}
    run = parts["runner"].get(client.post("/api/desktop/setup").json["id"])
    assert run.done.wait(20) and run.state == "done"
    assert seen[1][-2:] == ["xfce4", "libgtk-3-0"], "nur Pakete, die es gibt"
    assert "fehlt" in explain_start("Termux:X11 application is not found.")[0]


def test_termux_commands(tmp_path, monkeypatch):
    monkeypatch.setenv("PREFIX", str(tmp_path / "usr"))
    (tmp_path / "usr/bin").mkdir(parents=True)
    platform = TermuxPlatform()
    platform.prefix = tmp_path / "usr"
    monkeypatch.setattr(platform, "files_root", lambda: tmp_path / "TabDesk")
    command = platform.debian_command(["app"], env={"DISPLAY": ":7"})
    assert f"{tmp_path}/usr/tmp/.X11-unix:/tmp/.X11-unix" in command and command[-1] == "app"
    assert not any(".X11-unix" in part for part in platform.debian_command(["app"]))
    assert "-noreset" in platform.x11_server() and "-legacy-drawing" not in platform.x11_server(True) and platform.x11_server()[-1] == "-legacy-drawing" and len(platform.x11_install()) == 3
    assert f"{tmp_path}/usr/tmp/tabdesk-ton:/tmp/tabdesk-ton" in platform.debian_command(["app"], env=platform.sound_env())
    assert [name for name, _ in platform.sound_servers()][:2] == ["OpenSL ES", "AAudio"]
    assert not any("suspend" in part for _, command in platform.sound_servers() for part in command), "wacht auf Android nicht mehr auf"
    careful = platform.debian_command(["app"], env={"DISPLAY": ":7"}, mode="vorsichtig")
    assert careful[:3] == ["env", "PROOT_NO_SECCOMP=1", "proot-distro"] and careful.index("--no-sysvipc") < careful.index("--")
    platform.x11_mode = "einfach"
    assert "--no-sysvipc" in platform.debian_command(["app"], env={"DISPLAY": ":7"}) and "--no-sysvipc" not in platform.debian_command(["app"])
    monkeypatch.setenv("TERMUX_APP__APK_RELEASE", "GITHUB")
    assert "sharedUid" in platform.x11_apk()
    monkeypatch.setenv("TERMUX_APP__APK_RELEASE", "F_DROID")
    assert "default" in platform.x11_apk()

    def answer(out, err="", code=0):
        monkeypatch.setattr(platform, "_run", lambda *args, **kw: subprocess.CompletedProcess(args, code, out, err))

    answer("package:/data/app/base.apk\n")
    assert platform.x11_app() is True and platform.show_x11()
    answer("", "", 1)
    assert platform.x11_app() is False
    answer("", "Error: Activity class does not exist.", 0)
    assert platform.x11_app() is None and not platform.show_x11()


# --- In Release-Dateien hineinsehen -------------------------------------------------


@pytest.fixture
def release(monkeypatch):
    """Server mit Teilabruf. Zählt, wie viel geladen wird."""
    files, sent = {}, []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            data = files[self.path[1:]]
            first, last = self.headers["Range"].removeprefix("bytes=").split("-")
            part = data[int(first):int(last) + 1]
            sent.append(len(part))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {first}-{int(first) + len(part) - 1}/{len(data)}")
            self.send_header("Content-Length", str(len(part)))
            self.end_headers()
            self.wfile.write(part)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    monkeypatch.setattr(web, "open_url", lambda url, headers=None, **kw: opener.open(urllib.request.Request(url, headers=headers or {}), timeout=5))

    def look(name, data):
        files[name] = data
        sent.clear()
        return web.probe_programs(f"http://127.0.0.1:{server.server_port}/{name}", name, "aarch64", analyze.elf_head), sum(sent)

    yield look
    server.shutdown()


def zipped(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return data.getvalue()


def test_looks_into_files_without_loading_them(release):
    big = os.urandom(20_000_000)
    found, loaded = release("symbols.zip", zipped({"a.pdb": big, "b.dll": big[:5000]}))
    assert found is False and loaded < 1_500_000
    assert release("ok.zip", zipped({"gross.dat": big, "demo-1/demo": ELF}))[0] is True
    assert release("falsch.zip", zipped({"demo": ELF.replace(b"\xb7\0", b"\x3e\0", 1)}))[0] is False
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        info = tarfile.TarInfo("demo/demo")
        info.size = len(ELF)
        archive.addfile(info, io.BytesIO(ELF))
        info = tarfile.TarInfo("demo/daten")
        info.size = len(big)
        archive.addfile(info, io.BytesIO(big))
    found, loaded = release("ok.tar.gz", data.getvalue())
    assert found is True and loaded < 1_000_000
    assert release("demo", ELF)[0] is True and release("demo.exe", b"MZ" + bytes(5000))[0] is False
    assert release("demo.deb", b"!<arch>\n" * 500)[0] is None
    assert release("viele.zip", zipped({f"teile/{i}.dll": big[:300_000] for i in range(60)} | {"LICENSE": big[:3000]}))[0] is False
    assert release("kaputt.zip", b"kein zip" * 1000)[0] is None, "unklar ist kein Nein"
