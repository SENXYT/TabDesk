from types import SimpleNamespace

import psutil
import pytest

from tabdesk import cli
from tabdesk.api import create_app
from tabdesk.platforms import LinuxPlatform, TermuxPlatform, detect


@pytest.fixture
def termux(tmp_path, monkeypatch):
    monkeypatch.setenv("TERMUX_VERSION", "0.119")
    monkeypatch.setenv("PREFIX", str(tmp_path / "usr"))
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TABDESK_FILES", str(tmp_path / "TabDesk"))
    monkeypatch.delenv("TABDESK_STATE", raising=False)
    monkeypatch.delenv("TABDESK_PLATFORM", raising=False)
    return TermuxPlatform()


def test_detection(termux, monkeypatch):
    assert isinstance(detect(), TermuxPlatform)
    monkeypatch.setenv("TABDESK_PLATFORM", "linux")
    assert isinstance(detect(), LinuxPlatform)


def test_termux_default_folder(termux, monkeypatch):
    monkeypatch.delenv("TABDESK_FILES")
    assert str(termux.files_root()) == "/storage/emulated/0/TabDesk"


def test_debian_command_keeps_arguments_separate(termux):
    evil = "x; rm -rf / $(id) `id` '\".txt"
    cmd = termux.debian_command(["cat", evil], env={"A": "b c"})
    assert cmd[:3] == ["proot-distro", "login", "debian"]
    assert "--isolated" in cmd
    assert cmd[cmd.index("--bind") + 1] == f"{termux.files_root()}:/TabDesk"
    assert cmd[cmd.index("--env") + 1] == "A=b c"
    assert cmd[cmd.index("--") + 1:] == ["cat", evil]
    for bad in ([], ["--bind"], ["-x"]):
        with pytest.raises(ValueError):
            termux.debian_command(bad)


def test_finds_old_and_new_container_layout(termux):
    base = termux.proot_runtime_dir()
    assert termux.container_rootfs() is None
    (base / "installed-rootfs/debian/etc").mkdir(parents=True)
    assert termux.container_rootfs() == base / "installed-rootfs/debian"
    (base / "containers/debian/rootfs/etc").mkdir(parents=True)
    assert termux.container_rootfs() == base / "containers/debian/rootfs"


@pytest.mark.parametrize("code,out,ok", [(0, "false\n", True), (0, "1", False), (0, "null", None), (1, "", None)])
def test_unknown_android_values_are_not_invented(termux, monkeypatch, code, out, ok):
    monkeypatch.setattr(termux, "_run", lambda *a, **k: SimpleNamespace(returncode=code, stdout=out))
    result = termux._check_phantom()
    assert result["ok"] is ok
    if ok is None:
        assert "Nicht verfügbar" in result["detail"]


def test_server_starts_without_storage_permission(platform, monkeypatch, tmp_path):
    blocked = tmp_path / "datei"
    blocked.write_text("")
    monkeypatch.setenv("TABDESK_FILES", str(blocked / "TabDesk"))
    app = create_app(platform)
    headers = {"Host": "127.0.0.1:8765", "Authorization": f"Bearer {app.extensions['tabdesk']['auth'].token}"}
    info = app.test_client().get("/api/info", headers=headers)
    assert info.status_code == 200 and info.json["storage_error"]["hint"]


@pytest.fixture
def server(platform, monkeypatch):
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setenv("TABDESK_PORT", str(port))
    monkeypatch.setenv("TABDESK_PLATFORM", "linux")
    monkeypatch.setenv("TABDESK_NO_BROWSER", "1")
    yield port
    cli.main(["stop"])


def test_start_status_stop(server, capsys):
    assert cli.main(["status"]) == 1
    assert cli.main([]) == 0
    assert f"http://127.0.0.1:{server}/#start=" in capsys.readouterr().out
    assert cli.main(["status"]) == 0
    assert cli.main(["start"]) == 0  # zweites Mal: derselbe Server
    # Nur auf 127.0.0.1 erreichbar.
    listening = [c.laddr.ip for c in psutil.net_connections("tcp") if c.status == "LISTEN" and c.laddr.port == server]
    assert listening == ["127.0.0.1"]
    assert cli.main(["stop"]) == 0
    assert cli.main(["status"]) == 1


def test_foreign_program_on_our_port_is_not_trusted(server, capsys):
    import http.server
    import threading

    class Fake(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"app":"tabdesk","version":"0.1.0","proof":"falsch"}')

        def log_message(self, *a):
            pass

    fake = http.server.HTTPServer(("127.0.0.1", server), Fake)
    threading.Thread(target=fake.serve_forever, daemon=True).start()
    try:
        assert cli.main(["start"]) == 1
        output = capsys.readouterr()
        assert "anderen Programm benutzt" in output.err and "#start=" not in output.out
    finally:
        fake.shutdown()
        fake.server_close()
