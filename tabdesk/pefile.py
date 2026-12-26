"""Liest aus Windows-Dateien, was TabDesk zum Starten wissen muss. Führt dabei nichts aus."""

from __future__ import annotations

import re
import struct
from pathlib import Path

from .errors import UserError

STARTABLE = ("exe", "msi", "bat", "cmd")
_MACHINES = {0x14C: "x86", 0x8664: "x64", 0xAA64: "arm64"}


def look(path: Path) -> dict:
    """{type, machine, net, anycpu, gui}. Wirft einen UserError, wenn die Datei hier nicht laufen kann."""
    ending = path.name.rsplit(".", 1)[-1].lower() if "." in path.name else ""
    if ending in ("bat", "cmd"):
        return {"type": "bat", "machine": "x64", "net": False, "anycpu": False, "gui": False}
    if ending not in STARTABLE:
        raise UserError("Das ist kein Windows-Programm.", "Windows-Programme enden auf .exe, .msi, .bat oder .cmd.", code="no_windows")
    with open(path, "rb") as handle:
        head = handle.read(4096)
        if ending == "msi":
            if head[:8] != b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":
                raise broken()
            return {"type": "msi", "machine": "x64", "net": False, "anycpu": False, "gui": True}
        if head[:2] != b"MZ" or len(head) < 64:
            raise broken()
        start = struct.unpack_from("<I", head, 60)[0]
        handle.seek(start)
        pe = handle.read(4096)
        if pe[:2] == b"NE":
            raise UserError("Dieses Programm ist für sehr altes Windows (16 Bit).", "Solche Programme gehen auf dem Tablet nicht. Suche nach einer neueren Version.", code="no_windows")
        if pe[:4] != b"PE\0\0":
            raise UserError("Das ist ein DOS-Programm, keines für Windows.", "Dafür gibt es im Katalog unter „Programme“ das Programm DOSBox.", code="no_windows")
        try:
            return _pe(handle, pe)
        except struct.error:
            raise broken() from None


def broken() -> UserError:
    return UserError("Diese Datei ist beschädigt oder unvollständig.", "Lade sie noch einmal herunter.", code="no_windows")


def _pe(handle, pe: bytes) -> dict:
    machine, sections, optional = struct.unpack_from("<HH12xH", pe, 4)
    if struct.unpack_from("<H", pe, 22)[0] & 0x2000:
        raise UserError("Das ist nur ein Baustein (DLL), kein Programm.", "Suche im selben Ordner nach der eigentlichen .exe-Datei.", code="no_windows")
    if machine not in _MACHINES:
        raise UserError("Dieses Programm ist für einen Prozessor gebaut, den TabDesk nicht nachbilden kann.", "Suche nach einer Version für „x64“, „x86“ oder „ARM64“.", code="no_windows")
    wide = struct.unpack_from("<H", pe, 24)[0] == 0x20B
    subsystem = struct.unpack_from("<H", pe, 24 + 68)[0]
    if subsystem == 1:
        raise UserError("Das ist ein Windows-Treiber.", "Treiber gehen auf dem Tablet nicht.", code="no_windows")
    count = struct.unpack_from("<I", pe, 24 + (108 if wide else 92))[0]
    flags = 0
    where = struct.unpack_from("<I", pe, 24 + (112 if wide else 96) + 14 * 8)[0] if count > 14 else 0
    if where:  # .NET: Die Angaben dazu stehen in einem eigenen Kopf
        for i in range(sections):
            size, address, raw_size, raw = struct.unpack_from("<IIII", pe, 24 + optional + i * 40 + 8)
            if address <= where < address + max(size, raw_size):
                handle.seek(raw + where - address + 16)
                flags = struct.unpack("<I", handle.read(4))[0]
    return {"type": "exe", "machine": _MACHINES[machine], "net": bool(where), "gui": subsystem != 3,
            # „AnyCPU“: läuft als 32-Bit und als 64-Bit
            "anycpu": bool(where) and machine == 0x14C and bool(flags & 1) and not flags & 2}


def describe(info: dict) -> str:
    if info["type"] == "msi":
        return "Windows-Installationspaket"
    if info["type"] == "bat":
        return "Windows-Befehlsdatei"
    bits = {"x86": "32 Bit", "x64": "64 Bit", "arm64": "für ARM64, läuft ohne Übersetzer"}[info["machine"]]
    if info["anycpu"]:
        bits = "32 oder 64 Bit"
    return ("Windows-Programm" if info["gui"] else "Windows-Programm ohne eigenes Fenster") + (" mit .NET, " if info["net"] else ", ") + bits


def shortcut(data: bytes) -> dict | None:
    """Ziel, Arbeitsordner und Angaben aus einer Windows-Verknüpfung (.lnk). None, wenn kein Ziel darin steht."""
    try:
        size, flags = struct.unpack_from("<I16xI", data, 0)
        if size != 0x4C:
            return None
        at = size
        if flags & 1:
            at += 2 + struct.unpack_from("<H", data, at)[0]
        target = ""
        if flags & 2:
            total, header, kind, _, base = struct.unpack_from("<IIIII", data, at)
            if kind & 1:
                if header >= 0x24:
                    wide = at + struct.unpack_from("<I", data, at + 0x1C)[0]
                    target = re.split(r"\0", data[wide:at + total].decode("utf-16-le", "ignore"), maxsplit=1)[0]
                else:
                    target = data[at + base:at + total].split(b"\0", 1)[0].decode("cp1252", "replace")
            at += total
        texts = {}
        for bit, name in ((4, "about"), (8, "relative"), (16, "folder"), (32, "args"), (64, "icon")):
            if flags & bit:
                length = struct.unpack_from("<H", data, at)[0]
                at += 2
                step = 2 if flags & 0x80 else 1
                texts[name] = data[at:at + length * step].decode("utf-16-le" if step == 2 else "cp1252", "replace").split("\0", 1)[0]
                at += length * step
    except struct.error:
        return None
    return {"target": target, "folder": texts.get("folder", ""), "args": texts.get("args", "")} if re.match(r"(?i)[a-z]:\\", target) else None
