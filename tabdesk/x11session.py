"""Hält X-Server und XFCE zusammen: Endet einer, endet auch der andere.

Aufruf: x11session.py AUFTRAG (JSON)
  socket, limit   Anschluss des X-Servers und wie viele Sekunden er zum Starten hat
  server          Befehl für den X-Server
  attempts        Startarten für XFCE [{key, argv}]. Hängt eine, kommt die nächste.
  check           Befehl, der am Ende herausfindet, was hängt, wenn keine Startart klappt
  graphics        Befehl, der nach dem Start einmal prüft, ob 3D geht. Nur für den Bericht
  sign, back      Datei, die der Knopf „Zurück zu TabDesk“ anlegt, und der Befehl, der dann läuft
  state           Datei für den Fortschritt: TabDesk liest ihn dort, statt selbst nachzusehen
Läuft als eigenes Programm im Runner und braucht deshalb nur die Standardbibliothek.
"""

import json
import os
import signal
import socket
import subprocess
import sys
import time

if not __package__:  # „python -I“ kennt den eigenen Ordner nicht
    sys.path.append(os.path.dirname(os.path.abspath(__file__)))
    import x11probe
else:
    from . import x11probe

STALL = 25  # so viele Sekunden ohne Rechenarbeit heißen: hängt
PATIENCE = 150  # so lange darf eine Startart höchstens brauchen, solange sie arbeitet
DARK = 8  # nach so vielen Sekunden mit Fenstern gilt auch ein schwarzer Hintergrund als fertig


def answers(path: str) -> bool:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(1)
        try:
            sock.connect(path)
            return True
        except OSError:
            return False


def family(pid: int) -> dict[int, tuple[str, str, float]]:
    """Ein Prozess und alle seine Nachkommen: {pid: (Name, Zustand, Rechenzeit in Sekunden)}"""
    every, children = {}, {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as handle:
                    head, _, rest = handle.read().rpartition(")")
            except OSError:
                continue
            part = rest.split()
            every[int(name)] = (head.split("(", 1)[1], part[0], (int(part[11]) + int(part[12])) / os.sysconf("SC_CLK_TCK"))
            children.setdefault(int(part[1]), []).append(int(name))
    found, stack = {}, [pid]
    while stack:
        now = stack.pop()
        if now in every and now not in found:
            found[now] = every[now]
            stack += children.get(now, [])
    return found


def alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as handle:
            return handle.read().rpartition(")")[2].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def end(process: subprocess.Popen) -> None:
    """Beendet einen Prozess mit allen Nachkommen, erst freundlich, dann hart."""
    members = list(family(process.pid))
    for sig, patience in ((signal.SIGTERM, 3), (signal.SIGKILL, 2)):
        for pid in members:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        until = time.monotonic() + patience
        while time.monotonic() < until:
            if process.poll() is not None and not any(alive(pid) for pid in members):
                return
            time.sleep(0.1)


class Session:
    def __init__(self, order: dict):
        self.order, self.begin = order, time.monotonic()
        self.state = {"stage": "server", "attempt": "", "number": 0, "of": len(order["attempts"]), "ready": None, "frozen": 0}
        self.children: list[subprocess.Popen] = []
        self.woke = time.monotonic()
        self.missing = 0

    def say(self, text: str, **state) -> None:
        print(f"[{time.monotonic() - self.begin:5.1f} s] {text}", flush=True)
        self.save(**state)

    def save(self, **state) -> None:
        self.state.update(state)
        temp = self.order["state"] + ".neu"
        with open(temp, "w", encoding="utf-8") as handle:
            json.dump(self.state, handle)
        os.replace(temp, self.order["state"])

    def nap(self) -> None:
        """Kurz warten. Dauert das viel länger als bestellt, hat Android uns angehalten."""
        before = time.monotonic()
        time.sleep(0.4)
        lost = time.monotonic() - before - 0.4
        if lost > 3:
            self.say(f"Android hat TabDesk {lost:.0f} Sekunden lang angehalten.", frozen=round(self.state["frozen"] + lost))

    def look_for_sign(self) -> None:
        if os.path.lexists(self.order["sign"]):
            os.unlink(self.order["sign"])
            if self.order["back"]:
                subprocess.run(self.order["back"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)

    def start(self, argv: list[str]) -> subprocess.Popen:
        self.children.append(subprocess.Popen(argv))
        return self.children[-1]

    def attempt(self, server: subprocess.Popen, argv: list[str]) -> subprocess.Popen | None:
        """Startet XFCE und wartet, bis es zu sehen ist. None, wenn es hängt oder abbricht."""
        process = self.start(argv)
        begin = moved = time.monotonic()
        work, names, windows_since, frozen = 0.0, "", None, self.state["frozen"]
        while server.poll() is None:
            now = x11probe.look(self.order["socket"])
            if process.poll() is not None:
                self.say(f"XFCE hat sich gleich wieder beendet (Code {process.returncode}).")
                return None
            if now and now["wm"] and now["windows"]:
                windows_since = windows_since or time.monotonic()
                if now["black"] is None or now["black"] < 0.9 or time.monotonic() - windows_since > DARK:
                    return process
            members = family(process.pid)
            busy, seen = sum(m[2] for m in members.values()), ", ".join(sorted({m[0] for m in members.values()}))
            if seen != names:
                names = seen
                self.say(f"Läuft: {names}")
            if abs(busy - work) > 0.3 or self.state["frozen"] != frozen:
                work, moved, frozen = busy, time.monotonic(), self.state["frozen"]
            elif time.monotonic() - moved > self.order.get("stall", STALL):
                self.say(f"XFCE hängt: seit {time.monotonic() - moved:.0f} Sekunden keine Arbeit mehr. {self.details(members)}")
                break
            if time.monotonic() - begin > PATIENCE:
                self.say(f"XFCE ist nach {PATIENCE} Sekunden nicht fertig. {self.details(members)}")
                break
            self.nap()
        end(process)
        return None

    @staticmethod
    def details(members: dict[int, tuple[str, str, float]]) -> str:
        """Woran jeder Prozess gerade wartet. Vieles davon sperrt Android, dann fehlt es."""
        result = []
        for pid, (name, state, used) in members.items():
            parts = [f"{name} {state} {used:.1f}s"]
            try:
                with open(f"/proc/{pid}/maps", encoding="utf-8", errors="replace") as handle:
                    maps = handle.read()
                parts += [f"Fäden={len(os.listdir(f'/proc/{pid}/task'))}", *(["3D-Treiber geladen"] if "libgallium" in maps else [])]
            except OSError:
                pass
            for file in ("wchan", "syscall"):
                try:
                    with open(f"/proc/{pid}/{file}", encoding="utf-8") as handle:
                        value = handle.read().split(" ")[0].strip()
                    parts += [f"{file}={value}"] if value not in ("", "0") else []
                except OSError:
                    pass
            result.append(" ".join(parts))
        return "; ".join(result)

    def serve(self) -> subprocess.Popen | None:
        """Startet den X-Server und wartet, bis er antwortet."""
        order, path = self.order, self.order["socket"]
        # Der vorige Desktop braucht zum Beenden manchmal länger. Seine Anzeige darf nicht erst nach unserem Start aufräumen.
        until = time.monotonic() + order.get("patience", 15)
        while answers(path) and time.monotonic() < until:
            time.sleep(0.3)
        if answers(path):
            print("Es läuft schon ein X-Server mit dieser Nummer.", flush=True)
            return None
        # Reste nach einem harten Ende, zum Beispiel durch Android
        for left in (path, order["sign"], os.path.join(os.path.dirname(os.path.dirname(path)), f".X{path.rsplit('X', 1)[-1]}-lock")):
            try:
                os.unlink(left)
            except OSError:
                pass
        os.makedirs(os.path.dirname(path), mode=0o1777, exist_ok=True)
        server = self.start(order["server"])
        deadline = time.monotonic() + order["limit"]
        while not answers(path):
            if server.poll() is not None or time.monotonic() > deadline:
                print("Der X-Server ist nicht gestartet.", flush=True)
                return None
            time.sleep(0.2)
        self.say("Die Anzeige antwortet.")
        return server

    def gone(self) -> bool:
        """Ist die Anzeige unerreichbar, obwohl ihr Programm noch läuft? Dann startet auch kein Fenster mehr."""
        self.missing = 0 if os.path.exists(self.order["socket"]) else self.missing + 1
        if self.missing == 5:
            self.say("Die Verbindungsdatei der Anzeige ist verschwunden. Der Desktop beendet sich, damit er neu starten kann.")
        return self.missing >= 5

    def run(self) -> int:
        order = self.order
        self.save()
        server = self.serve()
        if not server:
            return 1
        session = None
        for number, attempt in enumerate(order["attempts"], 1):
            self.say(f"XFCE startet, Startart „{attempt['key']}“.", stage="xfce", attempt=attempt["key"], number=number)
            session = self.attempt(server, attempt["argv"])
            if session or server.poll() is not None:
                break
        if server.poll() is not None:
            print("Der X-Server hat sich beendet.", flush=True)
            return server.returncode or 1
        if not session:
            self.say("Keine Startart hat geklappt. TabDesk sucht die Ursache.", stage="check")
            self.check()
            print("XFCE startet nicht.", flush=True)
            return 1
        seconds = round(time.monotonic() - self.begin, 1)
        self.say(f"Der Linux-Desktop ist bereit nach {seconds} Sekunden.", stage="ready", ready=seconds)
        graphics, deadline = self.start(order["graphics"]), time.monotonic() + 30
        while server.poll() is None and session.poll() is None:
            if graphics and (graphics.poll() is not None or time.monotonic() > deadline):
                if graphics.returncode is None:
                    self.say("3D-Grafik hängt auf diesem Gerät. Programme, die sie brauchen, starten nicht.")
                    end(graphics)
                graphics = None
            self.nap()
            self.look_for_sign()
            if self.gone():
                return 1
        return next(c.returncode for c in (session, server) if c.returncode is not None)

    def check(self) -> None:
        process = self.start(self.order["check"])
        try:
            process.wait(45)
        except subprocess.TimeoutExpired:
            self.say(f"Die Prüfung hängt nach der letzten Zeile. {self.details(family(process.pid))}")
            end(process)


def main(argv: list[str]) -> int:
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    session = Session(json.loads(argv[0]))
    try:
        return session.run()
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        for child in reversed(session.children):
            if child.poll() is None:
                end(child)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
