"""Werkzeuge, die Debian nicht oder nur veraltet hat: Node.js, Go, Rust, andere Python-Versionen.

Sie liegen einmal für alle Programme im Ordner .werkzeuge neben den Programmen.
"""

from __future__ import annotations

import hashlib
import re
import shutil
import tarfile
import zipfile
from pathlib import Path

from . import web
from .errors import UserError

DIR = ".werkzeuge"
NODE = "https://nodejs.org/dist"
GO = "https://proxy.golang.org/golang.org/toolchain/@v"
RUSTUP = "https://static.rust-lang.org/rustup/dist"


def numbers(text: str) -> tuple[int, int, int]:
    found = [int(n) for n in re.findall(r"\d+", text)[:3]]
    return tuple([*found, 0, 0, 0][:3])


def node_fits(version: str, wanted: str) -> bool:
    """Prüft „engines“ aus package.json, z. B. „>=20.9 <23 || ^24“."""
    have = numbers(version)
    for part in wanted.split("||"):
        part = re.sub(r"([<>=~^]+)\s+", r"\1", part.strip())
        if match := re.fullmatch(r"v?(\S+)\s+-\s+v?(\S+)", part):
            part = f">={match[1]} <={match[2]}"
        ok = True
        for rule in part.split():
            match = re.fullmatch(r"(>=|<=|>|<|\^|~|=)?v?(\d+|[xX*])(?:\.(\d+|[xX*]))?(?:\.(\d+|[xX*]))?\S*", rule)
            if not match or not match[2].isdigit():
                continue  # „*“ oder unbekannt: nicht im Weg stehen
            given = [int(g) for g in match.groups()[1:] if g and g.isdigit()]
            low = tuple([*given, 0, 0][:3])
            sign = match[1] or "="
            if sign == "^":
                ok &= have >= low and have[0] == low[0]
            elif sign == "~":
                ok &= have >= low and have[: min(2, len(given))] == low[: min(2, len(given))]
            elif sign == "=":
                ok &= have[: len(given)] == tuple(given)
            elif sign in (">", "<="):
                head = have[: len(given)]
                ok &= head > tuple(given) if sign == ">" else head <= tuple(given)
            else:
                ok &= have >= low if sign == ">=" else have < low
        if ok:
            return True
    return False


def pick_node(index: object, wanted: str, arch: str) -> str:
    key = "linux-arm64" if arch == "aarch64" else "linux-x64"
    versions = [v for v in index if key in v.get("files", ())] if isinstance(index, list) else []
    fitting = [v for v in versions if node_fits(v["version"], wanted or "*")]
    best = max(fitting, key=lambda v: (bool(v.get("lts")), numbers(v["version"])), default=None)
    if not versions:
        raise UserError("Node.js konnte nicht geladen werden.", "Prüfe die Internetverbindung und versuche es noch einmal.")
    if not best:
        raise UserError(f"Das Programm braucht Node.js {wanted}. Diese Version gibt es nicht.", "Melde das beim Projekt auf GitHub.")
    return best["version"]


def pick_go(listing: str, wanted: str, arch: str) -> str:
    system = "linux-arm64" if arch == "aarch64" else "linux-amd64"
    versions = re.findall(rf"^v0\.0\.1-(go\d+\.\d+(?:\.\d+)?)\.{system}$", listing, re.M)
    best = max(versions, key=numbers, default=None)
    if not best:
        raise UserError("Go konnte nicht geladen werden.", "Prüfe die Internetverbindung und versuche es noch einmal.")
    if numbers(best) < numbers(wanted):
        raise UserError(f"Das Programm braucht Go {wanted}. Diese Version gibt es noch nicht.", "Versuche es später noch einmal.")
    return best


class Toolchains:
    """base: Ordner .werkzeuge von Termux aus. download(url, datei) lädt mit Fortschritt."""

    def __init__(self, base: Path, arch: str, download):
        self.base, self.arch, self.download = base, arch, download

    def _place(self, name: str, build) -> str:
        """Legt ein Werkzeug vollständig oder gar nicht an."""
        target = self.base / name
        if target.is_dir():
            return name
        self.base.mkdir(parents=True, exist_ok=True)
        temp = self.base / f"{name}.neu"
        shutil.rmtree(temp, ignore_errors=True)
        temp.mkdir()
        try:
            build(temp).rename(target)
        finally:
            shutil.rmtree(temp, ignore_errors=True)
        return name

    @staticmethod
    def _check(file: Path, expected: str | None) -> None:
        if expected:
            with open(file, "rb") as handle:
                if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                    raise UserError("Die geladene Datei ist beschädigt.", "Versuche es noch einmal.")

    def node(self, wanted: str) -> str:
        version = pick_node(web.fetch_json(f"{NODE}/index.json"), wanted, self.arch)
        full = f"node-{version}-linux-{'arm64' if self.arch == 'aarch64' else 'x64'}"

        def build(temp: Path) -> Path:
            file = temp / "node.tar.xz"
            self.download(f"{NODE}/{version}/{full}.tar.xz", file)
            sums = re.search(rf"^([0-9a-f]{{64}})\s+{re.escape(full)}\.tar\.xz$", web.fetch_text(f"{NODE}/{version}/SHASUMS256.txt"), re.M)
            if not sums:
                raise UserError("Die Prüfsumme von Node.js fehlt.", "Versuche es noch einmal.")
            self._check(file, sums[1])
            with tarfile.open(file) as archive:
                archive.extractall(temp, filter="data")
            return temp / full

        return self._place(f"node-{version}", build) + "/bin"

    def go(self, wanted: str) -> str:
        version = pick_go(web.fetch_text(f"{GO}/list"), wanted, self.arch)
        module = f"v0.0.1-{version}.linux-{'arm64' if self.arch == 'aarch64' else 'amd64'}"

        def build(temp: Path) -> Path:
            file = temp / "go.zip"
            self.download(f"{GO}/{module}.zip", file)
            with zipfile.ZipFile(file) as archive:
                archive.extractall(temp)
            root = temp / f"golang.org/toolchain@{module}"
            for tool in [*(root / "bin").iterdir(), *(root / "pkg/tool").rglob("*")]:
                if tool.is_file():
                    tool.chmod(0o755)  # Zip-Dateien merken sich das nicht
            return root

        return self._place(version, build) + "/bin"

    def rustup(self) -> str:
        """Lädt nur das Installationsprogramm, es läuft danach in Debian."""
        target = f"{'aarch64' if self.arch == 'aarch64' else 'x86_64'}-unknown-linux-gnu"

        def build(temp: Path) -> Path:
            folder = temp / "fertig"
            folder.mkdir()
            self.download(f"{RUSTUP}/{target}/rustup-init", folder / "rustup-init")
            self._check(folder / "rustup-init", web.fetch_text(f"{RUSTUP}/{target}/rustup-init.sha256").split()[0])
            (folder / "rustup-init").chmod(0o755)
            return folder

        return self._place("rustup", build)

    def trim(self, used: set[str]) -> None:
        """Entfernt Werkzeuge, die kein Programm mehr braucht."""
        for folder in self.base.iterdir() if self.base.is_dir() else ():
            if folder.name not in used:
                shutil.rmtree(folder, ignore_errors=True)
