"""Dateioperationen innerhalb des TabDesk-Ordners.

Die Oberfläche kennt nur virtuelle Pfade wie "/Downloads/foto.jpg".
`FileStore.resolve` ist die einzige Stelle, die daraus echte Pfade macht.
"""

from __future__ import annotations

import os
import shutil
import threading
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Callable

from .config import STANDARD_FOLDERS, TRASH_NAME
from .errors import NotFound, UserError

CHUNK = 1024 * 1024
FORBIDDEN = set('\\/:*?"<>|')
TEMP_PREFIX = ".tabdesk-teil-"

KINDS = {
    "image": "jpg jpeg png gif webp bmp avif heic heif svg tif tiff ico",
    "video": "mp4 mkv webm mov avi m4v 3gp mpg mpeg",
    "audio": "mp3 m4a ogg opus wav flac aac wma mid",
    "pdf": "pdf",
    "archive": "zip tar gz tgz bz2 tbz2 xz txz 7z rar zst",
    "document": "doc docx odt rtf xls xlsx ods ppt pptx odp epub",
    "code": "py js ts html htm css json xml yml yaml sh c h cpp rs go java toml ini cfg sql",
    "text": "txt md log csv tsv srt",
    "windows": "exe msi bat cmd",
}
_KIND_BY_EXT = {ext: kind for kind, exts in KINDS.items() for ext in exts.split()}

Progress = Callable[[int], None]


class Cancelled(Exception):
    pass


def kind_of(name: str) -> str:
    return _KIND_BY_EXT.get(name.rsplit(".", 1)[-1].lower(), "file") if "." in name else "file"


def clean_name(name: object) -> str:
    """Prüft einen Datei- oder Ordnernamen nach den Regeln des Android-Speichers."""
    if not isinstance(name, str):
        raise UserError("Der Name fehlt.", "Gib einen Namen ein.")
    name = unicodedata.normalize("NFC", name).strip()
    if not name or name in (".", ".."):
        raise UserError("Der Name fehlt.", "Gib einen Namen ein.")
    if any(c in FORBIDDEN or ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF for c in name):
        raise UserError("Der Name enthält nicht erlaubte Zeichen.", 'Nicht erlaubt sind: / \\ : * ? " < > |', code="bad_name")
    if len(name.encode("utf-8")) > 240:
        raise UserError("Der Name ist zu lang.", "Wähle einen kürzeren Namen.", code="name_too_long")
    if name.lower() == TRASH_NAME.lower() or name.lower().startswith(TEMP_PREFIX):
        raise UserError("Diesen Namen benutzt TabDesk selbst.", "Wähle einen anderen Namen.", code="bad_name")
    return name


def safe_name(name: str) -> str:
    """Macht aus einem fremden Namen (z. B. aus einem Archiv) einen erlaubten."""
    cleaned = "".join("_" if c in FORBIDDEN or ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF else c for c in name).strip()
    while len(cleaned.encode("utf-8")) > 200:
        stem, dot, ext = cleaned.rpartition(".")
        cleaned = f"{stem[:-1]}.{ext}" if dot and stem and len(ext) < 12 else cleaned[:-1]
    if cleaned.lower() == TRASH_NAME.lower() or cleaned.lower().startswith(TEMP_PREFIX):
        cleaned = "_" + cleaned
    return cleaned if cleaned not in ("", ".", "..") else "unbenannt"


def split_ext(name: str) -> tuple[str, str]:
    for double in (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst"):
        if name.lower().endswith(double) and len(name) > len(double):
            return name[: -len(double)], name[-len(double):]
    return os.path.splitext(name)


class FileStore:
    def __init__(self, root: Path):
        self.root = Path(os.path.realpath(root))
        self.lock = threading.RLock()

    # --- Pfade ------------------------------------------------------------

    def resolve(self, vpath: object, *, exists: bool = True, internal: bool = False) -> Path:
        """Virtueller Pfad → echter Pfad. Lehnt alles außerhalb des TabDesk-Ordners ab."""
        denied = UserError("Dieser Ort ist nicht erlaubt.", "TabDesk darf nur deinen TabDesk-Ordner benutzen.", 403, "forbidden")
        if not isinstance(vpath, str) or "\0" in vpath or not vpath.startswith("/"):
            raise denied
        parts = [p for p in vpath.split("/") if p not in ("", ".")]
        if ".." in parts:
            raise denied
        if not internal and any(p.lower() == TRASH_NAME.lower() for p in parts[:1]):
            raise denied
        path = self.root.joinpath(*parts)
        try:
            real = Path(os.path.realpath(path))
        except (OSError, ValueError):
            raise denied from None
        # Der Vergleich nach realpath fängt auch Symlinks ab, die nach draußen zeigen.
        if real != self.root and self.root not in real.parents:
            raise denied
        trash = self.root / TRASH_NAME
        if not internal and (real == trash or trash in real.parents):
            raise denied
        if exists and not path.exists():
            raise NotFound(parts[-1] if parts else "TabDesk")
        return path

    def virtual(self, path: Path) -> str:
        rel = path.relative_to(self.root)
        return "/" + "/".join(rel.parts)

    def folder(self, vpath: object) -> Path:
        path = self.resolve(vpath)
        if not path.is_dir():
            raise UserError("Das ist kein Ordner.", "Wähle einen Ordner aus.")
        return path

    def is_protected(self, path: Path) -> bool:
        return path == self.root or (
            path.parent == self.root and path.name.lower() in {n.lower() for n in STANDARD_FOLDERS}
        )

    def _movable(self, vpath: object) -> Path:
        path = self.resolve(vpath)
        if self.is_protected(path):
            raise UserError(
                f"„{path.name}“ gehört zu TabDesk und bleibt an seinem Platz.",
                "Den Inhalt des Ordners kannst du frei ändern.",
                403,
                "protected",
            )
        return path

    def free_path(self, folder: Path, name: str) -> Path:
        """Freier Name im Ordner: „Foto (2).jpg“ statt Überschreiben."""
        target = folder / name
        stem, ext = split_ext(name)
        n = 2
        while os.path.lexists(target):
            target = folder / f"{stem} ({n}){ext}"
            n += 1
        return target

    # --- Lesen ------------------------------------------------------------

    def entry(self, path: Path) -> dict:
        stat = path.stat()
        is_dir = path.is_dir()
        return {
            "name": path.name,
            "path": self.virtual(path),
            "dir": is_dir,
            "size": None if is_dir else stat.st_size,
            "mtime": stat.st_mtime,
            "kind": "folder" if is_dir else kind_of(path.name),
            "protected": self.is_protected(path),
        }

    def _visible(self, item: os.DirEntry, hidden: bool) -> bool:
        if item.name.startswith(TEMP_PREFIX) or item.name == TRASH_NAME:
            return False
        if item.name.startswith(".") and not hidden:
            return False
        if item.is_symlink():
            try:
                self.resolve(self.virtual(Path(item.path)))
            except UserError:
                return False
        return True

    def list(self, vpath: object, hidden: bool = False) -> list[dict]:
        folder = self.folder(vpath)
        result = []
        with os.scandir(folder) as items:
            for item in items:
                try:
                    if self._visible(item, hidden):
                        result.append(self.entry(Path(item.path)))
                except (OSError, UnicodeError):
                    continue  # während des Lesens verschwunden
        return result

    def search(self, vpath: object, query: str, limit: int = 500) -> tuple[list[dict], bool]:
        """Sucht im Ordner und allen Unterordnern nach dem Namen."""
        words = unicodedata.normalize("NFC", query).casefold().split()
        if not words:
            return [], False
        found: list[dict] = []
        stack = [self.folder(vpath)]
        while stack:
            folder = stack.pop()
            try:
                with os.scandir(folder) as items:
                    for item in sorted(items, key=lambda i: i.name.casefold()):
                        if not self._visible(item, False):
                            continue
                        if item.is_dir(follow_symlinks=False):
                            stack.append(Path(item.path))
                        name = unicodedata.normalize("NFC", item.name).casefold()
                        if all(w in name for w in words):
                            if len(found) >= limit:
                                return found, True
                            found.append(self.entry(Path(item.path)))
            except OSError:
                continue
        return found, False

    def read_text(self, vpath: object, limit: int = CHUNK) -> dict:
        path = self.resolve(vpath)
        if not path.is_file():
            raise UserError("Das ist keine Datei.")
        with open(path, "rb") as handle:
            data = handle.read(limit + 1)
        cut = len(data) > limit
        data = data[:limit]
        encoding = "utf-8"
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text, encoding = data.decode("utf-16", "replace"), "utf-16"
        elif b"\0" in data:
            raise UserError("Diese Datei ist kein Text.", "Öffne sie mit einem passenden Programm.", 415, "binary")
        else:
            try:
                # Am Schnitt kann ein Umlaut halbiert sein, das ist kein Fehler.
                text = data.decode("utf-8-sig", "ignore" if cut else "strict")
            except UnicodeDecodeError:
                text, encoding = data.decode("cp1252", "replace"), "cp1252"
            if data.startswith(b"\xef\xbb\xbf"):
                encoding = "utf-8-sig"
        eol = "\r\n" if "\r\n" in text else "\n"
        return {"text": text, "truncated": cut, "encoding": encoding, "eol": eol, "stamp": self._stamp(path)}

    @staticmethod
    def _stamp(path: Path) -> str:
        stat = path.stat()
        return f"{stat.st_mtime_ns}-{stat.st_size}"

    def write_text(self, vpath: object, text: object, stamp: object, encoding: object = "utf-8", eol: object = "\n") -> dict:
        """Speichert einen bearbeiteten Text. stamp ist der Stand beim Öffnen: Hat sich die Datei seitdem geändert, wird nachgefragt."""
        path = self.resolve(vpath)
        if not path.is_file() or not isinstance(text, str):
            raise UserError("Das ist keine Textdatei.")
        text = text.replace("\r\n", "\n")
        if eol == "\r\n":
            text = text.replace("\n", "\r\n")
        encoding = encoding if encoding in ("utf-8", "utf-8-sig", "utf-16", "cp1252") else "utf-8"
        try:
            data = text.encode(encoding)
        except UnicodeEncodeError:
            encoding, data = "utf-8", text.encode("utf-8", "replace")  # neue Zeichen, die es in der alten Kodierung nicht gibt
        self.need_space(len(data))
        # Eine erlaubte Verknüpfung soll eine bleiben, deshalb das Ziel ersetzen.
        real = Path(os.path.realpath(path))
        temp = real.with_name(f"{TEMP_PREFIX}{os.urandom(6).hex()}")
        with self.lock:
            if stamp is not None and stamp != self._stamp(path):
                raise UserError(f"„{path.name}“ wurde inzwischen woanders geändert.", "Du kannst sie überschreiben oder neu laden.", 409, "changed")
            try:
                with open(temp, "xb") as writer:
                    writer.write(data)
                    writer.flush()
                    os.fsync(writer.fileno())
                try:
                    shutil.copymode(real, temp)
                except OSError:
                    pass  # der Tablet-Speicher kennt keine Rechte
                os.replace(temp, real)
            finally:
                temp.unlink(missing_ok=True)
        return {"stamp": self._stamp(path), "encoding": encoding}

    def new_text(self, vparent: object, name: object) -> dict:
        path = self.folder(vparent) / clean_name(name)
        try:
            with open(path, "x"):
                pass
        except FileExistsError:
            raise self._exists(path.name) from None
        return self.entry(path)

    # --- Ändern -----------------------------------------------------------

    def mkdir(self, vparent: object, name: object) -> dict:
        folder = self.folder(vparent)
        path = folder / clean_name(name)
        try:
            path.mkdir()
        except FileExistsError:
            raise self._exists(path.name) from None
        return self.entry(path)

    def rename(self, vpath: object, name: object) -> dict:
        path = self._movable(vpath)
        target = path.with_name(clean_name(name))
        with self.lock:
            # Der Android-Speicher unterscheidet Groß/klein nicht: „a.txt“ → „A.txt“ ist erlaubt.
            if target != path and os.path.lexists(target) and not os.path.samefile(path, target):
                raise self._exists(target.name)
            os.rename(path, target)
        return self.entry(target)

    @staticmethod
    def _exists(name: str) -> UserError:
        return UserError(f"„{name}“ gibt es hier schon.", "Wähle einen anderen Namen.", 409, "exists")

    def plan_transfer(self, items: object, vdest: object, move: bool) -> tuple[list[Path], Path, list[str]]:
        """Prüft Kopieren/Verschieben und nennt Namen, die es am Ziel schon gibt."""
        if not isinstance(items, list) or not items:
            raise UserError("Es ist nichts ausgewählt.", "Wähle zuerst Dateien aus.")
        dest = self.folder(vdest)
        sources = [self._movable(i) if move else self.resolve(i) for i in items]
        real_dest = Path(os.path.realpath(dest))
        for source in sources:
            real = Path(os.path.realpath(source))
            if source == self.root:
                raise UserError("Der ganze TabDesk-Ordner lässt sich nicht kopieren.", "Wähle einzelne Ordner aus.")
            if source.is_dir() and (real == real_dest or real in real_dest.parents):
                raise UserError(f"„{source.name}“ kann nicht in sich selbst liegen.", "Wähle einen anderen Zielordner.")
        if move:
            sources = [s for s in sources if s.parent != dest]
        names = [s.name for s in sources if s.parent != dest and os.path.lexists(dest / s.name)]
        return sources, dest, names

    def size_of(self, path: Path) -> int:
        if path.is_symlink():
            return 0
        if path.is_file():
            return path.stat().st_size
        return sum(self.size_of(child) for child in path.iterdir()) if path.is_dir() else 0

    def need_space(self, size: int) -> None:
        if size > shutil.disk_usage(self.root).free - 100 * CHUNK:
            raise UserError("Dafür ist nicht genug Speicher frei.", "Leere den Papierkorb oder lösche große Dateien.", 507, "no_space")

    def copy_file(self, source: Path, target: Path, progress: Progress) -> None:
        """Kopiert erst in eine Zwischendatei: Bei Abbruch bleibt nichts Halbes liegen."""
        temp = target.with_name(f"{TEMP_PREFIX}{os.urandom(6).hex()}")
        try:
            with open(source, "rb") as reader, open(temp, "xb") as writer:
                while chunk := reader.read(CHUNK):
                    writer.write(chunk)
                    progress(len(chunk))
            try:
                stat = source.stat()
                os.utime(temp, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            except OSError:
                pass  # manche Android-Versionen erlauben das nicht
            os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)

    def copy_tree(self, source: Path, target: Path, progress: Progress) -> None:
        if source.is_symlink():
            return  # Symlinks kann der Tablet-Speicher nicht
        if not source.is_dir():
            self.copy_file(source, target, progress)
            return
        target.mkdir()
        for child in list(source.iterdir()):
            if not child.name.startswith(TEMP_PREFIX):
                self.copy_tree(child, target / child.name, progress)

    def transfer(self, sources: list[Path], dest: Path, move: bool, conflict: str,
                 progress: Progress, discard: Callable[[Path], object]) -> list[str]:
        """Kopiert oder verschiebt. `discard` legt ersetzte Dateien in den Papierkorb."""
        done = []
        for source in sources:
            target = dest / source.name
            if os.path.lexists(target):
                if conflict == "skip" and source.parent != dest:
                    continue
                if conflict == "replace" and source.parent != dest and not self.is_protected(target):
                    # Erst danach den Platz frei machen, falls das Kopieren scheitert.
                    fresh = self.free_path(dest, source.name)
                    self._put(source, fresh, move, progress)
                    discard(target)
                    os.rename(fresh, target)
                    done.append(self.virtual(target))
                    continue
                target = self.free_path(dest, source.name)
            self._put(source, target, move, progress)
            done.append(self.virtual(target))
        return done

    def _put(self, source: Path, target: Path, move: bool, progress: Progress) -> None:
        if move:
            # Alles liegt auf demselben Speicher, Verschieben ist daher ein Umbenennen.
            os.rename(source, target)
            return
        try:
            self.copy_tree(source, target, progress)
        except BaseException:
            # Nur unsere eigene, unvollständige Kopie wegräumen.
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target, ignore_errors=True)
            raise

    def save_upload(self, vdest: object, name: object, stream, length: int | None) -> dict:
        """Nimmt eine Datei aus dem Android-Dateidialog entgegen."""
        dest = self.folder(vdest)
        if not isinstance(name, str):
            raise UserError("Der Name fehlt.")
        name = safe_name(unicodedata.normalize("NFC", PurePosixPath(name).name))
        if length:
            self.need_space(length)
        temp = dest / f"{TEMP_PREFIX}{os.urandom(6).hex()}"
        size = 0
        try:
            with open(temp, "xb") as writer:
                while chunk := stream.read(CHUNK):
                    writer.write(chunk)
                    size += len(chunk)
            if length is not None and size != length:
                raise UserError("Die Übertragung wurde unterbrochen.", "Importiere die Datei noch einmal.")
            with self.lock:
                target = self.free_path(dest, name)
                os.rename(temp, target)
        finally:
            temp.unlink(missing_ok=True)
        return self.entry(target)

    def clean_temp(self) -> None:
        """Entfernt Reste abgebrochener Übertragungen (nur unsere eigenen Zwischendateien)."""
        for folder, dirs, names in os.walk(self.root):
            for name in names:
                if name.startswith(TEMP_PREFIX):
                    try:
                        os.unlink(os.path.join(folder, name))
                    except OSError:
                        pass
