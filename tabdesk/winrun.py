"""Startet ein Windows-Programm und wartet, bis wirklich alles davon beendet ist.

Aufruf: winrun.py ORDNER BEFEHL…
Viele Installationsprogramme starten sich selbst neu und beenden sich sofort. TabDesk würde sonst mitten in der
Installation aufräumen. Läuft als eigenes Programm im Runner und braucht deshalb nur die Standardbibliothek.
"""

import os
import subprocess
import sys
import time

MARK = "TABDESK_RUN"


def others(mark: bytes) -> bool:
    """Läuft noch ein anderer Prozess mit unserer Kennung?"""
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) in (os.getpid(), os.getppid()):
            continue
        try:
            with open(f"/proc/{name}/environ", "rb") as handle:
                if mark not in handle.read().split(b"\0"):
                    continue
            with open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as handle:
                if handle.read().rpartition(")")[2].split()[0] != "Z":
                    return True
        except (OSError, IndexError):
            continue
    return False


def main(argv: list[str]) -> int:
    try:
        process = subprocess.Popen(argv[1:], cwd=argv[0])
    except OSError as error:
        print(f"Wine lässt sich nicht starten: {error.strerror}", flush=True)
        return 127
    while True:
        try:
            code = process.wait()
            break
        except KeyboardInterrupt:  # Strg+C gilt dem Windows-Programm
            continue
    mark = f"{MARK}={os.environ.get(MARK, '')}".encode()
    time.sleep(0.5)
    while others(mark):
        time.sleep(0.7)
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
