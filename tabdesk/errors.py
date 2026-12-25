"""Fehler, die der Nutzer zu sehen bekommt: immer Problem plus Lösungsvorschlag."""

from __future__ import annotations

import errno


class UserError(Exception):
    def __init__(self, message: str, hint: str = "", status: int = 400, code: str = "error", **data):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.status = status
        self.code = code
        self.data = data

    def to_dict(self) -> dict:
        return {"error": self.message, "hint": self.hint, "code": self.code, **self.data}


class NotFound(UserError):
    def __init__(self, name: str):
        super().__init__(
            f"„{name}“ wurde nicht gefunden.",
            "Vielleicht wurde es verschoben oder gelöscht. Tippe auf „Aktualisieren“.",
            404,
            "not_found",
        )


def from_os_error(exc: OSError) -> UserError:
    """Übersetzt Systemfehler in verständliches Deutsch."""
    if isinstance(exc, FileNotFoundError):
        return NotFound(str(exc.filename or "Die Datei").rsplit("/", 1)[-1])
    if exc.errno in (errno.ENOSPC, errno.EDQUOT):
        return UserError(
            "Der Speicher des Tablets ist voll.",
            "Leere den Papierkorb oder lösche große Dateien und versuche es noch einmal.",
            507,
            "no_space",
        )
    if exc.errno in (errno.EACCES, errno.EPERM):
        return UserError(
            "Android erlaubt den Zugriff nicht.",
            "Prüfe in den Android-Einstellungen: Apps → Termux → Berechtigungen → Dateien erlauben.",
            403,
            "no_permission",
        )
    if exc.errno == errno.ENAMETOOLONG:
        return UserError("Der Name ist zu lang.", "Wähle einen kürzeren Namen.", 400, "name_too_long")
    if exc.errno == errno.EINVAL:
        return UserError(
            "Dieser Name ist auf dem Tablet-Speicher nicht erlaubt.",
            'Verwende keine Zeichen wie : * ? " < > |',
            400,
            "bad_name",
        )
    if exc.errno in (errno.ENOTCONN, errno.EIO):
        return UserError(
            "Der Tablet-Speicher antwortet gerade nicht.",
            "Warte kurz und versuche es noch einmal. Hilft das nicht, starte das Tablet neu.",
            503,
            "storage_gone",
        )
    return UserError(
        "Das hat leider nicht geklappt.",
        f"Versuche es noch einmal. Technische Angabe: {exc.strerror or exc}",
        500,
        "os_error",
    )
