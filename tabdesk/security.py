"""Zugangsschutz.

Andere Apps auf dem Tablet erreichen 127.0.0.1 ebenfalls. Deshalb:
- Jede API-Anfrage braucht den Token im Authorization-Header. Kein Cookie, denn
  Cookies gelten für alle Ports und kämen auch bei fremden lokalen Servern an.
- Bilder und Videos brauchen normale Adressen. Die sind einzeln signiert und laufen ab.
- Der Browser bekommt den Token über einen Startcode, der nur einmal und kurz gilt.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from pathlib import Path

from .config import write_private

CODE_LIFETIME = 180
LINK_LIFETIME = 12 * 3600


class Auth:
    def __init__(self, state_dir: Path):
        self.state_dir = state_dir
        self.token_file = state_dir / "token"
        self.token = self._load_token()

    def _load_token(self) -> str:
        try:
            token = self.token_file.read_text("utf-8").strip()
            if len(token) >= 40:
                return token
        except OSError:
            pass
        token = secrets.token_urlsafe(32)
        write_private(self.token_file, token)
        return token

    def check(self, header: str | None) -> bool:
        expected = f"Bearer {self.token}".encode()
        return hmac.compare_digest((header or "").encode("utf-8", "replace"), expected)

    # --- Startcode --------------------------------------------------------

    def new_code(self) -> str:
        code = secrets.token_urlsafe(24)
        write_private(self.state_dir / f"code-{self._hash(code)}", str(int(time.time())))
        return code

    def redeem(self, code: str) -> str | None:
        """Tauscht einen Startcode gegen den Token. Jeder Code geht nur einmal."""
        valid = False
        for file in self.state_dir.glob("code-*"):
            try:
                fresh = 0 <= time.time() - int(file.read_text("utf-8")) <= CODE_LIFETIME
            except (OSError, ValueError):
                fresh = False
            match = hmac.compare_digest(file.name, f"code-{self._hash(code)}")
            if match or not fresh:
                try:
                    file.unlink()
                except FileNotFoundError:
                    continue  # ein paralleler Aufruf war schneller
            valid = valid or (match and fresh)
        return self.token if valid else None

    @staticmethod
    def _hash(code: str) -> str:
        return hashlib.sha256(code.encode("utf-8", "replace")).hexdigest()

    # --- Signierte Adressen -----------------------------------------------

    def _mac(self, purpose: str, text: str) -> str:
        return hmac.new(self.token.encode(), f"{purpose}\0{text}".encode("utf-8", "surrogatepass"), "sha256").hexdigest()

    def sign(self, path: str) -> tuple[int, str]:
        # Auf Stunden gerundet, damit der Browser Vorschaubilder zwischenspeichern kann.
        expires = (int(time.time()) // 3600 + 1) * 3600 + LINK_LIFETIME
        return expires, self._mac("link", f"{expires}\0{path}")

    def check_link(self, path: str, expires: str, signature: str) -> bool:
        if not expires.isascii() or not expires.isdigit() or int(expires) < time.time():
            return False
        return hmac.compare_digest(self._mac("link", f"{int(expires)}\0{path}").encode(), signature.encode("utf-8", "replace"))

    def prove(self, nonce: str) -> str:
        """Damit erkennt der Befehl „tabdesk“, dass wirklich unser Server antwortet."""
        return self._mac("ping", nonce)
