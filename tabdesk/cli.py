"""Befehl „tabdesk“."""

from __future__ import annotations

import argparse
import http.client
import json
import logging
import logging.handlers
import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from . import __version__, config
from .errors import UserError
from .platforms import Platform, detect
from .security import Auth

DEBIAN_PACKAGES = ["python3", "python3-venv", "python3-pip", "git", "ca-certificates"]


def say(text: str) -> None:
    print(text, flush=True)


# --- Verbindung zum laufenden Server ------------------------------------------


def request(method: str, path: str, token: str = "", timeout: float = 3) -> dict | None:
    conn = http.client.HTTPConnection(config.HOST, config.port(), timeout=timeout)
    try:
        conn.request(method, path, headers={"Authorization": f"Bearer {token}"} if token else {})
        response = conn.getresponse()
        data = json.loads(response.read())
        return data if response.status == 200 and isinstance(data, dict) else None
    except (OSError, ValueError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def running_version(auth: Auth) -> str | None:
    """Version des laufenden Servers. None, wenn keiner oder ein fremder antwortet."""
    nonce = secrets.token_hex(16)
    answer = request("GET", f"/api/ping?nonce={nonce}")
    if answer and secrets.compare_digest(str(answer.get("proof", "")).encode(), auth.prove(nonce).encode()):
        return str(answer.get("version"))
    return None


def port_used() -> bool:
    with socket.socket() as sock:
        sock.settimeout(1)
        return sock.connect_ex((config.HOST, config.port())) == 0


# --- Befehle ---------------------------------------------------------------------


def serve(platform: Platform) -> int:
    from werkzeug.serving import WSGIRequestHandler, make_server

    from .api import create_app

    state = platform.state_dir()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(state / "server.log", maxBytes=500_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    logging.getLogger("werkzeug").setLevel(logging.WARNING)

    class QuietHandler(WSGIRequestHandler):
        def log_request(self, *args):  # Adressen enthalten Signaturen und Dateinamen
            pass

    server = None
    app = create_app(platform, config.port(), on_shutdown=lambda: server.shutdown())
    server = make_server(config.HOST, config.port(), app, threaded=True, request_handler=QuietHandler)

    def terminate(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, terminate)
    logging.info("TabDesk %s läuft auf %s:%s", __version__, config.HOST, config.port())
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    app.extensions["tabdesk"]["runner"].stop_all()
    logging.info("TabDesk beendet")
    return 0


def ensure_running(platform: Platform, auth: Auth) -> None:
    version = running_version(auth)
    if version == __version__:
        return
    if version:
        say("Neue Version gefunden, TabDesk startet neu …")
        stop(platform, auth, quiet=True)
    elif port_used():
        raise UserError(
            f"Der Anschluss {config.port()} wird schon von einem anderen Programm benutzt.",
            "Schließe andere Termux-Sitzungen oder starte das Tablet neu.",
        )
    platform.keep_awake(True)
    state = platform.state_dir()
    out = state / "start.log"
    with open(out, "wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "tabdesk", "serve"],
            cwd=Path(__file__).resolve().parent.parent,
            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True,
        )
    deadline = time.time() + 25
    while time.time() < deadline:
        if running_version(auth):
            return
        if process.poll() is not None:
            break
        time.sleep(0.2)
    last = out.read_text("utf-8", "replace").strip().splitlines()[-1:] or ["keine Angabe"]
    raise UserError("TabDesk konnte nicht starten.",
                    f"Führe install.sh noch einmal aus. Technische Angabe: {last[0]}")


def start(platform: Platform, auth: Auth) -> int:
    ensure_running(platform, auth)
    # Der Teil hinter # bleibt im Browser und wird nie übertragen oder protokolliert.
    url = f"http://{config.HOST}:{config.port()}/#start={auth.new_code()}"
    if platform.open_url(url):
        say("TabDesk läuft und öffnet sich im Browser.")
    else:
        say(f"TabDesk läuft. Öffne diese Adresse im Browser (3 Minuten gültig):\n{url}")
    return 0


def stop(platform: Platform, auth: Auth, quiet: bool = False) -> int:
    if not running_version(auth):
        if not quiet:
            say("TabDesk läuft gerade nicht.")
        return 0
    request("POST", "/api/shutdown", auth.token)
    for _ in range(250):  # laufende Programme brauchen etwas Zeit
        if not port_used():
            break
        time.sleep(0.1)
    else:
        raise UserError("TabDesk reagiert nicht auf das Beenden.", "Schließe Termux über seine Benachrichtigung („Exit“).")
    if not quiet:
        platform.keep_awake(False)
        say("TabDesk ist beendet.")
    return 0


def doctor(platform: Platform) -> int:
    bad = False
    for item in platform.checks():
        mark = {True: "[ OK ]", False: "[FEHLT]", None: "[  ?  ]"}[item["ok"]]
        say(f"{mark} {item['title']}: {item['detail']}")
        if item["hint"]:
            say(f"         → {item['hint']}")
        bad = bad or item["ok"] is False
    return int(bad)


def show_log(platform: Platform) -> int:
    for name in ("start.log", "server.log"):
        try:
            lines = (platform.state_dir() / name).read_text("utf-8", "replace").splitlines()[-40:]
        except OSError:
            continue
        say("\n".join(lines))
    return 0


def setup_debian(platform: Platform) -> int:
    """Richtet Debian ein. Eine vorhandene Installation bleibt erhalten."""
    if platform.container_rootfs():
        say("Debian ist schon vorhanden.")
    else:
        say("Debian wird geladen (etwa 50 MB) …")
        if subprocess.run(["proot-distro", "install", "--name", "debian", "debian:13"], stdin=subprocess.DEVNULL).returncode:
            raise UserError("Debian konnte nicht geladen werden.",
                            "Prüfe die Internetverbindung und starte install.sh noch einmal.")
    probe = platform.run_debian(["dpkg", "-s", *DEBIAN_PACKAGES], timeout=120)
    if probe.returncode:
        say("Debian lädt die Grundprogramme (dauert einige Minuten) …")
        env = {"DEBIAN_FRONTEND": "noninteractive", "LC_ALL": "C.UTF-8"}
        for argv in (["apt-get", "update"],
                     ["apt-get", "install", "-y", "--no-install-recommends", *DEBIAN_PACKAGES]):
            if subprocess.run(platform.debian_command(argv, cwd="/", env=env), stdin=subprocess.DEVNULL).returncode:
                raise UserError("Debian konnte die Grundprogramme nicht laden.",
                                "Prüfe Internet und freien Speicher, dann starte install.sh noch einmal.")
    if platform.run_debian(["test", "-d", "/TabDesk/Downloads"], timeout=60).returncode:
        raise UserError("Debian sieht deinen TabDesk-Ordner nicht.", "Prüfe den Speicherzugriff und starte install.sh noch einmal.")
    say("Debian ist bereit und sieht deinen TabDesk-Ordner.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="tabdesk", description="TabDesk starten und verwalten.")
    parser.add_argument("befehl", nargs="?", default="start",
                        choices=["start", "stop", "restart", "status", "check", "log", "version", "serve", "setup-folders", "setup-debian"],
                        help="start (Standard), stop, restart, status, check (Systemcheck), log, version")
    command = parser.parse_args(argv).befehl
    platform = detect()
    os.umask(0o077)
    try:
        if command == "version":
            say(f"TabDesk {__version__}")
            return 0
        if command == "serve":
            return serve(platform)
        if command == "log":
            return show_log(platform)
        if command == "check":
            return doctor(platform)
        if command == "setup-folders":
            root, _ = config.prepare(platform)
            say(f"Deine Ordner liegen in {root}")
            return 0
        if command == "setup-debian":
            return setup_debian(platform)
        state = platform.state_dir()
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        auth = Auth(state)
        if command == "status":
            version = running_version(auth)
            say(f"TabDesk {version} läuft." if version else "TabDesk läuft nicht.")
            return 0 if version else 1
        if command == "stop":
            return stop(platform, auth)
        if command == "restart":
            stop(platform, auth, quiet=True)
        return start(platform, auth)
    except UserError as exc:
        print(f"\nFehler: {exc.message}\nLösung: {exc.hint}", file=sys.stderr)
        return 1
    except (OSError, subprocess.TimeoutExpired) as exc:
        print(f"\nFehler: {exc}\nLösung: Starte install.sh noch einmal.", file=sys.stderr)
        return 1
