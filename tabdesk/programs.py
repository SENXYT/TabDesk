"""Installierte Programme: prüfen, einrichten, starten, aktualisieren, entfernen.

Jede Installation liegt in einem eigenen Ordner <Programm>/v-<Zufall>/ mit code/ und venv/.
Eine Aktualisierung entsteht daneben und ersetzt die alte erst, wenn alles geklappt hat.
"""

from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import re
import secrets
import shlex
import shutil
import subprocess
import tarfile
import threading
import time
import zipfile
from pathlib import Path

from packaging.version import InvalidVersion, Version

from . import analyze, catalog, diagnose, forms, procs, web
from .config import write_private
from .desktop import Desktop
from .errors import UserError
from .files import FileStore, clean_name, safe_name
from .platforms import Platform
from .runner import CommandFailed, Run, Runner, Step, Stopped, strip_ansi
from .toolchains import DIR as TOOLS, Toolchains

log = logging.getLogger("tabdesk")

FIELD_TYPES = ("file", "files", "folder", "save", "text", "number", "choice", "switch")
CACHE_DIRS = {".git", "node_modules", "__pycache__", "build", "dist", ".cache", ".pytest_cache", ".mypy_cache"}
APT_ENV = {"DEBIAN_FRONTEND": "noninteractive", "LC_ALL": "C.UTF-8"}
MAX_SAVE = 2 * 1024**3
SYSTEM_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


class _Cancel:
    """Lässt Git abbrechen, wenn der Nutzer die Installation stoppt."""

    def __init__(self, run: Run):
        self.run = run

    def advance(self, amount: int) -> None:
        if self.run.stopping:
            raise Stopped


def parse_repo(text: object) -> tuple[str, str, str]:
    """GitHub-Link → (Besitzer, Name, Zweig)."""
    url = text.strip() if isinstance(text, str) else ""
    match = re.match(r"(?:https?://)?(?:www\.)?github\.com/([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9._-]+?)(?:\.git)?(?:/(?:tree|blob)/([^/?#\s]+))?(?:[/?#]\S*)?$", url, re.I) \
        or re.match(r"git@github\.com:([A-Za-z0-9][A-Za-z0-9-]*)/([A-Za-z0-9._-]+?)(?:\.git)?()$", url)
    if not match or match[2] in (".", ".."):
        raise UserError("Das ist kein Link zu einem GitHub-Projekt.", "Er sieht so aus: https://github.com/name/projekt", code="bad_url")
    branch = match[3] or ""
    if branch and not re.fullmatch(r"[A-Za-z0-9][\w./-]*", branch):
        branch = ""
    return match[1], match[2], branch


class Programs:
    def __init__(self, platform: Platform, state: Path, store: FileStore, runner: Runner, desktop: Desktop,
                 github: str = "https://github.com", fetch: analyze.Fetch = web.fetch_json, peek=web.peek_archive, probe=web.probe_programs):
        self.platform, self.store, self.runner, self.desktop = platform, store, runner, desktop
        self.dir = state / "programs"
        self.github, self.fetch, self.peek, self.probe = github, fetch, peek, probe
        self.plans: dict[str, dict] = {}
        self.lock = threading.RLock()

    # --- Gespeicherte Programme -----------------------------------------------------------

    def list(self) -> list[dict]:
        result = []
        for file in self.dir.glob("*.json") if self.dir.is_dir() else ():
            try:
                result.append(json.loads(file.read_text("utf-8")))
            except (OSError, ValueError):
                log.error("Programmdatei nicht lesbar: %s", file.name)
        return sorted(result, key=lambda p: p["name"].casefold())

    def get(self, pid: object) -> dict:
        if isinstance(pid, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]*", pid):
            try:
                return json.loads((self.dir / f"{pid}.json").read_text("utf-8"))
            except (OSError, ValueError):
                pass
        raise UserError("Dieses Programm ist nicht installiert.", "Öffne „Programme“ und sieh in der Liste nach.", 404, "not_found")

    def _save(self, program: dict) -> dict:
        self.dir.mkdir(mode=0o700, exist_ok=True)
        write_private(self.dir / f"{program['id']}.json", json.dumps(program, ensure_ascii=False))
        return program

    # --- Orte: host = von Termux aus, guest = in Debian -------------------------------------------

    def _host(self, *parts: str) -> Path:
        base = self.platform.programs_dir()
        if base is None:
            raise UserError("Debian ist noch nicht eingerichtet.", "Öffne Termux und starte: bash ~/TabDesk/install.sh", 409, "no_debian")
        return base.joinpath(*parts)

    def _guest(self, *parts: str) -> str:
        return "/".join([self.platform.guest_programs, *parts])

    def _debian(self, argv: list[str], cwd: str, env: dict[str, str] | None = None) -> list[str]:
        return self.platform.debian_command(argv, cwd=cwd, env={procs.MARK: "{run}", "PYTHONUNBUFFERED": "1", "LANG": "C.UTF-8", **(env or {})})

    def _remove_dir(self, *parts: str) -> None:
        """Löscht in Debian, weil proot dort versteckte Hilfsdateien verwaltet."""
        if not all(re.fullmatch(r"[a-z0-9][a-z0-9-]*", p) for p in parts) or not parts:
            raise ValueError("ungültiger Programmordner")
        host = self._host(*parts)
        if not host.exists():
            return
        try:
            self.platform.run_debian(["rm", "-rf", "--", self._guest(*parts)], timeout=600, cwd="/")
        except (OSError, subprocess.TimeoutExpired):
            pass
        if host.exists():
            shutil.rmtree(host, ignore_errors=True)

    def clean_up(self) -> None:
        """Entfernt Reste abgebrochener Installationen."""
        base = self.platform.programs_dir()
        if base is None or not base.is_dir():
            return
        found = [(f, [v.name for v in f.iterdir() if re.fullmatch(r"v-[0-9a-f]{8}", v.name)]) for f in base.iterdir() if f.is_dir()]
        with self.lock:
            used = {(p["id"], p["version"]) for q in [*self.list(), *self.plans.values()] for p in (q, q.get("previous")) if p}
        for folder, versions in found:
            for version in versions:
                if (folder.name, version) not in used:
                    self._remove_dir(folder.name, version)
            try:
                folder.rmdir()  # klappt nur, wenn er leer ist
            except OSError:
                pass
        self._trim_tools()

    def _trim_tools(self) -> None:
        with self.lock:
            if not any(r.kind == "install" for r in self.runner.active()):
                self._tools().trim({t for q in self.list() for p in (q, q.get("previous") or {}) for t in p.get("tools", [])})

    def _tools(self, download=None) -> Toolchains:
        return Toolchains(self._host(TOOLS), self.platform.arch(), download)

    # --- Prüfen --------------------------------------------------------------------------------------

    def _git(self, *args: str, job=None) -> str:
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true", "LC_ALL": "C"}
        try:
            process = subprocess.Popen(["git", "-c", "core.hooksPath=/dev/null", "-c", "credential.helper=", *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.PIPE, text=True, errors="replace", env=env)
        except FileNotFoundError:
            raise UserError("Git fehlt in Termux.", "Starte: bash ~/TabDesk/install.sh") from None
        deadline = time.monotonic() + 1200
        try:
            while True:
                try:
                    out, err = process.communicate(timeout=0.3)
                    break
                except subprocess.TimeoutExpired:
                    if job:
                        job.advance(0)  # bricht ab, wenn der Nutzer abbricht
                    if time.monotonic() > deadline:
                        raise UserError("Das Laden von GitHub dauert zu lange.", "Prüfe die Internetverbindung und versuche es noch einmal.") from None
        except BaseException:
            process.kill()
            process.communicate()
            raise
        if process.returncode:
            text = err.lower()
            if "remote branch" in text:
                raise UserError("Diesen Zweig gibt es in dem Projekt nicht.", "Benutze den Link zur Startseite des Projekts.")
            if any(s in text for s in ("not found", "could not read username", "authentication failed", "does not exist", "terminal prompts disabled")):
                raise UserError("Dieses Projekt gibt es nicht, oder es ist privat.", "Prüfe den Link. Private Projekte kann TabDesk nicht laden.", code="no_repo")
            if "no space left" in text:
                raise UserError("Der Speicher des Tablets ist voll.", "Lösche große Dateien und versuche es noch einmal.", 507, "no_space")
            log.error("git: %s", err[-2000:])
            raise UserError("GitHub ist nicht erreichbar.", "Prüfe die Internetverbindung und versuche es noch einmal.")
        return out

    def _select(self, code: Path, names: list[str], job) -> None:
        """Lädt nur diese Dateien, alle in einem Rutsch. „git checkout -- Datei …“ würde jede einzeln holen."""
        lines = ["/" + re.sub(r"([\\*?\[\]! ])", r"\\\1", n) for n in names if "\n" not in n]
        (code / ".git/info").mkdir(exist_ok=True)
        (code / ".git/info/sparse-checkout").write_text("\n".join(lines or ["/gibt es nicht"]) + "\n", "utf-8", "replace")
        self._git("-C", str(code), "config", "core.sparseCheckout", "true")
        self._git("-C", str(code), "config", "core.sparseCheckoutCone", "false")
        self._git("-C", str(code), "read-tree", "-mu", "HEAD", job=job)

    def _tag_version(self, remote: str, code: Path, job) -> None:
        """Manche Projekte lesen ihre Versionsnummer aus Git-Tags. Die fehlen, weil nur der neueste Stand geladen wird."""
        text = "".join((code / n).read_text("utf-8", "replace") for n in ("pyproject.toml", "setup.py", "setup.cfg") if (code / n).is_file() and not (code / n).is_symlink())
        if not re.search(r"scm|vcs|dynamic-versioning|versioneer|versioningit|dunamai|pbr", text):
            return
        best = None
        for name in re.findall(r"refs/tags/(\S+?)(?:\^\{\})?$", self._git("ls-remote", "--tags", "--", remote, job=job), re.M):
            try:
                version = Version(re.search(r"\d+(\.\d+)+\S*$", name)[0])
            except (InvalidVersion, TypeError):
                continue
            key = (not version.is_prerelease, version)
            if not best or key > best[0]:
                best = (key, name)
        if best and re.fullmatch(r"[\w][\w./+-]*", best[1]):
            self._git("-C", str(code), "tag", "--", best[1])

    def _slug(self, owner: str, name: str) -> str:
        base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:40] or "programm"
        taken = {p["id"]: p for p in self.list()}
        slug, n = base, 2
        while slug in taken and (taken[slug]["owner"], taken[slug]["repo"]) != (owner, name):
            slug, n = f"{base}-{n}", n + 1
        return slug

    def remote_head(self, program: dict, job=None) -> str:
        remote, branch = f"{self.github}/{program['owner']}/{program['repo']}", program["branch"]
        head = self._git("ls-remote", "--", remote, f"refs/heads/{branch}" if branch else "HEAD", job=job).split()
        return head[0] if head else ""

    def apt_update(self, job) -> None:
        """Lädt die Paketliste. Wartet, bis keine andere Installation läuft."""
        rootfs = self.platform.container_rootfs()
        if rootfs:
            # Kurzbeschreibungen auf Deutsch. „zz“, weil das Debian-Abbild Übersetzungen in einer früheren Datei abschaltet.
            wish = rootfs / "etc/apt/apt.conf.d/zz-tabdesk"
            if not wish.exists():
                wish.write_text('#clear Acquire::Languages;\nAcquire::Languages { "de"; };\n', "utf-8")
        while not self.runner.apt.acquire(timeout=0.5):
            job.advance(0)
        try:
            process = subprocess.Popen(self._debian(["apt-get", "update"], "/", APT_ENV), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
            deadline = time.monotonic() + 600
            while True:
                try:
                    _, err = process.communicate(timeout=0.4)
                    break
                except subprocess.TimeoutExpired:
                    try:
                        job.advance(0)
                    except BaseException:
                        process.terminate()
                        process.communicate()
                        raise
                    if time.monotonic() > deadline:
                        process.terminate()
        finally:
            self.runner.apt.release()
        # Auch ohne Internet meldet apt-get Erfolg, schreibt aber Warnungen.
        if process.returncode or "Failed to fetch" in err:
            log.error("apt-get update: %s", err[-1000:])
            raise UserError("Debian konnte die Paketliste nicht laden.", "Prüfe die Internetverbindung und versuche es noch einmal.")

    def inspect_debian(self, package: object, job, update: dict | None = None) -> dict:
        """Plan für ein Programm aus der Paketsammlung von Debian. Installiert noch nichts."""
        if not isinstance(package, str) or not re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", package):
            raise UserError("Dieses Paket gibt es nicht.")
        pid = update["id"] if update else self._slug("debian", package)
        if not update and (self.dir / f"{pid}.json").exists():
            raise UserError(f"„{self.get(pid)['name']}“ ist schon installiert.", "Öffne es auf dem Schreibtisch.", 409, "installed", program=pid)
        self._host()
        text = self.platform.run_debian(["apt-cache", "show", "--no-all-versions", package], timeout=60, cwd="/").stdout
        info = dict(re.findall(r"^(Version|Description)(?:-(?!md5)\w+)?: (.+)$", text, re.M))
        if not info.get("Version"):
            raise UserError("Dieses Programm gibt es in Debian nicht (mehr).", "Lade die Liste im Katalog neu.")
        job.advance(0)
        if update and self._debian_version(package) == info["Version"]:
            return {"current": True}
        extras = [(n, why) for n, why in catalog.EXTRA.get(package, []) if self._debian_knows(n)]
        cost = self._debian_cost([package, *(n for n, _ in extras)])
        name, about = catalog.KNOWN.get(package, (package, info.get("Description", "")))
        fields = self._clean_fields(catalog.FIELDS.get(package, []))
        plan = {
            "kind": "apt", "debian": True, "starts": [{"label": package, "argv": ["{binary}"], "file": "", "cwd": "results", "fields": fields}],
            "packages": [{"name": package, "spec": "", "version": info["Version"], "size": cost.get("load"), "state": "ok",
                          "note": f"mit {cost['count'] - 1} {'weiteren Paketen' if cost['count'] > 2 else 'weiteren Paket'}, braucht {cost['room']} Platz" if cost.get("count", 0) > 1 else "fertiges Paket aus Debian"}],
            "apt": [{"name": n, "why": why, "on": True} for n, why in extras], "notes": [], "blockers": [catalog.REFUSE[package]] if package in catalog.REFUSE else [],
            "gui": "", "install": {"package": package, "tag": info["Version"]}, "fields": [], "tools": [], "files": 0,
            "id": pid, "version": f"v-{secrets.token_hex(4)}", "owner": "debian", "repo": package, "branch": "", "commit": "", "name": update["name"] if update else name, "plan": secrets.token_hex(8),
            "source": f"https://packages.debian.org/{package}", "about": about[:300], "stars": None, "archived": False, "update": bool(update), "added": update.get("added", []) if update else [],
        }
        with self.lock:
            self.plans[plan["plan"]] = plan
        self._host(pid, plan["version"], "code").mkdir(parents=True)
        return plan

    def _debian_version(self, package: str) -> str:
        """Installierte Version oder leer."""
        done = self.platform.run_debian(["dpkg-query", "-W", "-f", "${db:Status-Status} ${Version}", package], cwd="/")
        state, _, version = done.stdout.partition(" ")
        return version if state == "installed" else ""

    def _debian_knows(self, package: str) -> bool:
        return "Version:" in self.platform.run_debian(["apt-cache", "show", "--no-all-versions", package], cwd="/").stdout

    def _debian_cost(self, packages: list[str]) -> dict:
        """Fragt apt, was geladen würde. „--assume-no“ installiert nichts."""
        try:
            text = self.platform.run_debian(["apt-get", "install", "--assume-no", "--no-install-recommends", "-o", "Debug::NoLocking=1", *packages], timeout=90, cwd="/", env=APT_ENV).stdout
        except (OSError, subprocess.TimeoutExpired):
            return {}
        units = {"B": 1, "kB": 1000, "MB": 1000**2, "GB": 1000**3}
        count, load = re.search(r"(\d+) newly installed", text) or re.search(r"Installing: (\d+)", text), re.search(r"(?:Need to get|Download size:) (?:[\d.,]+ (?:\w+ )?/ ?)?([\d.,]+) (\w+)", text)
        room = re.search(r"([\d.,]+ \w+) (?:of additional disk space|will be used|disk space will be used)|Space needed: ([\d.,]+ \w+)", text)
        return {"count": int(count[1]) if count else 0, "load": int(float(load[1].replace(",", "")) * units.get(load[2], 1)) if load else None,
                "room": (room[1] or room[2]).replace(".", ",") if room else "etwas"}

    def inspect(self, url: object, job, update: dict | None = None) -> dict:
        if update and update.get("debian"):
            return self.inspect_debian(update["repo"], job, update)
        owner, name, branch = (update["owner"], update["repo"], update["branch"]) if update else parse_repo(url)
        pid = update["id"] if update else self._slug(owner, name)
        if not update and (self.dir / f"{pid}.json").exists():
            raise UserError(f"„{self.get(pid)['name']}“ ist schon installiert.", "Öffne das Programm und tippe dort auf „Aktualisieren“.", 409, "installed", program=pid)
        self.store.need_space(500 * 1024 * 1024)
        remote = f"{self.github}/{owner}/{name}"
        if update:
            if self.remote_head(update, job) == update["commit"] and update["kind"] not in ("binary", "apt"):
                return {"current": True}
        version = f"v-{secrets.token_hex(4)}"
        folder = self._host(pid, version)
        # Vorläufig eintragen, damit das Aufräumen diesen Ordner nicht anfasst.
        plan_id = secrets.token_hex(8)
        with self.lock:
            self.plans[plan_id] = {"id": pid, "version": version}
        folder.mkdir(parents=True)
        try:
            self._git("clone", "--quiet", "--depth", "1", "--filter=blob:none", "--no-checkout", "--no-tags", "--single-branch", *([f"--branch={branch}"] if branch else []), "--", remote, str(folder / "code"), job=job)
            commit = self._git("-C", str(folder / "code"), "rev-parse", "HEAD").strip()
            # Erst nur Inhaltsverzeichnis und die paar Dateien, die für die Prüfung nötig sind.
            names = [n for n in self._git("-C", str(folder / "code"), "ls-tree", "-r", "-z", "--name-only", "HEAD", job=job).split("\0") if n]
            self._select(folder / "code", analyze.wanted_files(names), job)
            self._tag_version(remote, folder / "code", job)
            about = self.fetch(f"https://api.github.com/repos/{owner}/{name}")
            about = about if isinstance(about, dict) else {}
            release = self.fetch(f"https://api.github.com/repos/{owner}/{name}/releases/latest")
            job.advance(0)
            apt_names = self.apt_names()
            plan = analyze.analyze(folder / "code", name, fetch=self.fetch, python=self.platform.guest_python(), arch=self.platform.arch(), release=release,
                                   peek=self.peek, apt_names=apt_names, names=names, debian=self._debian_package(owner, name, about.get("homepage"), apt_names),
                                   probe=lambda url, file, arch: self.probe(url, file, arch, analyze.elf_head))
            if update and plan["kind"] in ("binary", "apt") and plan["install"].get("tag") == update.get("tag"):
                self.discard(plan_id)
                return {"current": True}
            job.advance(0)
        except BaseException:
            self.discard(plan_id)
            raise
        plan.update(id=pid, version=version, owner=owner, repo=name, branch=branch, commit=commit, name=update["name"] if update else name, plan=plan_id,
                    source=f"https://github.com/{owner}/{name}", about=str(about.get("description") or "")[:300], stars=about.get("stargazers_count"),
                    archived=bool(about.get("archived")), update=bool(update), files=len(names), added=update.get("added", []) if update else [])
        if plan["archived"]:
            plan["notes"].append("Das Projekt wird nicht mehr weiterentwickelt.")
        if not plan["kind"]:
            self._remove_dir(pid, version)
            with self.lock:
                self.plans.pop(plan_id, None)
            return {k: plan[k] for k in ("name", "source", "about", "blockers", "kind", "update")}
        with self.lock:
            self.plans[plan_id] = plan
        return plan

    def discard(self, plan_id: object) -> None:
        with self.lock:
            plan = self.plans.pop(plan_id, None) if isinstance(plan_id, str) else None
        if plan:
            self._remove_dir(plan["id"], plan["version"])
            try:
                self._host(plan["id"]).rmdir()
            except OSError:
                pass

    # --- Installieren ----------------------------------------------------------------------------------

    def install(self, plan_id: object, start: object, apt: object, name: object = None) -> Run:
        with self.lock:
            plan = self.plans.get(plan_id) if isinstance(plan_id, str) else None
            if not plan or not plan.get("kind"):
                raise UserError("Diese Prüfung ist abgelaufen.", "Füge den Link noch einmal ein.", 409, "expired")
            if type(start) is not int or not 0 <= start < len(plan["starts"]):
                raise UserError("Es ist kein Startbefehl ausgewählt.")
            if self.runner.active(plan["id"]):
                raise UserError(f"„{plan['name']}“ läuft gerade.", "Stoppe das Programm zuerst.", 409, "running")
            offered = [a["name"] for a in plan["apt"]]
            wanted = [a for a in offered if isinstance(apt, list) and a in apt]
            plan = {**plan, "name": clean_name(name)[:60] if name else plan["name"], "start": start, "apt_chosen": wanted}
            self.plans[plan_id] = {"id": plan["id"], "version": plan["version"]}
        run = Run(f"{plan['name']} {'aktualisieren' if plan['update'] else 'installieren'}", "install", self._steps(plan), program=plan["id"],
                  on_end=lambda r: self._finish(plan, plan_id, r))
        return self.runner.start(run)

    def _steps(self, plan: dict) -> list[Step]:
        code, venv = self._guest(plan["id"], plan["version"], "code"), self._guest(plan["id"], plan["version"], "venv")
        how, kind = plan["install"], plan["kind"]
        steps = []
        if kind not in ("binary", "apt"):
            steps.append(Step("Quelltext von GitHub laden", lambda run: self._load_source(plan, run)))
        apt = [a for a in plan["apt_chosen"] if not self._apt_installed(a)]
        if kind == "apt" and how.get("package"):
            plan["apt_before"] = self._apt_installed(how["package"])
            apt.append(how["package"])
        if plan.get("debian"):
            plan["apt_new"] = [a for a in apt if a != how["package"]]
        if apt or kind == "apt":
            steps.append(Step("Debian-Paketliste laden", self._debian(["apt-get", "update"], "/", APT_ENV)))
        if apt:
            steps += [Step("Debian-Pakete installieren", self._debian(["apt-get", "install", "-y", "--no-install-recommends", *apt], "/", APT_ENV))]
        if plan["kind"] == "python":
            pip = self._pip(venv)
            site = ["--system-site-packages"] if {"python3-tk", "python3-gi"} & set(plan["apt_chosen"]) else []
            if how.get("python"):
                steps += self._python_steps(plan, how["python"], venv, code)
            else:
                steps.append(Step("Python-Umgebung anlegen", self._debian(["python3", "-m", "venv", *site, venv], code)))
            if how["requirements"]:
                steps.append(Step("Python-Pakete installieren", self._debian([*pip, "-r", how["requirements"]], code)))
            if how["names"]:
                steps.append(Step("Python-Pakete installieren", self._debian([*pip, "--", *how["names"]], code)))
            if how["package"]:
                steps.append(Step("Programm einrichten", self._debian([*pip, "--", f".[{','.join(how['extras'])}]" if how.get("extras") else "."], code)))
        elif plan["kind"] == "node":
            steps += self._node_steps(plan, venv, code)
        elif kind == "go":
            steps += self._go_steps(plan, venv, code)
        elif kind == "rust":
            steps += self._rust_steps(plan, venv, code)
        elif kind == "apt":
            if how.get("url"):
                steps += [Step("Debian-Paket laden", lambda run: self._load_deb(plan, run)),
                          Step("Debian-Paket installieren", self._debian(["apt-get", "install", "-y", "--no-install-recommends", f"{code}/paket.deb"], "/", APT_ENV))]
            steps.append(Step("Programm suchen", lambda run: self._find_apt_program(plan, run)))
        elif kind == "binary":
            steps.append(Step("Fertiges Programm laden", lambda run: self._load_binary(plan, run)))
            if how["name"].lower().endswith(".appimage"):
                # AppImages hängen sich sonst selbst als Laufwerk ein, das geht ohne Root nicht.
                steps += [Step("AppImage entpacken", self._debian([f"{code}/programm.AppImage", "--appimage-extract"], code)),
                          Step("Aufräumen", self._debian(["rm", "-f", "--", f"{code}/programm.AppImage"], "/"))]
        for extra in plan.get("added", []):
            if extra["kind"] == "pip" and kind == "python":
                steps.append(Step("Nachinstalliertes Paket", self._debian([*self._pip(venv), "--", extra["name"]], code)))
        steps.append(Step("Abschließen", lambda run: self._manifest(plan)))
        return steps

    @staticmethod
    def _pip(venv: str) -> list[str]:
        return [f"{venv}/bin/python", "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check", "--progress-bar", "off"]

    def _late(self, title: str, build) -> Step:
        """Schritt, dessen Befehl erst feststeht, wenn die Schritte davor fertig sind."""
        def action(run: Run) -> None:
            argv, cwd, env = build(run)
            code = self.runner.execute(run, self._debian(argv, cwd, env))
            if code:
                raise CommandFailed(code)
        return Step(title, action)

    def _load_source(self, plan: dict, run: Run) -> None:
        code = self._host(plan["id"], plan["version"], "code")
        self.store.need_space(500 * 1024 * 1024)
        self._git("-C", str(code), "sparse-checkout", "disable", job=_Cancel(run))
        self._git("-C", str(code), "reset", "--quiet", "--hard", "HEAD", job=_Cancel(run))
        self.runner.write(run, f"{sum(1 for _ in self._walk(code))} Dateien geladen\r\n".encode())

    def _downloader(self, run: Run):
        return lambda url, target: self._load_file(run, url, target)

    def _use_tool(self, plan: dict, name: str) -> None:
        plan["tools_used"] = sorted({*plan.get("tools_used", []), name.split("/")[0]})

    def _python_steps(self, plan: dict, version: str, venv: str, code: str) -> list[Step]:
        """Andere Python-Version als in Debian, geladen mit uv."""
        uv, target = self._guest(TOOLS, "uv"), self._guest(TOOLS, f"python-{version}")
        env = {"UV_PYTHON_INSTALL_DIR": target, "UV_LINK_MODE": "copy", "UV_NO_CACHE": "1", "UV_PYTHON_PREFERENCE": "only-managed", "UV_NO_CONFIG": "1"}
        self._use_tool(plan, "uv")
        self._use_tool(plan, f"python-{version}")
        return [Step(f"Python {version} vorbereiten", self._debian(["python3", "-m", "venv", uv], "/")),
                Step(f"Python {version} vorbereiten", self._debian([*self._pip(uv), "--upgrade", "uv"], "/")),
                Step(f"Python {version} laden", self._debian([f"{uv}/bin/uv", "python", "install", "--no-bin", version], "/", env)),
                Step("Python-Umgebung anlegen", self._debian([f"{uv}/bin/uv", "venv", "--seed", "--python", version, venv], code, env))]

    def _node_steps(self, plan: dict, venv: str, code: str) -> list[Step]:
        how, tool = plan["install"], plan["install"]["manager"]
        env = {"npm_config_update_notifier": "false", "npm_config_fund": "false", "npm_config_cache": f"{venv}/zwischenlager", "COREPACK_ENABLE_STRICT": "0", "NEXT_TELEMETRY_DISABLED": "1"}

        def node(run: Run) -> None:
            plan["path"] = self._tools(self._downloader(run)).node(how["node"])
            self._use_tool(plan, plan["path"])

        def call(program: str, *args: str):
            def build(run: Run):
                folder = self._guest(TOOLS, plan["path"])
                full = f"{folder}/{program}" if program in ("node", "npm") else f"{venv}/bin/{program}"
                return [full, *args], code, {**env, "PATH": f"{venv}/bin:{folder}:{SYSTEM_PATH}"}
            return build

        steps = [Step("Node.js laden", node)]
        if tool != "npm":
            version = how["manager_version"]
            package = "@yarnpkg/cli-dist" if tool == "yarn" and version and int(version.split(".")[0]) > 1 else tool
            steps.append(self._late(f"{tool} einrichten", call("npm", "install", "--global", "--no-audit", "--prefix", venv, f"{package}@{version}" if version else package)))
        install = {"npm": ["ci" if how["lock"] else "install", "--no-audit", *([] if how["dev"] else ["--omit=dev"])],
                   "pnpm": ["install", "--store-dir", f"{venv}/zwischenlager/pnpm", "--package-import-method", "copy"]}.get(tool, ["install"])
        steps.append(self._late("Zusatzpakete installieren", call(tool, *install)))
        if how["build"]:
            steps.append(self._late("Programm bauen", call(tool, "run", "build")))
        steps.append(Step("Aufräumen", self._debian(["rm", "-rf", "--", f"{venv}/zwischenlager"], "/")))
        return steps

    def _go_steps(self, plan: dict, venv: str, code: str) -> list[Step]:
        how = plan["install"]

        def go(run: Run) -> None:
            plan["go"] = self._tools(self._downloader(run)).go(how["go"])
            self._use_tool(plan, plan["go"])

        def build(name: str, target: str):
            env = {"GOPATH": f"{venv}/bau/pfad", "GOCACHE": f"{venv}/bau/lager", "GOTMPDIR": "/tmp", "GOFLAGS": "-modcacherw -buildvcs=false", "GOTOOLCHAIN": "local", "GOTELEMETRY": "off", "CGO_ENABLED": "1" if how["cgo"] else "0"}
            return lambda run: ([f"{self._guest(TOOLS, plan['go'])}/go", "build", "-v", "-trimpath", "-ldflags=-s -w", "-o", f"{venv}/bin/{name}", target], code, env)

        chosen = plan["starts"][plan["start"]]["label"]
        plan["starts"], plan["start"] = [plan["starts"][plan["start"]]], 0  # nur das Gewählte bauen
        return [Step("Go laden", go), self._late("Programm bauen", build(chosen, how["targets"][chosen])), Step("Aufräumen", self._debian(["rm", "-rf", "--", f"{venv}/bau"], "/"))]

    def _rust_steps(self, plan: dict, venv: str, code: str) -> list[Step]:
        how, base = plan["install"], self._guest(TOOLS, "rust")
        env = {"RUSTUP_HOME": f"{base}/rustup", "CARGO_HOME": f"{base}/cargo", "RUSTUP_INIT_SKIP_PATH_CHECK": "yes", "CARGO_BUILD_JOBS": str(min(4, os.cpu_count() or 1)),
               "CARGO_NET_GIT_FETCH_WITH_CLI": "true", "CARGO_TARGET_DIR": f"{venv}/bau", "PATH": f"{base}/cargo/bin:{SYSTEM_PATH}"}

        def rustup(run: Run) -> None:
            self.store.need_space(3 * 1024**3)
            self._tools(self._downloader(run)).rustup()
            for name in ("rust", "rustup"):
                self._use_tool(plan, name)

        chosen = plan["starts"][plan["start"]]["label"]
        plan["starts"], plan["start"] = [plan["starts"][plan["start"]]], 0
        return [Step("Rust laden", rustup),
                Step("Rust einrichten", self._debian([self._guest(TOOLS, "rustup", "rustup-init"), "-y", "--no-modify-path", "--profile", "minimal"], "/", env)),
                Step("Programm bauen", self._debian([f"{base}/cargo/bin/cargo", "install", "--path", how["folder"], "--bin", chosen, "--root", venv, *(["--locked"] if how["locked"] else [])], code, env)),
                Step("Aufräumen", self._debian(["rm", "-rf", "--", f"{venv}/bau", f"{base}/cargo/registry"], "/"))]

    def apt_names(self) -> set[str] | None:
        """Alle Pakete, die Debian kennt. None, wenn die Liste fehlt."""
        try:
            return set(self.platform.run_debian(["apt-cache", "pkgnames"], timeout=60, cwd="/").stdout.split()) or None
        except (OSError, subprocess.TimeoutExpired):
            return None

    def _apt_installed(self, name: str) -> bool:
        rootfs = self.platform.container_rootfs()
        info = rootfs / "var/lib/dpkg/info" if rootfs else None
        return bool(info and info.is_dir() and ((info / f"{name}.list").exists() or any(info.glob(f"{name}:*.list"))))

    def _debian_package(self, owner: str, repo: str, homepage: object, names: set[str] | None) -> dict | None:
        """Gleichnamiges Debian-Paket, aber nur wenn es nachweislich dasselbe Projekt ist."""
        name = repo.lower()
        if not names or name not in names or not re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", name):
            return None
        try:
            text = self.platform.run_debian(["apt-cache", "show", "--no-all-versions", name], timeout=60, cwd="/").stdout
        except (OSError, subprocess.TimeoutExpired):
            return None
        info = dict(re.findall(r"^(Homepage|Version|Size): (\S+)$", text, re.M))

        def plain(url: object) -> str:
            return re.sub(r"^https?://(www\.)?|(\.git)?/*$", "", str(url or "").lower())

        if not info.get("Version") or plain(info.get("Homepage")) not in {f"github.com/{owner}/{repo}".lower(), plain(homepage)} - {""}:
            return None
        return {"name": name, "version": info["Version"], "size": int(info["Size"]) if info.get("Size", "").isdigit() else None}

    def _load_deb(self, plan: dict, run: Run) -> None:
        code = self._host(plan["id"], plan["version"], "code")
        shutil.rmtree(code)
        code.mkdir()
        self._load_file(run, plan["install"]["url"], code / "paket.deb", plan["install"]["digest"])
        guest = self._guest(plan["id"], plan["version"], "code", "paket.deb")
        name = self.platform.run_debian(["dpkg-deb", "-f", guest, "Package"], cwd="/").stdout.strip()
        if not re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", name):
            raise UserError("Das Debian-Paket ist beschädigt.", "Versuche es noch einmal.")
        plan["install"]["package"] = name
        plan["apt_before"] = self._apt_installed(name)

    def _find_apt_program(self, plan: dict, run: Run) -> None:
        """Sucht den Befehl, den das Debian-Paket mitbringt. Das Projekt von GitHub wird nicht gebraucht."""
        code = self._host(plan["id"], plan["version"], "code")
        shutil.rmtree(code)
        code.mkdir()
        package = plan["install"]["package"]
        listing = self.platform.run_debian(["dpkg", "-L", package], cwd="/").stdout
        found = re.findall(r"^(/(?:usr/(?:local/)?)?(?:s?bin|games)/[\w.+-]+)$", listing, re.M)
        # Menüeinträge nennen das Programm auch dann, wenn es unter /opt liegt.
        entries = re.findall(r"^/usr/share/applications/[\w.+-]+\.desktop$", listing, re.M)
        if not found and not entries:
            # Sammelpakete enthalten selbst nichts. Das Programm steckt dann in einem Paket mit ähnlichem Namen.
            needs = self.platform.run_debian(["dpkg-query", "-W", "-f", "${Depends}", package], cwd="/").stdout
            parts = [n for n in re.findall(r"(?:^|, )([a-z0-9][a-z0-9+.-]+)", needs) if n.split("-")[0] == package.split("-")[0]]
            listing = self.platform.run_debian(["dpkg", "-L", *parts[:20]], cwd="/").stdout if parts else ""
            found = re.findall(r"^(/(?:usr/(?:local/)?)?(?:s?bin|games)/[\w.+-]+)$", listing, re.M)
            entries = re.findall(r"^/usr/share/applications/[\w.+-]+\.desktop$", listing, re.M)
        menu = self.platform.run_debian(["cat", "--", *entries[:20]], cwd="/").stdout if entries else ""
        windows = _menu_programs(menu)
        found += [w for w in windows if w not in found and w in listing.splitlines()]
        if not found:
            raise UserError("In dem Debian-Paket ist kein Programm zum Starten.", "Vielleicht ist es nur eine Bibliothek.")
        repo = plan["repo"].lower()
        known = catalog.COMMAND.get(package) if plan.get("debian") else None
        shown = {Path(w).name for w in windows}
        plan["binary"] = known if known and (known in found or self._debian_file(known)) else min(found, key=lambda p: (Path(p).name.lower() != repo, Path(p).name not in shown, repo not in p.lower(), len(p)))
        if not plan["gui"] and Path(plan["binary"]).name in shown:
            plan["gui"] = "Linux"
        start = plan["starts"][plan["start"]]
        if not start["fields"]:
            start["fields"] = self._clean_fields(_menu_fields(menu, Path(plan["binary"]).name))
        self.runner.write(run, f"Programm gefunden: {plan['binary']}\r\n".encode())

    def _debian_file(self, path: str) -> bool:
        return self.platform.run_debian(["test", "-x", path], cwd="/").returncode == 0

    def _load_binary(self, plan: dict, run: Run) -> None:
        how, arch = plan["install"], self.platform.arch()
        code = self._host(plan["id"], plan["version"]) / "code"
        shutil.rmtree(code)
        code.mkdir()
        file = code / safe_name(how["name"])
        self._load_file(run, how["url"], file, how["digest"])
        if file.suffix.lower() == ".appimage":
            file.rename(code / "programm.AppImage")
            (code / "programm.AppImage").chmod(0o755)
            plan["binary"] = "squashfs-root/AppRun"
            return
        if file.suffix.lower() == ".jar":
            plan["binary"] = file.name
            return
        self._unpack_binary(plan, run, code, file, arch)

    def _load_file(self, run: Run, url: str, file: Path, expected: str = "") -> None:
        digest, last = hashlib.sha256(), 0.0
        done = 0

        def progress(amount: int) -> None:
            nonlocal last, done
            done += amount
            if run.stopping:
                raise Stopped
            if time.monotonic() - last > 1:
                last = time.monotonic()
                self.runner.write(run, f"\r{done / 1024**2:.1f} MB geladen".encode())

        with web.open_url(url) as response, open(file, "xb") as writer:
            web.copy(response, writer, progress, self.store.need_space)
        with open(file, "rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        self.runner.write(run, f"\r{done / 1024**2:.1f} MB geladen\r\n".encode())
        if expected.startswith("sha256:") and expected[7:] != digest.hexdigest():
            raise UserError("Die geladene Datei ist beschädigt oder verändert.", "Versuche es noch einmal. Passiert es wieder, installiere das Programm nicht.")

    def _unpack_binary(self, plan: dict, run: Run, code: Path, file: Path, arch: str) -> None:
        try:
            if tarfile.is_tarfile(file):
                with tarfile.open(file) as archive:
                    archive.extractall(code, filter="data")
                file.unlink()
            elif zipfile.is_zipfile(file):
                with zipfile.ZipFile(file) as archive:
                    archive.extractall(code)
                file.unlink()
        except (tarfile.TarError, zipfile.BadZipFile, EOFError):
            raise UserError("Das Archiv ist beschädigt.", "Versuche es noch einmal.") from None
        programs = [(analyze.elf_arch(p), p) for p in code.rglob("*") if p.is_file() and not p.is_symlink() and not re.search(r"\.so(\.|$)", p.name)]
        fitting = [p for a, p in programs if a == arch]
        if not fitting:
            other = next((a for a, _ in programs if a), "")
            raise UserError("In dem Paket ist kein Programm für dein Tablet." + (f" Es ist für {other} gebaut." if other else ""), "Dieses Programm läuft hier leider nicht.")
        best = min(fitting, key=lambda p: (p.name.lower() != plan["repo"].lower(), plan["repo"].lower() not in p.name.lower(), len(p.name), -p.stat().st_size))
        best.chmod(best.stat().st_mode | 0o755)
        plan["binary"] = best.relative_to(code).as_posix()
        # Server bringen Ordner mit Vorlagen oder Webseiten mit und erwarten, daneben gestartet zu werden.
        docs = r"(?i)(doc|docs|man|man1|complet\w*|autocomplete|licen[cs]es?|share|contrib|examples?)"
        plan["beside"] = any(p.is_dir() and not re.fullmatch(docs, p.name) for p in best.parent.iterdir()) and best.parent.name != "bin"
        self.runner.write(run, f"\r\nProgramm gefunden: {plan['binary']}\r\n".encode())

    def _walk(self, code: Path):
        for folder, dirs, names in os.walk(code):
            dirs[:] = [d for d in dirs if d not in CACHE_DIRS and not d.endswith(".egg-info")]
            for name in names:
                path = Path(folder, name)
                if not path.is_symlink() and path.is_file() and not name.endswith(".pyc"):
                    yield path

    def _manifest(self, plan: dict) -> None:
        """Merkt sich, was zum Programm gehört. Alles andere hat später der Nutzer erzeugt."""
        folder = self._host(plan["id"], plan["version"])
        code = folder / "code"
        files = {p.relative_to(code).as_posix(): p.stat().st_mtime_ns for p in self._walk(code)}
        (folder / "dateien.json").write_text(json.dumps(files), "utf-8")

    def _finish(self, plan: dict, plan_id: str, run: Run) -> None:
        ok = run.extra["ok"] and not run.stopping
        if not ok and not run.stopping:
            self._advise(run, fixable=False)
        for start in plan["starts"]:
            if start["cwd"] == "auto":
                start["cwd"] = "code" if plan.get("beside") else "results"
        with self.lock:
            self.plans.pop(plan_id, None)
            old = None
            if ok:
                try:
                    old = self.get(plan["id"])
                except UserError:
                    pass
                chosen = plan["starts"][plan["start"]]
                program = {
                    "id": plan["id"], "name": plan["name"], "owner": plan["owner"], "repo": plan["repo"], "branch": plan["branch"], "commit": plan["commit"], "tag": plan["install"].get("tag", ""),
                    "source": plan["source"], "about": plan["about"], "kind": plan["kind"], "gui": plan["gui"], "version": plan["version"], "binary": plan.get("binary", ""), "installed": time.time(),
                    "starts": plan["starts"], "argv": chosen["argv"], "cwd": chosen["cwd"], "fields": chosen["fields"], "custom": False, "values": {}, "extra": "",
                    "tools": plan.get("tools_used", []), "path": plan.get("path", ""), "added": plan.get("added", []),
                    "apt_package": plan["install"].get("package", "") if plan["kind"] == "apt" and not plan.get("apt_before") else "",
                    "debian": bool(plan.get("debian")), "apt_extra": plan.get("apt_new", []),
                }
                if old:
                    program["apt_package"] = old.get("apt_package", "") or program["apt_package"] if old["kind"] != "apt" else old.get("apt_package", "")
                    program.update(values=old["values"], extra=old["extra"], installed=old["installed"], updated=time.time())
                    if old["custom"] or old["argv"] == chosen["argv"] and not chosen["fields"]:
                        program.update(argv=old["argv"], cwd=old["cwd"], fields=old["fields"], custom=old["custom"], gui=old["gui"])
                    program["apt_extra"] = sorted({*old.get("apt_extra", []), *program["apt_extra"]})
                    if old["kind"] != "apt" and self._host(old["id"], old["version"], "code").is_dir():
                        program["previous"] = {k: v for k, v in old.items() if k != "previous"}
                    if old.get("gui_set"):
                        program.update(gui=old["gui"], gui_set=True)
                    self._carry_over(old, plan)
                self._save(program)
                run.extra["installed"] = plan["id"]
        if not ok:
            self._remove_dir(plan["id"], plan["version"])
        elif old:
            # Die vorige Version bleibt für „Zurück zur vorigen Version“, die davor geht.
            for left in (old.get("previous"), None if program.get("previous") else old):
                if left:
                    self._remove_dir(plan["id"], left["version"])
        if not ok:
            try:
                self._host(plan["id"]).rmdir()
            except OSError:
                pass

    # --- Eigene Dateien im Programmordner ------------------------------------------------------------------

    def own_files(self, program: dict, since: dict | None = None) -> list[Path]:
        folder = self._host(program["id"], program["version"])
        try:
            known = since if since is not None else json.loads((folder / "dateien.json").read_text("utf-8"))
        except (OSError, ValueError):
            return []
        code = folder / "code"
        return [p for p in self._walk(code) if known.get(p.relative_to(code).as_posix()) != p.stat().st_mtime_ns]

    def _carry_over(self, old: dict, plan: dict) -> None:
        """Einstellungen und Daten, die das Programm in seinen Ordner geschrieben hat, in die neue Version übernehmen."""
        source, target = self._host(old["id"], old["version"], "code"), self._host(plan["id"], plan["version"], "code")
        for file in self.own_files(old):
            new = target / file.relative_to(source)
            if new.exists() or target.resolve() not in new.parent.resolve(strict=False).parents and new.parent != target:
                continue
            new.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, new)  # kopieren, damit die alte Version vollständig bleibt

    def go_back(self, pid: object) -> dict:
        """Wechselt zur vorigen Version. Die jetzige bleibt liegen, ein zweiter Wechsel führt wieder zu ihr."""
        with self.lock:
            now = self.get(pid)
            old = now.get("previous")
            if self.runner.active(now["id"]):
                raise UserError(f"„{now['name']}“ läuft gerade.", "Stoppe das Programm zuerst.", 409, "running")
            if not old or not self._host(now["id"], old["version"], "code").is_dir():
                raise UserError("Es gibt keine vorige Version mehr.", "Sie wurde schon gelöscht.", 409, "no_previous")
            self._carry_over(now, old)  # nur Dateien, die es dort noch nicht gibt
            return self._save({**old, "name": now["name"], "values": now["values"], "extra": now["extra"], "previous": {k: v for k, v in now.items() if k != "previous"}})

    def drop_previous(self, pid: object) -> None:
        with self.lock:
            program = self.get(pid)
            old = program.pop("previous", None)
            if not old:
                return
            self._save(program)
        self._remove_dir(program["id"], old["version"])
        self._trim_tools()

    def save_files(self, program: dict, files: list[Path]) -> tuple[str, int]:
        """Kopiert Dateien aus dem Programmordner nach „Ergebnisse“."""
        code = self._host(program["id"], program["version"], "code")
        files = [f for f in files if f.is_file() and not f.is_symlink() and code in f.parents]
        if not files:
            raise UserError("Es gibt keine neuen Dateien.")
        size = sum(f.stat().st_size for f in files)
        if size > MAX_SAVE:
            raise UserError("Die Dateien sind zusammen größer als 2 GB.", "Lass das Programm besser direkt in „Ergebnisse“ speichern.")
        self.store.need_space(size)
        parent = self.store.root / "Ergebnisse"
        parent.mkdir(exist_ok=True)
        target = self.store.free_path(parent, safe_name(program["name"]))
        for file in files:
            new = target.joinpath(*(safe_name(p) for p in file.relative_to(code).parts))
            new.parent.mkdir(parents=True, exist_ok=True)
            self.store.copy_file(file, self.store.free_path(new.parent, new.name), lambda n: None)
        return self.store.virtual(target), len(files)

    # --- Anpassen -------------------------------------------------------------------------------------------------

    def update_settings(self, pid: object, changes: dict) -> dict:
        with self.lock:
            program = self.get(pid)
            if "name" in changes:
                program["name"] = clean_name(changes["name"])[:60]
            if "gui" in changes:
                if bool(program["gui"]) != (changes["gui"] is True):
                    program["gui_set"] = True  # Entscheidung des Nutzers, gilt auch nach Updates
                program["gui"] = (program["gui"] or "eigenes Fenster") if changes["gui"] is True else ""
            if changes.get("cwd") in ("code", "results"):
                program["cwd"] = changes["cwd"]
            if type(changes.get("start")) is int and 0 <= changes["start"] < len(program["starts"]):
                chosen = program["starts"][changes["start"]]
                if program["argv"] != chosen["argv"]:
                    program.update(argv=chosen["argv"], cwd=chosen["cwd"], fields=chosen["fields"], custom=False, values={})
            elif isinstance(changes.get("command"), str):
                program.update(argv=self._parse_command(changes["command"]), custom=True)
            if "fields" in changes:
                program.update(fields=self._clean_fields(changes["fields"]), custom=True)
            return self._save(program)

    @staticmethod
    def _parse_command(text: str) -> list[str]:
        try:
            argv = shlex.split(text)
        except ValueError:
            raise UserError("In dem Befehl fehlt ein Anführungszeichen.", "Prüfe den Startbefehl.") from None
        if not argv or argv[0].startswith("-") or "\0" in text:
            raise UserError("Der Startbefehl ist leer oder ungültig.", "Beispiel: python main.py")
        if argv[0] in ("python", "python3", "pip"):
            argv[0] = "{venv}/bin/" + argv[0]
        return argv

    @staticmethod
    def _clean_fields(fields: object) -> list[dict]:
        if not isinstance(fields, list) or len(fields) > forms.MAX_FIELDS or not all(isinstance(f, dict) for f in fields):
            raise UserError("Das Formular ist ungültig.")
        result, ids = [], set()
        for field in fields:
            label, flag = str(field.get("label") or "").strip()[:80], field.get("flag")
            flag = flag.strip() if isinstance(flag, str) and flag.strip() else None
            if not label:
                raise UserError("Ein Feld hat keinen Namen.", "Gib jedem Feld einen Namen.")
            if flag and not re.fullmatch(r"-{1,2}[\w][\w.-]*", flag) and (not forms.ENV_NAME.fullmatch(flag) or forms.ENV_TABOO.fullmatch(flag)):
                raise UserError(f"„{flag}“ ist keine gültige Option.", "Optionen sehen so aus: --name oder -n. Umgebungsvariablen schreibst du groß: API_KEY")
            if field.get("type") not in FIELD_TYPES or (field["type"] == "switch" and not flag):
                raise UserError(f"Das Feld „{label}“ ist unvollständig.", "Ein Schalter braucht eine Option wie --schnell.")
            choices = [str(c)[:200] for c in field.get("choices") or []][:200] if isinstance(field.get("choices"), list) else []
            if field["type"] == "choice" and not choices:
                raise UserError(f"Der Auswahlliste „{label}“ fehlen die Einträge.", "Trage die Möglichkeiten mit Komma getrennt ein.")
            fid, n = str(field.get("id") or flag or label)[:100], 2
            while fid in ids:
                fid, n = f"{fid}-{n}", n + 1
            ids.add(fid)
            multiple = field.get("multiple") if field.get("multiple") in ("once", "each") else None
            result.append({
                "id": fid, "label": label, "help": str(field.get("help") or "")[:300], "flag": flag, "type": field["type"], "choices": choices,
                "default": None if field.get("default") in (None, "") else str(field["default"])[:1000], "required": field.get("required") is True,
                "accept": [a.lower().lstrip(".") for a in field.get("accept") or [] if isinstance(a, str) and re.fullmatch(r"\.?\w{1,10}", a)][:30],
                "multiple": multiple or ("once" if field["type"] == "files" else None), "command": field["command"] if isinstance(field.get("command"), str) else None,
            })
        return result

    def detect_from_help(self, pid: object) -> dict:
        """Startet das Programm mit --help und liest daraus die Eingaben. Nur auf Wunsch des Nutzers."""
        program = self.get(pid)
        argv, cwd, env = self._command(program, ["--help"])
        try:
            result = subprocess.run(self._debian(argv, cwd, env), capture_output=True, timeout=60, stdin=subprocess.DEVNULL, env={**os.environ, "COLUMNS": "200"})
        except subprocess.TimeoutExpired:
            raise UserError("Das Programm hat nicht geantwortet.", "Es kennt wohl kein „--help“. Lege die Felder selbst an.") from None
        fields = forms.from_help(strip_ansi(result.stdout + b"\n" + result.stderr).decode("utf-8", "replace"))
        if not fields:
            raise UserError("Der Hilfetext nennt keine Eingaben.", "Lege die Felder selbst an.", code="no_fields")
        return {"fields": fields}

    # --- Starten --------------------------------------------------------------------------------------------------------

    def _command(self, program: dict, args: list[str]) -> tuple[list[str], str, dict[str, str]]:
        places = {"{venv}": self._guest(program["id"], program["version"], "venv"), "{code}": self._guest(program["id"], program["version"], "code")}
        places["{binary}"] = program["binary"] if program["binary"].startswith("/") else f"{places['{code}']}/{program['binary']}"
        argv = []
        for part in program["argv"]:
            for key, value in places.items():
                if part.startswith(key):
                    part = value + part[len(key):]
            argv.append(part)
        cwd = (os.path.dirname(places["{binary}"]) if program["kind"] == "binary" else places["{code}"]) if program["cwd"] == "code" else f"{self.platform.guest_files}/Ergebnisse"
        env = {}
        if program["kind"] == "python":
            env = {"VIRTUAL_ENV": places["{venv}"], "PATH": f"{places['{venv}']}/bin:{SYSTEM_PATH}"}
        elif program["kind"] == "node" and program.get("path"):
            tools = self._guest(TOOLS, program["path"])
            env = {"PATH": f"{places['{venv}']}/bin:{tools}:{SYSTEM_PATH}"}
            if argv[0] in ("node", "npm", "npx"):
                argv[0] = f"{tools}/{argv[0]}"
        return [*argv, *args], cwd, env

    def _guest_file(self, vpath: object, folder: bool) -> str:
        path = self.store.resolve(vpath)
        if folder != path.is_dir():
            raise UserError(f"„{path.name}“ ist {'kein Ordner' if folder else 'ein Ordner'}.", "Wähle noch einmal aus.")
        return (self.platform.guest_files + self.store.virtual(path)).rstrip("/")

    def settings(self, program: dict, values: dict) -> dict[str, str]:
        """Felder, deren Option wie API_KEY heißt, werden Umgebungsvariablen."""
        result = {}
        for field in (f for f in program["fields"] if _is_env(f)):
            value = values.get(field["id"])
            if field["type"] == "switch":
                text = "1" if value is True else ""
            else:
                parts = self.arguments({**program, "fields": [{**field, "flag": None, "command": None, "multiple": None}]}, {field["id"]: value}, "")
                text = parts[-1] if parts else ""
            if text:
                result[field["flag"]] = text
        return result

    def arguments(self, program: dict, values: dict, extra: str) -> list[str]:
        """Macht aus dem ausgefüllten Formular eine Argumentliste. Nie ein Shell-Text."""
        program = {**program, "fields": [f for f in program["fields"] if not _is_env(f)]}

        def missing(field: dict) -> UserError:
            return UserError(f"„{field['label']}“ fehlt noch.", "Fülle das Feld aus und starte dann noch einmal.", 400, "missing", field=field["id"])

        def convert(field: dict, value: object) -> list[str]:
            kind = field["type"]
            if value in (None, "", [], {}):
                return []
            if kind in ("file", "files", "folder"):
                paths = value if isinstance(value, list) else [value]
                return [self._guest_file(p, kind == "folder") for p in (paths if kind == "files" or field["multiple"] else paths[:1])]
            if kind == "save":
                if not isinstance(value, dict) or not value.get("name"):
                    return []
                folder = self.store.folder(value.get("folder") or "/Ergebnisse")
                return [f"{self.platform.guest_files}{self.store.virtual(folder).rstrip('/')}/{clean_name(value['name'])}"]
            text = str(value)
            if "\0" in text or len(text) > 50_000:
                raise UserError(f"„{field['label']}“ ist ungültig.")
            if kind == "number" and not field["multiple"]:
                text = text.strip().replace(",", ".")
                if not re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", text):
                    raise UserError(f"„{field['label']}“ muss eine Zahl sein.", "Beispiel: 10 oder 0,5", 400, "missing", field=field["id"])
            if kind == "choice" and text not in field["choices"]:
                raise missing(field)
            return shlex.split(text) if field["multiple"] and kind != "choice" else [text]

        def build(fields: list[dict]) -> list[str]:
            options, plain = [], []
            for field in fields:
                value = values.get(field["id"])
                if field["type"] == "switch":
                    options += [field["flag"]] if value is True else []
                    continue
                try:
                    parts = convert(field, value)
                except ValueError:
                    raise UserError(f"In „{field['label']}“ fehlt ein Anführungszeichen.", "Setze Texte mit Leerzeichen in Anführungszeichen.") from None
                if not parts:
                    if field["required"]:
                        raise missing(field)
                elif not field["flag"]:
                    plain += parts
                elif field["multiple"] == "once" and len(parts) > 1:
                    options += [field["flag"], *parts]
                else:
                    for part in parts:
                        # „--name=-5“ statt „--name -5“, sonst hält das Programm den Wert für eine Option.
                        options += [f"{field['flag']}={part}"] if part.startswith("-") and field["flag"].startswith("--") else [field["flag"], part]
            if any(p.startswith("-") for p in plain):
                return [*options, "--", *plain]
            return [*plain, *options]  # Freie Angaben zuerst, sonst schluckt eine Liste davor sie mit.

        try:
            more = shlex.split(extra)
        except ValueError:
            raise UserError("In den zusätzlichen Angaben fehlt ein Anführungszeichen.", "Setze Texte mit Leerzeichen in Anführungszeichen.") from None
        commands = [c for c in dict.fromkeys(f["command"] for f in program["fields"]) if c]
        common = build([f for f in program["fields"] if not f["command"]])
        if not commands:
            return [*more, *common] if "--" in common else [*common, *more]
        command = values.get(":command")
        if command not in commands:
            command = commands[0]
        return [*common, command, *build([f for f in program["fields"] if f["command"] == command]), *more]

    def start(self, pid: object, values: object, extra: object) -> Run:
        program = self.get(pid)
        values = values if isinstance(values, dict) else {}
        extra = extra if isinstance(extra, str) else ""
        if program["gui"]:
            self.desktop.require()
        args, settings = self.arguments(program, values, extra), self.settings(program, values)
        with self.lock:
            program = self.get(pid)
            program.update(values=values, extra=extra, used=time.time())
            self._save(program)
        return self._launch(pid, args, settings)

    def _launch(self, pid: str, args: list[str], settings: dict[str, str]) -> Run:
        program = self.get(pid)
        if any(r.kind == "install" for r in self.runner.active(pid)):
            raise UserError(f"„{program['name']}“ wird gerade aktualisiert.", "Warte, bis das fertig ist.", 409, "running")
        if not self._host(pid, program["version"], "code").is_dir():
            raise UserError(f"Die Dateien von „{program['name']}“ fehlen.", "Deinstalliere das Programm und installiere es neu.", 409, "broken")
        (self.store.root / "Ergebnisse").mkdir(exist_ok=True)
        argv, cwd, env = self._command(program, args)
        env = {**settings, **env}
        gui = bool(program["gui"])
        if gui:
            env = {**self.desktop.program_env(), **env}
            argv = ["dbus-run-session", "--", *argv]
        before: dict = {}
        code = self._host(pid, program["version"], "code")

        def on_start(run: Run) -> None:
            before.update({p.relative_to(code).as_posix(): p.stat().st_mtime_ns for p in self._walk(code)})

        def on_end(run: Run) -> None:
            if gui:
                self.desktop.back(run)
            try:
                run.new_files = self.own_files(program, before)
            except OSError:
                run.new_files = []
            run.extra["files"] = len(run.new_files)
            if not run.extra["ok"] and not run.stopping:
                self._advise(run, python=program["kind"] == "python")

        steps = [Step("Start", self._debian(argv, cwd, env))]
        if gui:
            steps.insert(0, Step("Linux-Desktop öffnen", self._show_desktop))
        run = Run(program["name"], "program", steps, program=pid, again=lambda: self._launch(pid, args, settings), on_start=on_start, on_end=on_end)
        run.extra["gui"] = gui
        return self.runner.start(run)

    def _show_desktop(self, run: Run) -> None:
        self.desktop.ensure(run)
        if not self.desktop.show():
            self.runner.write(run, "Android hat Termux:X11 nicht nach vorne geholt. Öffne die App „Termux:X11“ bitte selbst.\r\n".encode())

    def _advise(self, run: Run, fixable: bool = True, python: bool = False) -> None:
        advice = diagnose.explain(bytes(run.data), run.code)
        if advice:
            fix = advice.get("fix")
            if fix and (not fixable or (fix["kind"] == "pip" and not python)):
                advice.pop("fix")
            run.extra["advice"] = advice

    def fix(self, run_id: str) -> Run:
        """Installiert, was in der Fehlermeldung gefehlt hat. Was das ist, legt nur TabDesk fest."""
        run = self.runner.get(run_id)
        fix = run.extra.get("advice", {}).get("fix")
        if not fix or not run.program:
            raise UserError("Hier gibt es nichts nachzuinstallieren.")
        program = self.get(run.program)
        if self.runner.active(program["id"]):
            raise UserError(f"„{program['name']}“ läuft gerade.", "Stoppe das Programm zuerst.", 409, "running")
        if fix["kind"] == "gui":
            self.desktop.require()
            with self.lock:
                program = self.get(program["id"])
                program.update(gui=program["gui"] or "eigenes Fenster", gui_set=True)
                self._save(program)
            return run.again()
        if fix["kind"] == "pip":
            steps = [Step(f"{fix['name']} installieren", self._debian([*self._pip(self._guest(program["id"], program["version"], "venv")), "--", fix["name"]], "/"))]
        else:
            steps = [Step("Debian-Paketliste laden", self._debian(["apt-get", "update"], "/", APT_ENV)),
                     Step(f"{fix['name']} installieren", self._debian(["apt-get", "install", "-y", "--no-install-recommends", fix["name"]], "/", APT_ENV))]

        def on_end(done: Run) -> None:
            if done.extra["ok"]:
                with self.lock:
                    current = self.get(program["id"])
                    current["added"] = [*[a for a in current.get("added", []) if a != fix], fix]
                    self._save(current)
                done.extra["installed"] = program["id"]

        return self.runner.start(Run(f"{program['name']} ergänzen", "install", steps, program=program["id"], on_end=on_end))

    def terminal(self) -> Run:
        self._host()
        shell = self._debian(["bash", "-l"], self.platform.guest_files)
        return self.runner.start(Run("Terminal", "terminal", [Step("Terminal", shell)], again=self.terminal))

    # --- Entfernen ----------------------------------------------------------------------------------------------------------

    def uninstall(self, pid: object, keep: bool) -> dict:
        program = self.get(pid)
        if self.runner.active(program["id"]):
            raise UserError(f"„{program['name']}“ läuft gerade.", "Stoppe das Programm zuerst.", 409, "running")
        saved = None
        if keep:
            own = self.own_files(program)
            if own:
                saved = self.save_files(program, own)[0]
        with self.lock:
            (self.dir / f"{program['id']}.json").unlink(missing_ok=True)
        self._remove_dir(program["id"])
        package = program.get("apt_package")
        needed = {n for p in self.list() for n in (p.get("apt_package"), p["repo"] if p.get("debian") else None, *p.get("apt_extra", []), *(a["name"] for a in p.get("added", []) if a["kind"] == "apt"))}
        packages = [n for n in (package, *program.get("apt_extra", [])) if n and n not in needed]
        if packages:
            # Mit den Paketen geht auch, was nur für sie mitinstalliert wurde.
            with self.runner.apt:
                try:
                    done = self.platform.run_debian(["apt-get", "remove", "-y", *(["--autoremove"] if program.get("debian") else []), *packages], timeout=600, cwd="/", env=APT_ENV)
                    if done.returncode:
                        log.error("apt-get remove: %s", done.stderr[-1000:])
                except (OSError, subprocess.TimeoutExpired):
                    log.error("Debian-Pakete %s ließen sich nicht entfernen", packages)
        self._trim_tools()
        return {"saved": saved}

    def suitable(self, name: str) -> list[dict]:
        """Programme für „Öffnen mit“: alle, die eine Datei dieser Art annehmen."""
        ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        result = []
        for program in self.list():
            fields = [f for f in program["fields"] if f["type"] in ("file", "files") and (not f["accept"] or ext in f["accept"])]
            if fields:
                best = max(fields, key=lambda f: (ext in f["accept"], f["required"], not f["flag"]))
                result.append({"id": program["id"], "name": program["name"], "field": best["id"], "command": best["command"], "many": best["type"] == "files", "exact": ext in best["accept"]})
        return sorted(result, key=lambda p: not p["exact"])


def _menu_programs(entries: str) -> list[str]:
    """Programme aus Menüeinträgen (.desktop), die ein eigenes Fenster haben."""
    found = []
    for entry in re.split(r"(?m)^\[Desktop Entry\]\s*$", entries)[1:]:
        entry = re.split(r"(?m)^\[", entry)[0]
        command = re.search(r"^Exec=(.+)$", entry, re.M)
        if command and not re.search(r"^Terminal=true", entry, re.M | re.I):
            try:
                found += shlex.split(command[1])[:1]
            except ValueError:
                continue
    return found


def _menu_fields(entries: str, program: str) -> list[dict]:
    """Ein Feld „Datei öffnen“, wenn der Menüeintrag des Programms Dateien annimmt."""
    for entry in re.split(r"(?m)^\[Desktop Entry\]\s*$", entries)[1:]:
        entry = re.split(r"(?m)^\[", entry)[0]
        command = re.search(r"^Exec=\"?(\S+?)\"?(?:\s.*)?\s(%[fFuU])\s*$", entry, re.M)
        if command and Path(command[1]).name == program:
            mimes = re.search(r"^MimeType=(.+)$", entry, re.M)
            accept = {e.lstrip(".") for m in (mimes[1].split(";") if mimes else []) if "/" in m for e in mimetypes.guess_all_extensions(m.strip())}
            many = command[2] in ("%F", "%U")
            return [{"label": "Dateien öffnen" if many else "Datei öffnen", "type": "files" if many else "file", "accept": sorted(accept), "help": "Freiwillig. Du kannst auch im Programm eine Datei öffnen."}]
    return []


def _is_env(field: dict) -> bool:
    return bool(field["flag"] and forms.ENV_NAME.fullmatch(field["flag"]))


def describe(program: dict) -> str:
    """Startbefehl, wie er dem Nutzer gezeigt wird."""
    return shlex.join(re.sub(r"^\{(venv\}/bin|code)[}/]*/?", "", a) if a.startswith(("{venv}/bin", "{code}")) else program.get("binary") or a if a == "{binary}" else a for a in program["argv"])


__all__ = ["Programs", "describe", "parse_repo"]
