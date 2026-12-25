"""Archive sicher entpacken: kein Ausbruch aus dem Zielordner, keine Symlinks."""

from __future__ import annotations

import bz2
import gzip
import lzma
import shutil
import tarfile
import zipfile
import zlib
from pathlib import Path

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


def extract(store: FileStore, archive: Path, progress: Progress) -> str:
    """Entpackt in einen neuen Ordner neben dem Archiv."""
    stem, ext = split_ext(archive.name)
    ext = ext.lower()
    if ext in (".7z", ".rar"):
        raise UserError(f"{ext[1:].upper()}-Archive kann TabDesk noch nicht entpacken.",
                        "Öffne die Datei mit „Mit Android-App öffnen“, zum Beispiel in „Eigene Dateien“.", code="unsupported")
    out = store.free_path(archive.parent, safe_name(stem or "Archiv"))
    out.mkdir()
    try:
        if zipfile.is_zipfile(archive):
            _unzip(store, archive, out, progress)
        elif tarfile.is_tarfile(archive):
            _untar(store, archive, out, progress)
        elif ext in _SINGLE:
            with _SINGLE[ext](archive, "rb") as reader:
                _write(store, reader, out / safe_name(stem), progress)
        else:
            raise UserError("Dieses Archiv kennt TabDesk nicht.", "Unterstützt werden ZIP, TAR, GZ, BZ2 und XZ.", code="unsupported")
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
            raise UserError("Das Archiv ist mit einem Passwort geschützt.",
                            "Öffne es mit „Mit Android-App öffnen“ in „Eigene Dateien“.", code="encrypted")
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
