"""Fragt einen X-Server, ob der Desktop wirklich da ist: Fensterverwaltung, Fenster, Bild.

Spricht das X11-Protokoll direkt, damit in Termux keine weiteren Pakete nötig sind.
"""

from __future__ import annotations

import socket
import struct


class _X:
    def __init__(self, path: str, timeout: float):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(timeout)
        try:
            self.sock.connect(path)
            self.sock.sendall(struct.pack("<BxHHHHxx", ord("l"), 11, 0, 0, 0))
            ok, length = struct.unpack("<BxHHH", self._read(8))[0::3]
            data = self._read(length * 4)
            if ok != 1:
                raise OSError("X-Server lehnt die Verbindung ab")
            vendor, formats = struct.unpack("<H", data[16:18])[0], data[21]
            screen = 32 + (vendor + 3) // 4 * 4 + formats * 8
            self.root = struct.unpack("<I", data[screen:screen + 4])[0]
        except BaseException:
            self.sock.close()
            raise

    def _read(self, count: int) -> bytes:
        data = bytearray()
        while len(data) < count:
            chunk = self.sock.recv(min(1 << 16, count - len(data)))
            if not chunk:
                raise OSError("X-Server hat die Verbindung beendet")
            data += chunk
        return bytes(data)

    def ask(self, opcode: int, detail: int, body: bytes) -> tuple[bytes, bytes] | None:
        """Schickt eine Anfrage und liefert (Kopf, Daten), oder None bei einem X-Fehler."""
        self.sock.sendall(struct.pack("<BBH", opcode, detail, 1 + len(body) // 4) + body)
        while True:
            head = self._read(32)
            if head[0] == 0:
                return None
            if head[0] == 1:
                return head, self._read(struct.unpack("<I", head[4:8])[0] * 4)

    def prop(self, window: int, name: str) -> bytes:
        text = name.encode()
        found = self.ask(16, 1, struct.pack("<Hxx", len(text)) + text + b"\0" * (-len(text) % 4))  # InternAtom, nur vorhandene
        atom = struct.unpack("<I", found[0][8:12])[0] if found else 0
        value = self.ask(20, 0, struct.pack("<IIIII", window, atom, 0, 0, 4096)) if atom else None
        return value[1] if value else b""


def look(path: str, rows: int = 24, timeout: float = 5) -> dict | None:
    """Zustand des Bildschirms, oder None, wenn der X-Server nicht antwortet.

    wm: Fensterverwaltung läuft, windows: Zahl der Fenster (auch Leiste und Hintergrund),
    black: Anteil schwarzer Bildpunkte in einigen Stichproben.
    """
    try:
        x = _X(path, timeout)
    except (OSError, struct.error, IndexError):
        return None
    try:
        size = x.ask(14, 0, struct.pack("<I", x.root))
        width, height = struct.unpack("<HH", size[0][16:20])
        result = {"width": width, "height": height, "wm": bool(x.prop(x.root, "_NET_SUPPORTING_WM_CHECK")), "windows": len(x.prop(x.root, "_NET_CLIENT_LIST")) // 4, "black": None}
        dark = total = 0
        for i in range(rows):
            line = x.ask(73, 2, struct.pack("<IhhHHI", x.root, 0, (2 * i + 1) * height // (2 * rows), width, 1, 0xFFFFFF))
            if line is None or len(line[1]) < width * 4:
                break  # andere Farbtiefe: lieber keine Angabe
            points = struct.unpack(f"<{width}I", line[1][:width * 4])
            dark += sum(not p & 0xFFFFFF for p in points)
            total += width
        if total:
            result["black"] = round(dark / total, 3)
        return result
    except (OSError, struct.error, TypeError):
        return None
    finally:
        x.sock.close()


class Keyboard:
    """Gibt Windows-Programmen die Tastatur zurück.

    Schließt sich in Wine ein Dialog, landet die Tastatur bei der Wine-Leiste und bleibt dort, auch wenn das Programm
    längst ein neues Fenster zeigt. Dann kommt kein Tastendruck mehr an.
    """

    def __init__(self, path: str):
        self.path, self.x, self.lost = path, None, 0

    def _tree(self, window: int) -> tuple[int, list[int]]:
        head, data = self.x.ask(15, 0, struct.pack("<I", window))
        return struct.unpack("<I", head[12:16])[0], list(struct.unpack(f"<{len(data) // 4}I", data))

    def _program(self, window: int) -> str:
        return self.x.prop(window, "WM_CLASS").split(b"\0")[0].decode("latin-1").lower()

    def _shown(self, window: int) -> bool:
        state, size = self.x.ask(3, 0, struct.pack("<I", window)), self.x.ask(14, 0, struct.pack("<I", window))
        return bool(state and size) and state[0][26] == 2 and min(struct.unpack("<HH", size[0][16:20])) > 1

    def target(self) -> int | None:
        """Fenster, das die Tastatur haben sollte. None, wenn alles stimmt."""
        focus = struct.unpack("<I", self.x.ask(43, 0, b"")[0][8:12])[0]
        if focus < 2 or focus == self.x.root or self._program(focus) != "explorer.exe":
            return None
        parent, inside = self._tree(focus)
        windows = inside if parent == self.x.root else self._tree(parent)[1]
        # Die Leiste ist das älteste sichtbare Fenster von Wine selbst und hat deshalb die kleinste Nummer.
        bar = min((w for w in windows if self._shown(w) and self._program(w) == "explorer.exe"), default=0)
        for window in reversed(windows):  # oberstes zuerst
            if window == focus or not self._shown(window) or (name := self._program(window)) == "leiste.exe":
                continue
            if name == "explorer.exe":
                if window == bar:
                    continue
                return None  # das Startmenü: Das soll offen bleiben
            return window
        return None

    def check(self) -> bool:
        """Regelmäßig aufrufen. Greift erst ein, wenn der Fehler zweimal hintereinander besteht."""
        try:
            self.x = self.x or _X(self.path, 3)
            window = self.target()
            self.lost = self.lost + 1 if window else 0
            if self.lost < 2:
                return False
            self.lost = 0
            self.x.sock.sendall(struct.pack("<BBHII", 42, 2, 3, window, 0))
            self.x.ask(43, 0, b"")  # erst weiter, wenn der X-Server fertig ist
            return True
        except (OSError, struct.error, TypeError, IndexError):
            if self.x:
                self.x.sock.close()
            self.x = None
            return False
