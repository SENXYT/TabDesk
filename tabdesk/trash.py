"""Papierkorb. Liegt im TabDesk-Ordner, damit Löschen nur ein Umbenennen ist.

.Papierkorb/<id>/info.json   Name, alter Ort, Zeitpunkt
.Papierkorb/<id>/inhalt/<Name>
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

from .config import TRASH_NAME
from .errors import NotFound, UserError
from .files import FileStore, kind_of

_ID = re.compile(r"^[0-9]{10,}-[0-9a-f]{8}$")


class Trash:
    def __init__(self, store: FileStore):
        self.store = store
        self.dir = store.root / TRASH_NAME

    def _ensure(self) -> None:
        self.dir.mkdir(exist_ok=True)
        # Gelöschte Bilder sollen nicht in der Galerie auftauchen.
        (self.dir / ".nomedia").touch()

    def put(self, path: Path) -> str:
        self._ensure()
        item = f"{int(time.time())}-{os.urandom(4).hex()}"
        box = self.dir / item
        (box / "inhalt").mkdir(parents=True)
        info = {"name": path.name, "from": self.store.virtual(path), "deleted": time.time()}
        try:
            (box / "info.json").write_text(json.dumps(info), "utf-8")
            os.rename(path, box / "inhalt" / path.name)
        except OSError:
            (box / "info.json").unlink(missing_ok=True)
            (box / "inhalt").rmdir()
            box.rmdir()
            raise
        return item

    def delete(self, items: object) -> list[str]:
        if not isinstance(items, list) or not items:
            raise UserError("Es ist nichts ausgewählt.", "Wähle zuerst Dateien aus.")
        paths = [self.store._movable(i) for i in items]
        return [self.put(p) for p in paths]

    def _content(self, box: Path) -> Path | None:
        try:
            return next((box / "inhalt").iterdir(), None)
        except OSError:
            return None

    def list(self) -> list[dict]:
        result = []
        if not self.dir.is_dir():
            return result
        for box in self.dir.iterdir():
            if not _ID.match(box.name):
                continue
            content = self._content(box)
            if content is None:
                continue
            try:
                info = json.loads((box / "info.json").read_text("utf-8"))
                origin, deleted = str(info["from"]), float(info["deleted"])
            except (OSError, ValueError, KeyError, TypeError):
                origin, deleted = "/" + content.name, float(box.name.split("-")[0])
            is_dir = content.is_dir()
            result.append({
                "id": box.name, "name": content.name, "from": origin, "deleted": deleted, "dir": is_dir,
                "size": None if is_dir else content.stat().st_size,
                "kind": "folder" if is_dir else kind_of(content.name),
            })
        return sorted(result, key=lambda i: i["deleted"], reverse=True)

    def _box(self, item: object) -> Path:
        if not isinstance(item, str) or not _ID.match(item) or not (self.dir / item).is_dir():
            raise NotFound("Der Eintrag im Papierkorb")
        return self.dir / item

    def restore(self, items: object) -> list[str]:
        if not isinstance(items, list) or not items:
            raise UserError("Es ist nichts ausgewählt.")
        known = {i["id"]: i for i in self.list()}
        restored = []
        for item in items:
            box = self._box(item)
            content = self._content(box)
            if content is None:
                raise NotFound("Der Inhalt")
            origin = known[item]["from"]
            try:
                parent = self.store.resolve(origin.rsplit("/", 1)[0] or "/", exists=False)
                parent.mkdir(parents=True, exist_ok=True)
            except (UserError, FileExistsError, NotADirectoryError):
                parent = self.store.root  # alter Ort nicht mehr benutzbar
            target = self.store.free_path(parent, content.name)
            os.rename(content, target)
            shutil.rmtree(box, ignore_errors=True)
            restored.append(self.store.virtual(target))
        return restored

    def purge(self, items: object, confirmed: object) -> int:
        """Löscht endgültig. Nur mit ausdrücklicher Bestätigung."""
        if confirmed is not True:
            raise UserError("Endgültiges Löschen muss bestätigt werden.", code="confirm_needed")
        if not isinstance(items, list):
            raise UserError("Es ist nichts ausgewählt.")
        boxes = [self._box(i) for i in items]
        for box in boxes:
            shutil.rmtree(box)
        return len(boxes)
