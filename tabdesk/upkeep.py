"""Updates auf einen Blick und Speicherübersicht."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .config import STANDARD_FOLDERS, TRASH_NAME
from .errors import UserError
from .programs import APT_ENV, Programs
from .runner import Run, Step
from .toolchains import DIR as TOOLS
from . import procs

SYSTEM = "linux.updates"  # mit Punkt, damit kein Programm so heißen kann
HERE = Path(__file__).resolve().parent.parent


class Upkeep:
    def __init__(self, programs: Programs, state: Path, trash):
        self.programs, self.state, self.trash = programs, state, trash
        self.platform, self.runner, self.store = programs.platform, programs.runner, programs.store

    # --- Updates ---------------------------------------------------------------

    def check(self, job) -> dict:
        """Sieht für alles Installierte nach, ob es etwas Neueres gibt. Ändert nichts."""
        everything = self.programs.list()
        fresh = True
        if self.platform.programs_dir() is not None:
            try:
                self.programs.apt_update(job)
            except UserError:
                fresh = False
        upgrades = self._upgrades()

        def one(program: dict) -> dict:
            try:
                state, text = self._state(program, upgrades, fresh, job)
            except (UserError, OSError, subprocess.TimeoutExpired):
                state, text = "unknown", "konnte nicht geprüft werden"
            return {"id": program["id"], "name": program["name"], "state": state, "text": text, "version": program["version"]}

        with ThreadPoolExecutor(4) as pool:
            items = list(pool.map(one, everything))
        job.advance(0)
        return {"programs": items, "tabdesk": self._own(job), "debian": len(upgrades) if fresh else None}

    def _state(self, program: dict, upgrades: dict[str, str], fresh: bool, job) -> tuple[str, str]:
        if program["kind"] == "apt" and program.get("debian"):
            if not fresh:
                return "unknown", "konnte nicht geprüft werden"
            return ("new", f"Version {upgrades[program['repo']]}") if program["repo"] in upgrades else ("ok", "aktuell")
        if program["kind"] in ("binary", "apt"):
            release = self.programs.fetch(f"https://api.github.com/repos/{program['owner']}/{program['repo']}/releases/latest")
            if not isinstance(release, dict) or not release.get("tag_name"):
                return "unknown", "GitHub antwortet nicht, versuche es in einer Stunde noch einmal"
            return ("ok", "aktuell") if release["tag_name"] == program.get("tag") else ("new", f"Version {str(release['tag_name'])[:40]}")
        head = self.programs.remote_head(program, job)
        return ("ok", "aktuell") if not head or head == program["commit"] else ("new", "neuer Stand auf GitHub")

    def _upgrades(self) -> dict[str, str]:
        """Debian-Pakete, für die eine neuere Version bereitliegt."""
        try:
            text = self.platform.run_debian(["apt-get", "-s", "-o", "Debug::NoLocking=1", "upgrade", "--with-new-pkgs"], timeout=120, cwd="/", env=APT_ENV).stdout
        except (OSError, subprocess.TimeoutExpired):
            return {}
        return dict(re.findall(r"^Inst (\S+) \[[^\]]*\] \((\S+)", text, re.M))

    def _own(self, job) -> bool | None:
        """Gibt es ein neueres TabDesk? None, wenn sich das nicht feststellen lässt."""
        if not (HERE / ".git").exists():
            return None
        try:
            here = self.programs._git("-C", str(HERE), "rev-parse", "HEAD").strip()
            there = self.programs._git("-C", str(HERE), "ls-remote", "origin", "refs/heads/main", job=job).split()
        except UserError:
            return None
        return there[0] != here if there else None

    def upgrade_debian(self) -> Run:
        if any(r.program == SYSTEM for r in self.runner.active()):
            raise UserError("Debian wird schon aktualisiert.", "Sieh unter „Laufende Programme“ nach.", 409, "running")

        def command(*args: str) -> list[str]:
            return self.platform.debian_command(["apt-get", *args], cwd="/", env={procs.MARK: "{run}", **APT_ENV})

        steps = [Step("Paketliste laden", command("update")),
                 Step("Pakete aktualisieren", command("-y", "-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold", "upgrade", "--with-new-pkgs")),
                 Step("Aufräumen", command("clean"))]
        return self.runner.start(Run("Debian aktualisieren", "install", steps, program=SYSTEM))

    # --- Speicher ------------------------------------------------------------------

    def storage(self, job) -> dict:
        def size(path: Path | None, skip: tuple[Path, ...] = ()) -> int:
            return used(path, job, skip) if path else 0

        disk = shutil.disk_usage(self.store.root)
        folders = []
        for path in sorted(self.store.root.iterdir(), key=lambda p: (p.name not in STANDARD_FOLDERS, p.name.casefold())):
            if path.is_dir() and not path.is_symlink() and path.name != TRASH_NAME:
                folders.append({"name": path.name, "path": self.store.virtual(path), "size": size(path)})
        base = self.platform.programs_dir()
        programs = []
        for program in self.programs.list():
            versions = base / program["id"]
            old = (program.get("previous") or {}).get("version")
            before = size(versions / old) if old else 0
            own = size(versions) - before
            if program["kind"] == "apt":
                own += self._package_size(program)
            programs.append({"id": program["id"], "name": program["name"], "size": own, "previous": before, "shared": program["kind"] == "apt"})
        rootfs = self.platform.container_rootfs()
        inside = tuple(p for p in (base,) if p)
        cache = rootfs / "var/cache/apt/archives" if rootfs else None
        debian_cache = size(cache)
        return {
            "total": disk.total, "free": disk.free, "folders": folders, "trash": size(self.trash.dir), "programs": sorted(programs, key=lambda p: -p["size"]),
            "tools": size(base / TOOLS) if base else 0, "debian": size(rootfs, inside) - debian_cache if rootfs else None, "debian_cache": debian_cache,
            "windows": size(self.state / "windows") + size(self.platform.wine_home()), "previews": size(self.state / "vorschau"), "logs": size(self.state / "logs"),
        }

    def _package_size(self, program: dict) -> int:
        try:
            text = self.platform.run_debian(["dpkg-query", "-W", "-f", "${Installed-Size}", program["repo"] if program.get("debian") else program.get("apt_package") or program["id"]], cwd="/").stdout
        except (OSError, subprocess.TimeoutExpired):
            return 0
        return int(text) * 1024 if text.isdigit() else 0

    def clean(self, what: object, confirm: object) -> dict:
        """Löscht endgültig, deshalb nur nach Nachfrage. Dateien des Nutzers sind nie dabei."""
        if confirm is not True:
            raise UserError("Endgültiges Löschen braucht eine Bestätigung.")
        if what == "debian_cache":
            with self.runner.apt:
                self.platform.run_debian(["apt-get", "clean"], timeout=120, cwd="/", env=APT_ENV)
        elif what == "previews":
            shutil.rmtree(self.state / "vorschau", ignore_errors=True)
        elif what == "previous":
            for program in self.programs.list():
                self.programs.drop_previous(program["id"])
        else:
            raise UserError("Das kann TabDesk nicht löschen.")
        return {"ok": True}


def used(path: Path, job=None, skip: tuple[Path, ...] = ()) -> int:
    """Belegter Speicher eines Ordners. Folgt keinen Verknüpfungen und zählt mehrfach verlinkte Dateien einmal."""
    total, seen, stack, count = 0, set(), [os.fspath(path)], 0
    leave = {os.fspath(p) for p in skip}
    while stack:
        try:
            with os.scandir(stack.pop()) as items:
                for item in items:
                    count += 1
                    if job and count % 2000 == 0:
                        job.advance(0)
                    try:
                        if item.is_dir(follow_symlinks=False):
                            if item.path not in leave:
                                stack.append(item.path)
                            continue
                        info = item.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if info.st_nlink > 1:
                        if (info.st_dev, info.st_ino) in seen:
                            continue
                        seen.add((info.st_dev, info.st_ino))
                    total += min(info.st_blocks * 512, info.st_size) if info.st_blocks else info.st_size
        except OSError:
            continue
    return total
