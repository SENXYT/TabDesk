"""Programme in einem Terminal ausführen, Ausgabe sammeln und protokollieren."""

from __future__ import annotations

import base64
import fcntl
import json
import logging
import os
import pty
import re
import secrets
import select
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
from pathlib import Path
from typing import Callable

from . import procs
from .config import write_private
from .errors import UserError, from_os_error

log = logging.getLogger("tabdesk")

BUFFER = 512 * 1024
MAX_LOG = 10 * 1024 * 1024
KEEP_LOGS = 20
KEEP_RUNS = 30
_ANSI = re.compile(rb"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_URL = re.compile(rb"(https?)://(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]):(\d{2,5})(/[^\s'\"<>)\]]*)?")
# Viele Server nennen nur Rechner und Port: „listening on 127.0.0.1:8787“
_LISTEN = re.compile(rb"\b(?:listen\w*|serving|running|started|available)\b[^\n]{0,60}?(?:(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]|[ =\"]):|\bport[ =:]+)(\d{4,5})(?![\d.:])", re.I)
# Platzhalter im Befehl: Debian bekommt eine frische Umgebung, die Marke muss mit hinein.
RUN_ENV = f"{procs.MARK}={{run}}"
CHILD = str(Path(__file__).with_name("ptychild.py"))


def strip_ansi(data: bytes) -> bytes:
    return _ANSI.sub(b"", data).replace(b"\r\n", b"\n")


class Stopped(Exception):
    pass


class CommandFailed(Exception):
    def __init__(self, code: int):
        self.code = code


class Step:
    """Ein Schritt: entweder ein Befehl (Liste) oder eine Python-Funktion."""

    def __init__(self, title: str, action: list[str] | Callable[["Run"], None]):
        self.title = title
        self.action = action


class Run:
    def __init__(self, title: str, kind: str, steps: list[Step], *, program: str | None = None,
                 again: Callable[[], "Run"] | None = None, on_end: Callable[["Run"], None] | None = None,
                 on_start: Callable[["Run"], None] | None = None):
        self.id = secrets.token_hex(8)
        self.title, self.kind, self.steps, self.program = title, kind, steps, program
        self.again, self.on_end, self.on_start = again, on_end, on_start
        self.started = time.time()
        self.ended: float | None = None
        self.state = "running"
        self.code: int | None = None
        self.url: str | None = None
        self.step = ""
        self.extra: dict = {}
        self.data = bytearray()
        self.base = 0
        self.size = (24, 80)
        self.stopping = False
        self.master: int | None = None
        self.io = threading.Lock()
        self.logfile: Path | None = None
        self.logged = 0
        self.done = threading.Event()

    @property
    def total(self) -> int:
        return self.base + len(self.data)

    def summary(self) -> dict:
        return {"id": self.id, "title": self.title, "kind": self.kind, "program": self.program, "state": self.state,
                "started": self.started, "ended": self.ended, "code": self.code, "url": self.url, "step": self.step,
                "restart": self.again is not None, "log": self.logfile.name if self.logfile else None, **self.extra}


class Runner:
    def __init__(self, logs: Path, own_port: int = 0):
        self.logs = logs
        self.own_port = own_port
        self.runs: dict[str, Run] = {}
        self.changed = threading.Condition()
        self.apt = threading.Lock()
        self.rev = 0
        self.meter = procs.Meter()

    def recover(self) -> None:
        """Beendet, was ein abgestürzter Server zurückgelassen hat."""
        for file in self.logs.glob("*/*.json"):
            try:
                info = json.loads(file.read_text("utf-8"))
                if info["state"] == "running" and info["id"] not in self.runs:
                    procs.stop(info["id"])
                    write_private(file, json.dumps({**info, "state": "lost"}))
            except (OSError, ValueError, KeyError, TypeError):
                continue

    # --- Starten ------------------------------------------------------------------

    def start(self, run: Run) -> Run:
        folder = self.logs / (run.program or run.kind)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        run.logfile = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{run.id[:6]}.log"
        self._meta(run)
        self._trim_logs(folder)
        with self.changed:
            finished = [r for r in self.runs.values() if r.state != "running"]
            for old in finished[: max(0, len(finished) - KEEP_RUNS)]:
                del self.runs[old.id]
            self.runs[run.id] = run
        self._bump()
        threading.Thread(target=self._work, args=(run,), daemon=True).start()
        return run

    def _meta(self, run: Run) -> None:
        write_private(run.logfile.with_suffix(".json"), json.dumps(run.summary()))

    @staticmethod
    def _trim_logs(folder: Path) -> None:
        for old in sorted(folder.glob("*.json"))[:-KEEP_LOGS]:
            old.unlink(missing_ok=True)
            old.with_suffix(".log").unlink(missing_ok=True)

    def _bump(self) -> None:
        with self.changed:
            self.rev += 1
            self.changed.notify_all()

    def _work(self, run: Run) -> None:
        state = "error"
        try:
            if run.on_start:
                run.on_start(run)
            for step in run.steps:
                if run.stopping:
                    raise Stopped
                if len(run.steps) > 1:
                    run.step = step.title
                    self.write(run, f"\r\n\x1b[1;36m▶ {step.title}\x1b[0m\r\n".encode())
                    self._bump()
                if callable(step.action):
                    step.action(run)
                    run.code = 0
                elif "apt-get" in step.action:
                    # Debian erlaubt nur eine Installation zur gleichen Zeit.
                    self._wait_for_apt(run)
                    try:
                        run.code = self.execute(run, step.action)
                    finally:
                        self.apt.release()
                else:
                    run.code = self.execute(run, step.action)
                if run.stopping:
                    raise Stopped
                if run.code:
                    break
            else:
                state = "done"
        except Stopped:
            state = "stopped"
        except CommandFailed as exc:
            run.code = exc.code
        except UserError as exc:
            self.write(run, f"\r\n\x1b[1;31m{exc.message}\x1b[0m\r\n{exc.hint}\r\n".encode())
        except OSError as exc:
            err = from_os_error(exc)
            self.write(run, f"\r\n\x1b[1;31m{err.message}\x1b[0m\r\n{err.hint}\r\n".encode())
        except Exception:
            log.exception("Programm fehlgeschlagen: %s", run.title)
            self.write(run, "\r\nUnerwarteter Fehler. Einzelheiten: „tabdesk log“ in Termux.\r\n".encode())
        run.ended = time.time()
        try:
            if run.on_end:
                run.extra["ok"] = state == "done"
                run.on_end(run)
        except Exception:
            log.exception("Nacharbeit fehlgeschlagen: %s", run.title)
            state = "error"
        run.step = ""
        run.state = state
        self._meta(run)
        run.done.set()
        self._bump()

    def _wait_for_apt(self, run: Run) -> None:
        if self.apt.acquire(blocking=False):
            return
        self.write(run, "Wartet, bis eine andere Installation fertig ist …\r\n".encode())
        while not self.apt.acquire(timeout=0.5):
            if run.stopping:
                raise Stopped

    def execute(self, run: Run, argv: list[str]) -> int:
        master, slave = pty.openpty()
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", *run.size, 0, 0))
            env = {**os.environ, procs.MARK: run.id, "TERM": "xterm-256color"}
            argv = [f"{procs.MARK}={run.id}" if a == RUN_ENV else a for a in argv]
            process = subprocess.Popen([sys.executable, "-I", CHILD, *argv], stdin=slave, stdout=slave, stderr=slave,
                                       start_new_session=True, env=env)
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        with run.io:
            run.master = master
        try:
            while True:
                ready, _, _ = select.select([master], [], [], 0.2)
                if ready:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError:
                        chunk = b""
                    if chunk:
                        self.write(run, chunk)
                        continue
                    break
                if process.poll() is not None:
                    break
        finally:
            # Erst das Ende abwarten: Manche Programme (rm zum Beispiel) schließen ihre Ausgabe kurz vorher.
            # Wäre das Terminal dann schon weg, würde Linux sie mit SIGHUP abbrechen, und der Schritt gälte als gescheitert.
            try:
                process.wait(1)
            except subprocess.TimeoutExpired:
                pass
            with run.io:
                run.master = None
                os.close(master)
            # Hintergrundprozesse eines beendeten Programms nicht weiterlaufen lassen.
            procs.stop(run.id)
        return process.wait()

    def write(self, run: Run, chunk: bytes) -> None:
        if run.kind == "program" and not run.url:
            plain = strip_ansi(bytes(run.data[-200:]) + chunk)
            for match in _URL.finditer(plain):
                # Adresse kann am Ende noch abgeschnitten sein.
                if match.end() < len(plain) and int(match[2]) != self.own_port:
                    run.url = f"{match[1].decode()}://127.0.0.1:{match[2].decode()}{(match[3] or b'/').decode('ascii', 'ignore')}"
                    self.rev += 1
                    break
            else:
                match = _LISTEN.search(plain)
                if match and match.end() < len(plain) and 1024 <= int(match[1]) <= 65535 and int(match[1]) != self.own_port and b"://" not in match[0]:
                    run.url = f"http://127.0.0.1:{int(match[1])}/"
                    self.rev += 1
        with self.changed:
            run.data += chunk
            if len(run.data) > BUFFER * 1.25:
                cut = len(run.data) - BUFFER
                del run.data[:cut]
                run.base += cut
            self.changed.notify_all()
        if run.logged < MAX_LOG:
            with open(run.logfile, "ab") as handle:
                handle.write(chunk[: MAX_LOG - run.logged])
                run.logged += len(chunk)
                if run.logged >= MAX_LOG:
                    handle.write("\n[Protokoll gekürzt: mehr als 10 MB]\n".encode())

    # --- Bedienen ---------------------------------------------------------------------

    def get(self, run_id: str) -> Run:
        run = self.runs.get(run_id)
        if run is None:
            raise UserError("Dieses Programm läuft nicht mehr.", "Öffne „Laufende Programme“ und sieh dort nach.", 404, "not_found")
        return run

    def send(self, run_id: str, text: object) -> None:
        run = self.get(run_id)
        if not isinstance(text, str) or len(text) > 100_000:
            raise UserError("Diese Eingabe ist ungültig.")
        data = text.encode("utf-8", "replace")
        with run.io:
            while data:
                if run.master is None:
                    raise UserError("Das Programm nimmt gerade keine Eingaben an.", "Es ist schon beendet.", 409, "ended")
                # Liest das Programm nicht, würde write() sonst ewig warten.
                _, ready, _ = select.select([], [run.master], [], 3)
                if not ready:
                    raise UserError("Das Programm liest die Eingabe nicht.", "Warte kurz oder stoppe das Programm.", 409, "busy")
                data = data[os.write(run.master, data[:1024]):]

    def resize(self, run_id: str, rows: object, cols: object) -> None:
        run = self.get(run_id)
        if not all(type(v) is int and 2 <= v <= 1000 for v in (rows, cols)):
            raise UserError("Ungültige Größe.")
        run.size = (rows, cols)
        with run.io:
            if run.master is not None:
                fcntl.ioctl(run.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def stop(self, run_id: str, wait: bool = False) -> None:
        run = self.get(run_id)
        if run.state != "running":
            return
        run.stopping = True

        def work() -> None:
            # Eine Shell ignoriert SIGTERM, bei SIGHUP („Fenster zu“) räumt sie auf.
            first = signal.SIGHUP if run.kind == "terminal" else signal.SIGTERM
            # Wiederholen, falls das Programm in diesem Augenblick erst startet.
            for _ in range(20):
                procs.stop(run.id, first)
                if run.done.wait(0.3):
                    return
            log.error("Prozesse von %s ließen sich nicht beenden", run.title)

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        if wait:
            thread.join(8)
            run.done.wait(4)

    def restart(self, run_id: str) -> Run:
        run = self.get(run_id)
        if not run.again:
            raise UserError("Das lässt sich nicht neu starten.")
        self.stop(run_id, wait=True)
        if run.state == "running":
            raise UserError("Das Programm lässt sich nicht beenden.", "Starte das Tablet neu, wenn das so bleibt.", 409, "busy")
        return run.again()

    def forget(self, run_id: str) -> None:
        with self.changed:
            if self.get(run_id).state != "running":
                del self.runs[run_id]
        self._bump()

    def active(self, program: str | None = None) -> list[Run]:
        return [r for r in list(self.runs.values()) if r.state == "running" and program in (None, r.program)]

    def stop_all(self) -> None:
        threads = [threading.Thread(target=self.stop, args=(r.id, True)) for r in self.active()]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)

    def poll(self, seen: object, rev: object, timeout: float = 20) -> dict:
        """Wartet, bis es neue Ausgaben oder Änderungen gibt. Eine Anfrage für alle Fenster."""
        seen = {k: v for k, v in seen.items() if type(v) is int and v >= 0} if isinstance(seen, dict) else {}

        def news() -> bool:
            return self.rev != rev or any(k not in self.runs or self.runs[k].total > v for k, v in seen.items())

        with self.changed:
            self.changed.wait_for(news, timeout)
        time.sleep(0.03)  # schnelle Ausgaben bündeln
        with self.changed:
            out, gone = {}, []
            for key, offset in seen.items():
                run = self.runs.get(key)
                if run is None:
                    gone.append(key)
                elif run.total > offset:
                    start = max(offset, run.base)
                    out[key] = {"from": start, "to": run.total, "data": base64.b64encode(run.data[start - run.base:]).decode()}
            return {"rev": self.rev, "runs": [r.summary() for r in self.runs.values()], "out": out, "gone": gone}

    # --- Gespeicherte Protokolle -----------------------------------------------------------

    def _log_folder(self, name: str) -> Path:
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*", name):
            raise UserError("Dieses Protokoll gibt es nicht.", status=404, code="not_found")
        return self.logs / name

    def list_logs(self, name: str) -> list[dict]:
        result = []
        for file in sorted(self._log_folder(name).glob("*.json"), reverse=True):
            try:
                info = json.loads(file.read_text("utf-8"))
                if info["state"] == "running" and info["id"] not in self.runs:
                    info["state"] = "lost"  # Server oder Tablet wurde beendet
                result.append({**info, "size": file.with_suffix(".log").stat().st_size if file.with_suffix(".log").exists() else 0})
            except (OSError, ValueError, KeyError):
                continue
        return result

    def read_log(self, name: str, file: str, limit: int = 1024 * 1024) -> dict:
        if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}\.log", file):
            raise UserError("Dieses Protokoll gibt es nicht.", status=404, code="not_found")
        path = self._log_folder(name) / file
        try:
            with open(path, "rb") as handle:
                size = handle.seek(0, 2)
                handle.seek(max(0, size - limit))
                data = handle.read()
        except FileNotFoundError:
            size, data = 0, b""
        return {"text": strip_ansi(data).decode("utf-8", "replace"), "truncated": size > limit}
