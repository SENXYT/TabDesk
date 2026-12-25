"""Vorschaubilder mit Pillow. Fehlt Pillow, zeigt die Oberfläche einfach Symbole."""

from __future__ import annotations

import hashlib
import os
import threading
import warnings
from pathlib import Path

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover
    Image = None

SIZE = 320
SUPPORTED = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "avif", "tif", "tiff", "ico"}
MAX_CACHE = 300 * 1024 * 1024
# Mehrere große Fotos gleichzeitig würden viel RAM brauchen.
_slots = threading.Semaphore(3)


def possible(name: str) -> bool:
    return Image is not None and name.rsplit(".", 1)[-1].lower() in SUPPORTED


def thumbnail(path: Path, cache: Path) -> Path | None:
    if not possible(path.name):
        return None
    stat = path.stat()
    key = hashlib.sha256(f"{path}\0{stat.st_mtime_ns}\0{stat.st_size}\0{SIZE}".encode("utf-8", "surrogatepass")).hexdigest()
    target = cache / f"{key}.webp"
    if target.exists():
        return target
    cache.mkdir(parents=True, exist_ok=True)
    temp = cache / f"{key}.{os.urandom(4).hex()}.tmp"
    with _slots:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(path) as image:
                    image.draft("RGB", (SIZE * 2, SIZE * 2))
                    image = ImageOps.exif_transpose(image)
                    image.thumbnail((SIZE, SIZE))
                    if image.mode not in ("RGB", "RGBA"):
                        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
                    image.save(temp, "WEBP", quality=78)
            os.replace(temp, target)
        except Exception:  # defekte Bilder dürfen nichts stören
            temp.unlink(missing_ok=True)
            return None
    return target


def trim(cache: Path) -> None:
    """Hält den Zwischenspeicher klein: älteste Vorschaubilder zuerst weg."""
    try:
        files = sorted((f.stat().st_mtime, f.stat().st_size, f) for f in cache.iterdir())
    except OSError:
        return
    total = sum(size for _, size, _ in files)
    for _, size, file in files:
        if total <= MAX_CACHE:
            break
        file.unlink(missing_ok=True)
        total -= size
