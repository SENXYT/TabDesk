"""install.sh gegen ein nachgebautes Termux: gleiche Umgebungsvariablen, Attrappen für pkg und Co."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# Jeder parallele Testlauf bekommt einen eigenen Anschluss.
PORT = 8691 + int(os.environ.get("PYTEST_XDIST_WORKER", "gw0")[2:])
REPO = Path(__file__).resolve().parent.parent


@pytest.fixture
def termux(tmp_path):
    prefix, home, shared = tmp_path / "usr", tmp_path / "home", tmp_path / "shared"
    for d in (prefix / "bin", home, shared):
        d.mkdir(parents=True)
    calls = tmp_path / "calls"
    (prefix / "bin/bash").symlink_to(shutil.which("bash"))

    def fake(name, body="exit 0"):
        file = prefix / "bin" / name
        file.write_text(f'#!/bin/bash\necho "{name} $*" >>"{calls}"\n{body}\n')
        file.chmod(0o755)

    # proot-distro 5: legt containers/debian/rootfs an und führt Befehle direkt aus.
    fake("proot-distro", f'''case "$1" in
install) mkdir -p "{prefix}/var/lib/proot-distro/containers/debian/rootfs/etc" ;;
login) while [ "$1" != "--" ]; do [ "$1" = --bind ] && bind="${{2%%:*}}"; shift; done; shift
  case "$1" in test) test -d "$bind/Downloads" ;; dpkg) [ -e "{tmp_path}/apt" ] ;; apt-get) touch "{tmp_path}/apt" ;; esac ;;
esac''')
    # Die Test-Umgebung liefert Flask und psutil, damit kein Internet nötig ist.
    fake("python", f'exec "{sys.executable}" "$@"')
    for name in ("pkg", "termux-setup-storage", "termux-wake-lock", "termux-wake-unlock", "termux-open-url", "termux-open"):
        fake(name)
    site = subprocess.run([sys.executable, "-c", "import flask,os;print(os.path.dirname(os.path.dirname(flask.__file__)))"],
                          capture_output=True, text=True).stdout.strip()
    env = {
        "PATH": f"{prefix}/bin:/usr/bin:/bin", "HOME": str(home), "PREFIX": str(prefix), "TERMUX_VERSION": "0.119",
        "TABDESK_TEST": "1", "TABDESK_SHARED": str(shared), "TABDESK_FILES": str(shared / "TabDesk"), "TABDESK_WAIT": "1",
        "TABDESK_PORT": str(PORT), "PYTHONPATH": site, "PIP_NO_INDEX": "1", "LANG": "C.UTF-8",
    }

    def run(*argv, **extra):
        return subprocess.run(argv, env={**env, **extra}, capture_output=True, text=True, timeout=60)

    run.prefix, run.home, run.shared, run.calls, run.fake = prefix, home, shared, calls, fake
    yield run
    if (prefix / "bin/tabdesk").exists():
        run(str(prefix / "bin/tabdesk"), "stop")


def test_install_twice_then_start_button(termux):
    for _ in range(2):
        result = termux("bash", str(REPO / "install.sh"), "--ohne-start")
        assert result.returncode == 0, result.stdout + result.stderr
        assert "KEINE Sandbox" in result.stdout
        (termux.shared / "TabDesk/Bilder/meins.txt").write_text("bleibt")
    calls = termux.calls.read_text()
    assert calls.count("proot-distro install --name debian debian:13") == 1
    assert calls.count("apt-get install") == 1
    assert sorted(p.name for p in (termux.shared / "TabDesk").iterdir()) == ["Bilder", "Dokumente", "Downloads", "Ergebnisse", "Musik", "Videos"]
    assert (termux.shared / "TabDesk/Bilder/meins.txt").read_text() == "bleibt"

    button = termux.home / ".shortcuts/tasks/TabDesk"
    assert button.read_text().startswith(f"#!{termux.prefix}/bin/bash\n")
    assert os.access(button, os.X_OK) and (termux.home / ".shortcuts/icons/TabDesk.png").exists()
    update = termux.home / ".shortcuts/TabDesk aktualisieren"
    assert os.access(update, os.X_OK) and 'export PATH="' in update.read_text() and ":$PATH" in update.read_text()
    pressed = termux(str(button))
    assert pressed.returncode == 0, pressed.stderr
    calls = termux.calls.read_text()
    assert f"termux-open-url http://127.0.0.1:{PORT}/#start=" in calls and "termux-wake-lock" in calls
    assert "termux-open --content-type" not in calls
    assert "läuft." in termux(str(termux.prefix / "bin/tabdesk"), "status").stdout


def test_start_button_shows_errors(termux):
    assert termux("bash", str(REPO / "install.sh"), "--ohne-start").returncode == 0
    import socket

    with socket.socket() as blocker:
        blocker.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        blocker.bind(("127.0.0.1", PORT))
        blocker.listen()
        termux(str(termux.home / ".shortcuts/tasks/TabDesk"))
    assert "termux-open --content-type text/plain" in termux.calls.read_text()
    text = (termux.home / ".tabdesk/startknopf.txt").read_text()
    assert "Fehler:" in text and "Lösung:" in text


def test_broken_python_repairs_itself(termux):
    assert termux("bash", str(REPO / "install.sh"), "--ohne-start").returncode == 0
    (termux.home / ".tabdesk/venv/bin/python").unlink()
    result = termux(str(termux.prefix / "bin/tabdesk"), "version")
    assert result.returncode == 0 and "repariert" in result.stdout and "TabDesk 0" in result.stdout


def test_explains_missing_permission(termux):
    result = termux("bash", str(REPO / "install.sh"), TABDESK_SHARED=str(termux.shared / "fehlt"))
    assert result.returncode == 1 and "Berechtigungen" in result.stderr


def test_explains_failed_download(termux):
    termux.fake("pkg", "exit 100")
    result = termux("bash", str(REPO / "install.sh"))
    assert result.returncode == 1 and "termux-change-repo" in result.stderr


def test_refuses_outside_termux():
    env = {k: v for k, v in os.environ.items() if not k.startswith("TERMUX") and k != "PREFIX"}
    result = subprocess.run(["bash", str(REPO / "install.sh")], env=env, capture_output=True, text=True)
    assert result.returncode == 1 and "nur in Termux" in result.stderr
