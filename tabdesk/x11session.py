"""Hält X-Server und XFCE zusammen: Endet einer, endet auch der andere.

Aufruf: x11session.py SOCKET ZEITLIMIT ZEICHEN X-SERVER-BEFEHL… --- XFCE-BEFEHL… --- ZURÜCK-BEFEHL… [--- TON-BEFEHL…]…
ZEICHEN ist eine Datei, die der Knopf „Zurück zu TabDesk“ anlegt. Dann läuft der ZURÜCK-BEFEHL.
Von mehreren Ton-Befehlen läuft der erste, der nicht gleich wieder endet. Ohne Ton läuft der Desktop trotzdem.
Läuft als eigenes Programm im Runner und braucht deshalb nur die Standardbibliothek.
"""

import os
import signal
import socket
import subprocess
import sys
import time


def answers(path: str) -> bool:
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(1)
        try:
            sock.connect(path)
            return True
        except OSError:
            return False


def main(argv: list[str]) -> int:
    path, limit, sign = argv[0], float(argv[1]), argv[2]
    groups: list[list[str]] = [[]]
    for part in argv[3:]:
        if part == "---":
            groups.append([])
        else:
            groups[-1].append(part)
    server, session, back, *sounds = groups
    number = path.rsplit("X", 1)[-1]
    if answers(path):
        print("Es läuft schon ein X-Server mit dieser Nummer.", flush=True)
        return 1
    # Reste nach einem harten Ende, zum Beispiel durch Android
    for left in (path, sign, os.path.join(os.path.dirname(os.path.dirname(path)), f".X{number}-lock")):
        try:
            os.unlink(left)
        except OSError:
            pass
    os.makedirs(os.path.dirname(path), mode=0o1777, exist_ok=True)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    sound: subprocess.Popen | None = None
    sound_since = 0.0
    children = [subprocess.Popen(server)]
    try:
        deadline = time.monotonic() + limit
        while not answers(path):
            if children[0].poll() is not None or time.monotonic() > deadline:
                print("Der X-Server ist nicht gestartet.", flush=True)
                return children[0].poll() or 1
            time.sleep(0.2)
        children.append(subprocess.Popen(session))
        while all(c.poll() is None for c in children):
            if sounds and (sound is None or sound.poll() is not None):
                if sound and time.monotonic() - sound_since < 5:
                    print("Diese Tonausgabe geht nicht, TabDesk versucht eine andere." if len(sounds) > 1 else "Der Ton ist nicht verfügbar.", flush=True)
                    sounds.pop(0)
                if sounds:
                    try:
                        sound, sound_since = subprocess.Popen(sounds[0]), time.monotonic()
                    except OSError as exc:
                        print(f"Der Ton ist nicht verfügbar: {exc}", flush=True)
                        sounds.clear()
            time.sleep(0.4)
            if os.path.lexists(sign):
                os.unlink(sign)
                if back:
                    subprocess.run(back, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        return next(c.returncode for c in children if c.returncode is not None)
    finally:
        if sound:
            children.append(sound)
        for child in reversed(children):
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(3)
            except subprocess.TimeoutExpired:
                child.kill()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
