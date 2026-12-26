"""Ton: PulseAudio in Termux, von Debian aus über eine Datei erreichbar.

Läuft unabhängig vom Linux-Desktop. So lässt sich der Ton auch prüfen, wenn der Desktop nicht startet.
"""

from __future__ import annotations

import json
import logging
import math
import os
import struct
import subprocess
import threading
import time
import wave
from pathlib import Path
from typing import Callable

from .config import write_private
from .errors import UserError
from .platforms import Platform
from .runner import Run, Runner, Step, strip_ansi
from .x11session import answers

log = logging.getLogger("tabdesk")
START = 8  # Sekunden, die PulseAudio zum Starten hat
PLAY = 8  # ein Testton dauert eine Sekunde, eine hängende Ausgabe ewig


class Sound:
    def __init__(self, platform: Platform, state: Path, runner: Runner, settings):
        self.platform, self.runner, self.settings = platform, runner, settings
        self.choice, self.tone = state / "ton.json", state / "ton.wav"
        self.lock = threading.Lock()
        self.notes: list[str] = []  # was beim letzten Versuch passiert ist, für den Bericht

    def available(self) -> bool:
        return self.platform.has_sound_server() and self.platform.debian_has("paplay")

    def wanted(self) -> bool:
        return self.settings.load()["sound"] != "aus" and self.available()

    def env(self) -> dict[str, str]:
        return self.platform.sound_env() if self.wanted() else {}

    def _chosen(self, count: int) -> int:
        try:
            value = json.loads(self.choice.read_text("utf-8"))["variant"]
            return value if type(value) is int and 0 <= value < count else 0
        except (OSError, ValueError, KeyError, TypeError):
            return 0

    def running(self) -> Run | None:
        return next((r for r in self.runner.active() if r.kind == "sound" and not r.stopping), None)

    def stop(self) -> None:
        for run in self.runner.active():
            if run.kind == "sound":
                self.runner.stop(run.id, wait=True)

    def _serve(self, title: str, command: list[str]) -> Run | None:
        """Startet PulseAudio mit einem Ausgabeweg. None, wenn der hier nicht geht."""
        self.stop()
        socket = self.platform.sound_socket()
        socket.unlink(missing_ok=True)
        run = self.runner.start(Run("Ton", "sound", [Step("Start", command)]))
        until = time.monotonic() + START
        while not run.done.is_set() and time.monotonic() < until:
            if answers(str(socket)):
                return run
            time.sleep(0.1)
        self._note(title, "startet nicht", run)
        self.runner.stop(run.id, wait=True)
        return None

    def _note(self, title: str, text: str, run: Run | None = None) -> None:
        self.notes.append(f"Ton über {title}: {text}")
        if run:
            self.notes += ["  " + line for line in strip_ansi(bytes(run.data[-3000:])).decode("utf-8", "replace").splitlines()[-8:]]
        log.info("%s", self.notes[-1])

    def _order(self, first: int, count: int) -> list[int]:
        return [(first + i) % count for i in range(count)]

    def ensure(self, needed: Callable[[], bool], debian: bool = True) -> None:
        """Startet den Ton, solange ihn jemand braucht. Klappt es nicht, läuft alles andere trotzdem."""
        if not (self.wanted() if debian else self.settings.load()["sound"] != "aus" and self.platform.has_sound_server()):
            return
        with self.lock:
            if self.running() or not needed():
                return
            servers = self.platform.sound_servers()
            self.notes = []
            for i in self._order(self._chosen(len(servers)), len(servers)):
                served = self._serve(*servers[i])
                if not needed():  # inzwischen wurde der Desktop beendet
                    return self.stop()
                if served:
                    return self._note(servers[i][0], "läuft")
            log.error("Kein Ton möglich: %s", self.notes)

    def _write_tone(self) -> None:
        rate = 22050
        with wave.open(str(self.tone), "wb") as out:
            out.setparams((1, 2, rate, 0, "NONE", ""))
            for tone in (523, 659, 784):
                out.writeframes(b"".join(struct.pack("<h", int(16000 * math.sin(2 * math.pi * tone * i / rate) * min(1, i / 400, (rate // 3 - i) / 2000))) for i in range(rate // 3)))

    def _play(self) -> str:
        """Spielt den Testton direkt in Termux. Leerer Text heißt: Android hat ihn angenommen."""
        env = {**os.environ, "PULSE_SERVER": f"unix:{self.platform.sound_socket()}"}
        try:
            done = subprocess.run([self.platform.sound_player(), str(self.tone)], capture_output=True, text=True, timeout=PLAY, stdin=subprocess.DEVNULL, env=env)
        except subprocess.TimeoutExpired:
            return "nimmt den Ton an, spielt ihn aber nie ab"
        except OSError as exc:
            return f"Abspielprogramm fehlt ({exc.strerror})"
        return "" if done.returncode == 0 else f"Fehler beim Abspielen: {done.stderr.strip()[-300:]}"

    def test(self, other: bool = False, keep: bool = False) -> dict:
        """Spielt einen Dreiklang. other: mit dem nächsten Ausgabeweg, weil nichts zu hören war."""
        if not self.wanted():
            raise UserError("Der Ton ist ausgeschaltet oder noch nicht eingerichtet.", "Sieh im Fenster „Linux-Desktop“ nach.", 409, "sound")
        with self.lock:
            servers = self.platform.sound_servers()
            first = (self._chosen(len(servers)) + (1 if other else 0)) % len(servers)
            self.notes = []
            self._write_tone()
            try:
                for i in self._order(first, len(servers)):
                    title, command = servers[i]
                    run = self._serve(title, command)
                    if not run:
                        continue
                    if problem := self._play():
                        self._note(title, problem, run)
                        continue
                    self._note(title, "abgespielt")
                    write_private(self.choice, json.dumps({"variant": i}))
                    self._bridge()
                    return {"variant": i + 1, "of": len(servers), "title": title, "text": self.report()}
                raise UserError("Android nimmt von Termux keinen Ton an.", "TabDesk hat alle Ausgabewege probiert. Kopiere den Bericht und schicke ihn weiter.", 409, "sound", text=self.report())
            finally:
                if not keep:
                    self.stop()

    def _bridge(self) -> None:
        """Kommen Linux-Programme an den Ton heran? Ohne noch einen Ton zu spielen."""
        try:
            done = self.platform.run_debian(["pactl", "info"], timeout=30, cwd="/", env=self.platform.sound_env())
            problem = done.stderr.strip()[-300:] if done.returncode else ""
        except subprocess.TimeoutExpired:
            problem = "keine Antwort nach 30 Sekunden"
        if problem:
            self._note("Debian", problem)
            raise UserError("Das Tablet spielt Ton ab, aber Debian erreicht ihn nicht.", "Kopiere den Bericht und schicke ihn weiter.", 409, "sound", text=self.report())
        self._note("Debian", "verbunden")

    def report(self) -> str:
        return "\n".join(self.notes or ["Ton: noch nicht benutzt"])
