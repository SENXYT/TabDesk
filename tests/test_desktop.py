"""Linux-Desktop: echter XFCE-Start mit Xvfb, wenn vorhanden, und die Termux-Befehle."""

import http.server
import io
import os
import shutil
import subprocess
import tarfile
import threading
import time
import zipfile

import pytest

from direct import DirectPlatform
from tabdesk import analyze, web, x11probe
from tabdesk.desktop import Desktop, explain_start, session_files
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
    client.post("/api/desktop/open")
    assert shown[-1] == "hin", "Größe wird nur einmal eingestellt"
    runner.stop(run.id, wait=True)
    assert run.state == "stopped" and shown[-1] == "zurück" and session.state == "running"
    runner.stop(session.id, wait=True)
    assert session.state == "stopped" and not desktop.ready()


@pytest.mark.skipif(not XFCE or not shutil.which("pulseaudio"), reason="XFCE oder PulseAudio fehlt")
def test_opens_only_when_painted_and_plays_sound(client, parts, platform, monkeypatch):
    runner, desktop, seen = parts["runner"], parts["desktop"], []
    real = x11probe.look
    monkeypatch.setattr(x11probe, "look", lambda path: seen.append(real(path)) or seen[-1])
    monkeypatch.setattr(platform, "show_x11", lambda: seen.append("gezeigt") or True)
    monkeypatch.setattr(platform, "sound_servers", lambda other=False: [["false"], platform._pulse(["module-null-sink"])])
    assert client.post("/api/desktop/open").status_code == 200
    shown = seen.index("gezeigt")
    assert Desktop.painted(seen[shown - 1]) and not Desktop.painted(seen[0]), "erst wechseln, wenn etwas zu sehen ist"
    session = desktop.session()
    until(lambda: platform.sound_socket().exists())
    assert b"andere" in session.data, "zweite Tonausgabe übernimmt"
    env = {**os.environ, **platform.sound_env()}
    record = subprocess.Popen(["parec", "-d", "@DEFAULT_MONITOR@", "--format=s16le", "--latency-msec=50"], stdout=subprocess.PIPE, env=env)
    response = client.post("/api/desktop/sound")
    assert response.status_code == 200, response.json
    time.sleep(0.5)
    record.terminate()
    assert max(record.communicate()[0]) > 0, "Ton kommt an"
    report = client.post("/api/desktop/report").json
    assert report["state"] == "anzeige" and "xfwm4" in report["text"] and "Bereit nach" in report["text"]
    assert not client.get("/api/desktop").json["stale"]
    client.http.put("/api/settings", json={"display": "schnell", "sound": "aus"}, headers=client.headers)
    assert client.get("/api/desktop").json["stale"] and client.post("/api/desktop/sound").json["code"] == "sound"
    assert client.post("/api/desktop/restart").json["stale"] is False and session.done.is_set()
    runner.stop(desktop.session().id, wait=True)
    assert client.post("/api/desktop/report").json["state"] == "aus" and not platform.sound_socket().exists()


@pytest.mark.skipif(not shutil.which("Xvfb"), reason="Xvfb fehlt")
def test_report_tells_black_screen_apart(client, parts, platform):
    runner = parts["runner"]
    run = runner.start(Run("Linux-Desktop", "desktop", [Step("Start", platform.x11_server())]))
    until(parts["desktop"].ready)
    now = x11probe.look(str(platform.x11_socket()))
    assert (now["width"], now["height"], now["wm"], now["black"]) == (1555, 973, False, 1.0)
    assert client.post("/api/desktop/report").json["state"] == "laedt"
    run.extra["ready"] = 1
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
    monkeypatch.setattr(platform, "debian_command", lambda argv, cwd="", env=None: seen.append(argv) or ["true"])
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
    assert platform.x11_server(True)[-1] == ":7" and platform.x11_server()[-1] == "-legacy-drawing" and len(platform.x11_install()) == 3
    assert f"{tmp_path}/usr/tmp/tabdesk-ton:/tmp/tabdesk-ton" in platform.debian_command(["app"], env=platform.sound_env())
    assert "module-aaudio-sink" in platform.sound_servers(True)[0] and "module-sles-sink" in platform.sound_servers()[0]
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
