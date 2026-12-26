"""Rüstet in Wine Windows-Funktionen nach, die ihm fehlen.

Manche Programme prüfen beim Start selbst, ob es alle Funktionen gibt, und brechen sonst mit
„The procedure entry point … could not be located“ ab. Die Funktionen hier gibt es in Wine schon in einer einfacheren Form:
Die Transacted-Fassungen haben hinten zwei Angaben mehr. Ein winziges Stück Code leitet sie dorthin weiter.
Eine echte Transaktion gibt es damit nicht, jede Änderung an der Registrierung gilt sofort.
"""

from __future__ import annotations

import os
import shutil
import struct
from pathlib import Path

MARK = b".tabdesk"
# neue Funktion: (vorhandene Funktion, deren Zahl an Angaben, eigene Zahl an Angaben)
WANTED = {
    "RegOpenKeyTransactedW": ("RegOpenKeyExW", 5, 7), "RegOpenKeyTransactedA": ("RegOpenKeyExA", 5, 7),
    "RegDeleteKeyTransactedW": ("RegDeleteKeyExW", 4, 6), "RegDeleteKeyTransactedA": ("RegDeleteKeyExA", 4, 6),
}


class Unsuitable(Exception):
    """Diese Datei sieht anders aus als erwartet. Dann bleibt sie, wie sie ist."""


def extend(data: bytes) -> bytes | None:
    """advapi32.dll von Wine mit den fehlenden Funktionen. None, wenn nichts zu tun ist."""
    try:
        return _extend(data)
    except (struct.error, IndexError, ValueError) as error:
        raise Unsuitable(str(error)) from None


def _extend(data: bytes) -> bytes | None:
    pe = struct.unpack_from("<I", data, 60)[0]
    machine, count, optional = struct.unpack_from("<HH12xH", data, pe + 4)
    if data[pe:pe + 4] != b"PE\0\0" or machine not in (0x14C, 0xAA64, 0xA64E, 0x8664):
        raise Unsuitable("kein bekannter Prozessor")
    wide = struct.unpack_from("<H", data, pe + 24)[0] == 0x20B
    align, file_align = struct.unpack_from("<II", data, pe + 56)
    table = pe + 24 + optional
    sections = [struct.unpack_from("<8sIIII", data, table + i * 40) for i in range(count)]
    end = table + count * 40
    if any(s[0].startswith(MARK) for s in sections):
        return None
    if end + 40 > min(s[4] for s in sections if s[4]) or any(data[end:end + 40]):
        raise Unsuitable("kein Platz für einen weiteren Abschnitt")

    def at(rva: int) -> int:
        for _, _, start, size, raw in sections:
            if start <= rva < start + size:
                return raw + rva - start
        raise ValueError(f"Adresse {rva:#x} liegt außerhalb")

    export = at(struct.unpack_from("<I", data, pe + 24 + (112 if wide else 96))[0])
    if machine in (0xAA64, 0xA64E):  # Die sichtbare Tabelle gilt für ARM-Programme, Intel-Programme bekommen eine zweite.
        export = _other(data, export, sections)
    base, functions, named, f_rva, n_rva, o_rva = struct.unpack_from("<IIIIII", data, export + 16)
    text = lambda rva: data[at(rva):data.index(b"\0", at(rva))].decode("ascii")  # noqa: E731
    names = {text(rva): (rva, ordinal) for rva, ordinal in zip(struct.unpack_from(f"<{named}I", data, at(n_rva)), struct.unpack_from(f"<{named}H", data, at(o_rva)))}
    missing = {name: how for name, how in WANTED.items() if name not in names and how[0] in names}
    if not missing:
        return None
    # Beim Laden für Intel-Programme ändert Wine einzelne Einträge der Funktionsliste. Deshalb bleibt sie an ihrem Platz und
    # wächst in die Namensliste hinein, die direkt dahinter liegt und in den neuen Abschnitt umzieht.
    if n_rva != f_rva + functions * 4 or named < len(missing):
        raise Unsuitable("Export-Tabelle ist anders aufgebaut")

    start = max((s[2] + max(s[1], s[3]) + align - 1) // align * align for s in sections)
    body, new, code = bytearray(), dict(names), []
    for i, (name, (target, given, own)) in enumerate(missing.items()):
        goal = struct.unpack_from("<I", data, at(f_rva) + names[target][1] * 4)[0]
        code.append(start + len(body))
        if machine == 0x14C:  # stdcall: Die gerufene Funktion räumt auf, deshalb eigener Rahmen
            body += (b"\xff\x74\x24" + bytes([given * 4])) * given  # letzte Angabe zuerst, der Stapel rückt jedes Mal nach
            body += b"\xe8" + struct.pack("<i", goal - (start + len(body) + 5)) + b"\xc2" + struct.pack("<H", own * 4)
        else:  # x64: Überzählige Angaben stören nicht
            body += b"\xe9" + struct.pack("<i", goal - (start + len(body) + 5))
        body += b"\xcc" * (-len(body) % 16)
        new[name] = (0, functions + i)
    for name in missing:
        new[name] = (start + len(body), new[name][1])
        body += name.encode() + b"\0"
    body += b"\0" * (-len(body) % 4)
    order = sorted(new)
    names_at = start + len(body)
    body += b"".join(struct.pack("<I", new[n][0]) for n in order)
    ordinals_at = start + len(body)
    body += b"".join(struct.pack("<H", new[n][1]) for n in order)

    out = bytearray(data)
    out += b"\0" * (-len(out) % file_align)
    raw = len(out)
    out += body + b"\0" * (-len(body) % file_align)
    struct.pack_into("<IIIIII", out, export + 16, base, functions + len(missing), len(new), f_rva, names_at, ordinals_at)
    for i, address in enumerate(code):
        struct.pack_into("<I", out, at(f_rva) + (functions + i) * 4, address)
    struct.pack_into("<8sIIII12xI", out, end, MARK, len(body), start, len(out) - raw, raw, 0x60000020)
    struct.pack_into("<H", out, pe + 6, count + 1)
    struct.pack_into("<I", out, pe + 80, (start + len(body) + align - 1) // align * align)  # SizeOfImage
    return bytes(out)


def _other(data: bytes, export: int, sections: list[tuple]) -> int:
    """Stelle der Export-Tabelle für Intel-Programme. Sie nennt denselben Dateinamen und ähnlich viele Funktionen."""
    functions = struct.unpack_from("<I", data, export + 20)[0]
    for _, _, start, size, raw in sections:
        found = data.find(b"advapi32.dll\0", raw, raw + size)
        while found >= 0:
            name = struct.pack("<I", start + found - raw)
            place = data.find(name)
            while place >= 0:
                if place - 12 != export and struct.unpack_from("<I", data, place + 8)[0] == functions:
                    return place - 12
                place = data.find(name, place + 1)
            found = data.find(b"advapi32.dll\0", found + 1, raw + size)
    raise Unsuitable("keine Export-Tabelle für Intel-Programme")


def apply(home: Path) -> list[str]:
    """Rüstet das installierte Wine nach und nennt, was sich geändert hat. Nach jedem Update von Wine nötig."""
    done = []
    for folder in ("i386-windows", "aarch64-windows"):
        file = home / "lib/wine" / folder / "advapi32.dll"
        if not file.exists():
            continue
        new = extend(file.read_bytes())
        if new is None:
            continue
        keep, fresh = file.with_name("advapi32.dll.tabdesk-original"), file.with_name("advapi32.dll.tabdesk-neu")
        fresh.write_bytes(new)
        os.chmod(fresh, file.stat().st_mode & 0o777)
        shutil.copy2(file, keep)
        os.replace(fresh, file)
        done.append(folder)
    return done


def undo(home: Path) -> None:
    for keep in (home / "lib/wine").glob("*/advapi32.dll.tabdesk-original"):
        os.replace(keep, keep.with_name("advapi32.dll"))
