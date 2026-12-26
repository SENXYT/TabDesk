"""Hält Windows am Laufen: Anzeige, Wine-Dienst und den Windows-Schreibtisch mit dem Knopf „Zurück zu TabDesk“.

Aufruf: winsession.py AUFTRAG (JSON), wie bei x11session.py, dazu
  server          Befehl für den X-Server, oder leer: Der Linux-Desktop läuft schon, Windows zeigt sich darin
  wineserver, wine, bar   Befehle für den Dienst, für Wine und für den Knopf
  plain           Umgebung „ohne 3D“, falls der Schreibtisch mit 3D hängt
  wanted          Datei, in die TabDesk die Größe schreibt, sobald ein Fenster gebraucht wird
  visible         Datei, die der Knopf anlegt, wenn er zu sehen ist
"""

import json
import os
import signal
import subprocess
import sys
import time

if not __package__:  # „python -I“ kennt den eigenen Ordner nicht
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    import x11probe
    from x11session import Session, answers, end, family
else:
    from . import x11probe
    from .x11session import Session, answers, end, family

BOOT = 240  # der erste Start nach einem Update von Wine kopiert viel
SHOW = 40  # so lange darf der Schreibtisch brauchen


def reachable(path: str, patience: float = 10) -> bool:
    """Antwortet die Anzeige? Ist das Tablet beschäftigt, dauert das schon einmal länger."""
    until = time.monotonic() + patience
    while not answers(path):
        if time.monotonic() > until:
            return False
        time.sleep(0.3)
    return True


class Windows(Session):
    def __init__(self, order: dict):
        super().__init__({**order, "attempts": []})
        self.save(stage="server", desktop="", plain=bool(order["is_plain"]), problem="")
        self.bar: subprocess.Popen | None = None

    def wine(self, *argv: str, patience: float = 60) -> bool:
        process = self.start([*self.order["wine"], *argv])
        try:
            return process.wait(patience) == 0
        except subprocess.TimeoutExpired:
            self.say(f"Wine hängt bei „{argv[0]}“. {self.details(family(process.pid))}")
            end(process)
            return False

    def show(self, size: str) -> None:
        """Öffnet den Windows-Schreibtisch in dieser Größe."""
        self.save(desktop="", problem="")
        if self.bar and self.bar.poll() is None:
            end(self.bar)
            time.sleep(2)  # Wine schließt den alten Schreibtisch erst nach einer Sekunde
        self.wine("reg", "add", r"HKCU\Software\Wine\Explorer\Desktops", "/v", "shell", "/d", size, "/f")
        for plain in ([True] if self.state["plain"] else [False, True]):
            if os.path.exists(self.order["visible"]):
                os.unlink(self.order["visible"])
            self.bar = self.start([*(["env", *self.order["plain"]] if plain else []), *self.order["wine"], *self.order["bar"]])
            until = time.monotonic() + self.order.get("show", SHOW)
            while time.monotonic() < until and self.bar.poll() is None:
                if os.path.exists(self.order["visible"]):
                    self.say(f"Der Windows-Schreibtisch ist da ({size}{', ohne 3D' if plain else ''}).", desktop=size, plain=plain, problem="")
                    return
                self.nap()
            if self.bar.poll() is None:
                self.say(f"Der Windows-Schreibtisch hängt{' auch ohne 3D' if plain else ''}. {self.details(family(self.bar.pid))}")
                end(self.bar)
            else:
                self.say(f"Der Windows-Schreibtisch ist gleich wieder zugegangen (Code {self.bar.returncode}).")
        self.save(desktop="", problem=size)

    def run(self) -> int:
        order, server = self.order, None
        if order["server"]:
            if not (server := self.serve()):
                return 1
        elif not reachable(order["socket"]):
            print("Der Linux-Desktop antwortet nicht.", flush=True)
            return 1
        keeper = self.start(order["wineserver"])
        self.say("Wine startet.", stage="wine")
        if not self.wine("wineboot", patience=BOOT):
            print("Wine startet nicht.", flush=True)
            return 1
        self.say("Windows ist bereit.", stage="ready", ready=round(time.monotonic() - self.begin, 1))
        done, keyboard = None, x11probe.Keyboard(order["socket"])
        while keeper.poll() is None and (server.poll() is None if server else reachable(order["socket"], 5)):
            try:
                with open(order["wanted"], encoding="utf-8") as handle:
                    wanted = json.load(handle)
            except (OSError, ValueError):
                wanted = None
            if wanted and wanted != done:
                done = wanted
                self.show(wanted["size"])
            elif self.state["desktop"] and self.bar.poll() is not None:
                self.save(desktop="")  # jemand hat den Schreibtisch über das Startmenü beendet
            if self.state["desktop"]:
                keyboard.check()
            self.nap()
            self.look_for_sign()
            if self.gone():
                return 1
        print("Wine hat sich beendet." if keeper.poll() is not None else "Die Anzeige hat sich beendet.", flush=True)
        return 1

    def close(self) -> None:
        """Bittet Wine um ein ordentliches Ende: Dabei speichert es die Registrierung."""
        try:
            subprocess.run([*self.order["wineserver"][:-2], "-k"], timeout=8, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired):
            pass


def main(argv: list[str]) -> int:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    session = Windows(json.loads(argv[0]))
    try:
        return session.run()
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if len(session.children) > (1 if session.order["server"] else 0):
            session.close()
        for child in reversed(session.children):
            if child.poll() is None:
                end(child)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
