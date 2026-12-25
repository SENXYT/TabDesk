"""Archive sicher entpacken: kein Ausbruch aus dem Zielordner, keine Symlinks."""

from __future__ import annotations

import bz2
import gzip
import lzma
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import zipfile
import zlib
from pathlib import Path
from typing import Callable

from .errors import UserError
from .files import CHUNK, FileStore, Progress, safe_name, split_ext

MAX_ENTRIES = 200_000
_SINGLE = {".gz": gzip.open, ".bz2": bz2.open, ".xz": lzma.open}


def _target(base: Path, name: str) -> Path | None:
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if not parts or ".." in parts:
        return None
    return base.joinpath(*(safe_name(p) for p in parts))


def _broken() -> UserError:
    return UserError("Das Archiv ist beschädigt oder unvollständig.", "Lade die Datei noch einmal herunter.", code="broken_archive")


def _locked(wrong: bool = False) -> UserError:
    return UserError("Das Passwort stimmt nicht." if wrong else "Das Archiv ist mit einem Passwort geschützt.", "Gib das Passwort ein.", 409, "encrypted")


def extract(store: FileStore, archive: Path, progress: Progress, seven_zip: Callable[[], str], password: str = "", scratch: Path | None = None) -> str:
    """Entpackt in einen neuen Ordner neben dem Archiv. seven_zip liefert das Programm 7-Zip und installiert es bei Bedarf."""
    stem, ext = split_ext(archive.name)
    ext = ext.lower()
    with open(archive, "rb") as handle:
        head = handle.read(8)
    # Der Inhalt zählt, nicht die Endung.
    packed = head.startswith((b"7z\xbc\xaf\x27\x1c", b"Rar!\x1a\x07")) or ext in (".7z", ".rar")
    if packed and (part := re.fullmatch(r"(?i)(.+)\.part(\d+)", stem)):
        # Mehrteilig: 7-Zip will den ersten Teil, egal welchen man antippt.
        stem, first = part[1], archive.with_name(f"{part[1]}.part{1:0{len(part[2])}d}{archive.suffix}")
        archive = first if first.is_file() else archive
    tool = seven_zip() if packed or password else ""
    out = store.free_path(archive.parent, safe_name(stem or "Archiv"))
    out.mkdir()
    try:
        if tool:
            _seven(store, archive, out, progress, tool, password, scratch)
        elif zipfile.is_zipfile(archive):
            _unzip(store, archive, out, progress)
        elif tarfile.is_tarfile(archive):
            _untar(store, archive, out, progress)
        elif ext in _SINGLE:
            with _SINGLE[ext](archive, "rb") as reader:
                _write(store, reader, out / safe_name(stem), progress)
        else:
            raise UserError("Dieses Archiv kennt TabDesk nicht.", "Unterstützt werden ZIP, 7Z, RAR, TAR, GZ, BZ2 und XZ.", code="unsupported")
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, zlib.error, lzma.LZMAError, gzip.BadGzipFile):
        shutil.rmtree(out, ignore_errors=True)
        raise _broken() from None
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise
    return store.virtual(out)


def _write(store: FileStore, reader, target: Path, progress: Progress) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target = store.free_path(target.parent, target.name)
    written = 0
    with open(target, "xb") as writer:
        while chunk := reader.read(CHUNK):
            # Größenangaben im Archiv können gelogen sein, daher laufend prüfen.
            if written % (64 * CHUNK) == 0:
                store.need_space(len(chunk))
            writer.write(chunk)
            written += len(chunk)
            progress(len(chunk))


def _limit(count: int) -> None:
    if count > MAX_ENTRIES:
        raise UserError("Das Archiv enthält ungewöhnlich viele Dateien.", "Entpacke es besser auf einem Computer.")


def _unzip(store: FileStore, archive: Path, out: Path, progress: Progress) -> None:
    with zipfile.ZipFile(archive) as zf:
        infos = zf.infolist()
        _limit(len(infos))
        if any(i.flag_bits & 1 for i in infos):
            raise _locked()
        store.need_space(sum(i.file_size for i in infos))
        for info in infos:
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue  # Symlink
            target = _target(out, info.filename)
            if target is None:
                continue
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            try:
                reader = zf.open(info)
            except NotImplementedError:
                raise UserError("Das Archiv nutzt ein seltenes Packverfahren.",
                                "Öffne es mit „Mit Android-App öffnen“.", code="unsupported") from None
            with reader:
                _write(store, reader, target, progress)


def _untar(store: FileStore, archive: Path, out: Path, progress: Progress) -> None:
    with tarfile.open(archive) as tf:
        for count, member in enumerate(tf):
            _limit(count)
            target = _target(out, member.name)
            if target is None:
                continue
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isreg() and (reader := tf.extractfile(member)):
                with reader:
                    _write(store, reader, target, progress)


def _seven(store: FileStore, archive: Path, out: Path, progress: Progress, tool: str, password: str, scratch: Path | None) -> None:
    """7-Zip entpackt in einen privaten Zwischenordner. Von dort kommen nur echte Dateien mit erlaubten Namen heraus."""
    base = [tool, "x", "-y", "-bb0", "-bd", "-sccUTF-8", f"-p{password}"]
    listing = subprocess.run([tool, "l", "-slt", "-sccUTF-8", f"-p{password}", "--", str(archive)], capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL, timeout=300)
    _explain(listing.returncode, listing.stdout + listing.stderr, bool(password))
    entries = listing.stdout.partition("----------")[2]
    sizes = [int(n) for n in re.findall(r"^Size = (\d+)$", entries, re.M)]
    _limit(len(re.findall(r"^Path = ", entries, re.M)))
    store.need_space(2 * sum(sizes))  # Zwischenordner und Ziel zusammen
    with tempfile.TemporaryDirectory(prefix="entpacken-", dir=scratch) as folder:
        process = subprocess.Popen([*base, f"-o{folder}", "--", str(archive)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
        output: list[str] = []
        reader = threading.Thread(target=lambda: output.extend(process.stdout), daemon=True)
        reader.start()
        try:
            while process.poll() is None:
                progress(0)  # bricht ab, wenn der Nutzer abbricht
                store.need_space(0)
                try:
                    process.wait(0.3)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            reader.join(5)
            process.stdout.close()
        _explain(process.returncode, "".join(output), bool(password))
        for place, dirs, names in os.walk(folder):
            target = _target(out, os.path.relpath(place, folder)) or out
            target.mkdir(parents=True, exist_ok=True)
            dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(place, d))]
            for name in names:
                file = Path(place, name)
                if file.is_symlink() or not file.is_file():
                    continue
                with open(file, "rb") as handle:
                    _write(store, handle, target / safe_name(name), progress)
                file.unlink()


def _explain(code: int, text: str, password: bool) -> None:
    errors = re.findall(r"^ERROR: (.*)$", text, re.M)
    if code == 0 or errors and all(e.startswith("Dangerous link path") for e in errors):
        return  # Verknüpfungen nach außerhalb lässt 7-Zip weg, der Rest ist vollständig
    if re.search(r"Wrong password|encrypted archive|Can.?t open.*password", text, re.I):
        raise _locked(password)
    if re.search(r"Missing volume|Unexpected end of archive", text, re.I) and re.search(r"volume", text, re.I):
        raise UserError("Es fehlt ein Teil des Archivs.", "Lade alle Teile (part1, part2 …) in denselben Ordner und entpacke dann den ersten.", code="broken_archive")
    if re.search(r"No space left", text, re.I):
        raise UserError("Dafür ist nicht genug Speicher frei.", "Leere den Papierkorb oder lösche große Dateien.", 507, "no_space")
    if re.search(r"Unsupported Method", text, re.I):
        raise UserError("Das Archiv nutzt ein seltenes Packverfahren.", "Öffne es mit „Mit Android-App öffnen“.", code="unsupported")
    raise _broken()
