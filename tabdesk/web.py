"""Alles, was TabDesk selbst aus dem Internet lädt."""

from __future__ import annotations

import email.message
import io
import json
import os
import re
import tarfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from typing import Callable

from . import __version__
from .errors import UserError
from .files import CHUNK, TEMP_PREFIX, FileStore, safe_name

AGENT = {"User-Agent": f"TabDesk/{__version__}"}


class _OnlyWeb(urllib.request.HTTPRedirectHandler):
    """Weiterleitungen dürfen nicht zu file:// oder ftp:// führen."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.lower().startswith(("http://", "https://")):
            raise UserError("Der Link leitet an einen unerlaubten Ort weiter.", "Benutze einen anderen Link.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_OnlyWeb)


def open_url(url: str, timeout: float = 30, headers: dict | None = None):
    try:
        return _opener.open(urllib.request.Request(url, headers={**AGENT, **(headers or {})}), timeout=timeout)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise UserError("Die Webseite verweigert den Download.", "Vielleicht musst du dort angemeldet sein. Lade die Datei im Browser und importiere sie.", code="web") from None
        if exc.code in (404, 410):
            raise UserError("Unter diesem Link gibt es nichts mehr.", "Prüfe den Link.", code="web") from None
        raise UserError(f"Die Webseite meldet einen Fehler ({exc.code}).", "Versuche es später noch einmal.", code="web") from None
    except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError, UnicodeError):
        raise UserError("Die Webseite ist nicht erreichbar.", "Prüfe die Internetverbindung und den Link.", code="web") from None


def fetch_json(url: str) -> object:
    """JSON oder None. 404 wird als Zahl gemeldet, damit man „gibt es nicht“ von „kein Internet“ trennen kann."""
    try:
        with _opener.open(urllib.request.Request(url, headers={**AGENT, "Accept": "application/json"}), timeout=15) as response:
            return json.loads(response.read(30_000_000))
    except urllib.error.HTTPError as exc:
        return 404 if exc.code == 404 else None
    except (OSError, ValueError):
        return None


def fetch_text(url: str) -> str:
    with open_url(url) as response:
        return response.read(5_000_000).decode("utf-8", "replace")


def peek_archive(url: str) -> list[str] | None:
    """Dateinamen in einem kleinen Archiv, ohne es zu entpacken."""
    try:
        with _opener.open(urllib.request.Request(url, headers=AGENT), timeout=20) as response:
            data = response.read(10_000_000)
        if url.endswith(".zip"):
            return zipfile.ZipFile(io.BytesIO(data)).namelist()
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            return archive.getnames()
    except (OSError, ValueError, EOFError, tarfile.TarError, zipfile.BadZipFile):
        return None


class _Remote(io.RawIOBase):
    """Datei im Internet, von der nur die gelesenen Stücke geladen werden."""

    BLOCK = 256 * 1024

    def __init__(self, url: str, limit: int):
        self.url, self.pos, self.left, self.blocks = url, 0, limit, {}
        self._load(0)

    def _load(self, number: int) -> bytes:
        if number not in self.blocks:
            start = number * self.BLOCK
            with open_url(self.url, headers={"Range": f"bytes={start}-{start + self.BLOCK - 1}", "Accept-Encoding": "identity"}) as response:
                match = re.fullmatch(r"bytes (\d+)-\d+/(\d+)", response.headers.get("Content-Range") or "")
                if response.status != 206 or not match or int(match[1]) != start:
                    raise OSError("Teilabruf nicht möglich")
                self.size = int(match[2])
                self.blocks[number] = response.read(self.BLOCK)
            self.left -= self.BLOCK
            if self.left < 0:
                raise OSError("zu viel gelesen")
        return self.blocks[number]

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = max(0, offset + {0: 0, 1: self.pos, 2: self.size}[whence])
        return self.pos

    def readinto(self, target) -> int:
        if self.pos >= self.size:
            return 0
        chunk = self._load(self.pos // self.BLOCK)[self.pos % self.BLOCK:][:len(target)]
        target[:len(chunk)] = chunk
        self.pos += len(chunk)
        return len(chunk)


_NO_PROGRAM = re.compile(r"(\.so(\.[\d.]+)?|\.(exe|dll|pdb|msi|sys|lib|pyd|bat|cmd|ps1|dylib|a|o|h|hpp|c|cpp|rs|go|js|mjs|ts|css|html?|map|json|ya?ml|toml|ini|conf|cfg|xml|xaml|pri|resx?|md|rst|txt|pdf|csv|png|jpe?g|gif|svg|ico|webp|ttf|otf|woff2?|pak|py|pyc|sh|zsh|fish|bash|\d))$", re.I)


def probe_programs(url: str, name: str, arch: str, elf, limit: int = 12_000_000) -> bool | None:
    """Sieht in eine Release-Datei hinein, ohne sie ganz zu laden.

    True: enthält ein Programm für dieses Gerät. False: sicher nicht. None: ließ sich nicht klären.
    """
    name = name.lower()
    try:
        remote = io.BufferedReader(_Remote(url, limit), 64 * 1024)
        if name.endswith(".zip"):
            with zipfile.ZipFile(remote) as archive:
                # Programme liegen meist oben und haben keine Endung.
                files = sorted((i for i in archive.infolist() if not i.is_dir() and i.file_size > 1000 and not _NO_PROGRAM.search(i.filename)), key=lambda i: (i.filename.count("/"), -i.file_size))
                for info in files[:60]:
                    with archive.open(info) as member:
                        if elf(member.read(64)) == arch:
                            return True
                return False if len(files) <= 60 else None
        if re.search(r"\.(tar\.\w+|tgz|txz)$", name):
            with tarfile.open(fileobj=remote, mode="r|*") as archive:
                for member in archive:
                    if member.isfile() and member.size > 1000 and not re.search(r"\.so(\.|$)", member.name) and elf(archive.extractfile(member).read(64)) == arch:
                        return True
            return False
        head = remote.read(64)
        if elf(head) == arch:
            return True
        # Andere Pakete und Skripte erkennt erst die Installation.
        return None if head[:2] == b"#!" or re.search(r"\.(deb|rpm|jar|gz|bz2|xz|zst|7z)$", name) else False
    except (OSError, ValueError, EOFError, NotImplementedError, RuntimeError, UserError, tarfile.TarError, zipfile.BadZipFile):
        return None


def check_url(text: object) -> str:
    url = text.strip() if isinstance(text, str) else ""
    if url and "://" not in url:
        url = "https://" + url
    parts = urllib.parse.urlsplit(url) if re.match(r"https?://", url, re.I) else None
    if not parts or not parts.hostname or "." not in parts.hostname or re.search(r"[\s\x00-\x1f]", url):
        raise UserError("Das ist kein gültiger Link.", "Kopiere den ganzen Link. Er beginnt mit https://", code="bad_url")
    # Umlaute und Leerzeichen für die Übertragung umschreiben
    path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=~-._")
    query = urllib.parse.quote(parts.query, safe="=&%/:?@!$'()*+,;~-._")
    host = parts.netloc.encode("idna").decode() if not parts.netloc.isascii() else parts.netloc
    # GitHub zeigt unter /blob/ nur eine Webseite, unter /raw/ liegt die Datei.
    if parts.hostname.lower() == "github.com":
        path = re.sub(r"^(/[^/]+/[^/]+)/blob/", r"\1/raw/", path)
    return urllib.parse.urlunsplit((parts.scheme.lower(), host, path, query, ""))


def file_name(url: str, header: str | None, content_type: str) -> str:
    name = ""
    if header:
        message = email.message.Message()
        message["Content-Disposition"] = header
        name = message.get_filename() or ""
    if not name:
        name = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rstrip("/").rsplit("/", 1)[-1])
    name = safe_name(unicodedata.normalize("NFC", name.replace("\\", "/").rsplit("/", 1)[-1]))
    if name == "unbenannt":
        name = "Download"
    if "." not in name:
        name += {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png", "application/zip": ".zip", "text/plain": ".txt", "video/mp4": ".mp4", "audio/mpeg": ".mp3"}.get(content_type, "")
    return name


def download(store: FileStore, url: str, job, folder: str = "/Downloads") -> str:
    dest = store.folder(folder)
    with open_url(url) as response:
        kind = response.headers.get_content_type()
        header = response.headers.get("Content-Disposition")
        name = file_name(response.url, header, kind)
        if kind == "text/html" and not header and not name.lower().endswith((".html", ".htm")):
            raise UserError("Der Link führt zu einer Webseite, nicht zu einer Datei.", "Tippe auf der Seite lange auf den Download-Knopf und kopiere dessen Link.", code="web")
        length = response.headers.get("Content-Length")
        job.total = int(length) if length and length.isdigit() else 0
        job.title = name
        if job.total:
            store.need_space(job.total)
        temp = dest / f"{TEMP_PREFIX}{os.urandom(6).hex()}"
        try:
            with open(temp, "xb") as writer:
                copy(response, writer, job.advance, store.need_space)
            if job.total and job.done != job.total:
                raise UserError("Der Download wurde unterbrochen.", "Prüfe die Internetverbindung und versuche es noch einmal.", code="web")
            with store.lock:
                target = store.free_path(dest, name)
                os.rename(temp, target)
        finally:
            temp.unlink(missing_ok=True)
    return store.virtual(target)


def copy(response, writer, progress: Callable[[int], None], need_space: Callable[[int], None]) -> None:
    checked = time.monotonic()
    while True:
        try:
            chunk = response.read1(CHUNK // 4)
        except (OSError, ValueError):
            raise UserError("Der Download wurde unterbrochen.", "Prüfe die Internetverbindung und versuche es noch einmal.", code="web") from None
        if not chunk:
            return
        writer.write(chunk)
        progress(len(chunk))
        if time.monotonic() - checked > 5:
            need_space(0)
            checked = time.monotonic()
