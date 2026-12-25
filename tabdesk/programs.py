"""Installierte Programme: prüfen, einrichten, starten, aktualisieren, entfernen.

Jede Installation liegt in einem eigenen Ordner <Programm>/v-<Zufall>/ mit code/ und venv/.
Eine Aktualisierung entsteht daneben und ersetzt die alte erst, wenn alles geklappt hat.
"""

from __future__ import annotations

import hashlib
import json
import logging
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

from . import analyze, forms, procs, web
from .config import write_private
from .errors import UserError
from .files import FileStore, clean_name, safe_name
from .platforms import Platform
from .runner import Run, Runner, Step, Stopped, strip_ansi

log = logging.getLogger("tabdesk")

FIELD_TYPES = ("file", "files", "folder", "save", "text", "number", "choice", "switch")
CACHE_DIRS = {".git", "node_modules", "__pycache__", "build", "dist", ".cache", ".pytest_cache", ".mypy_cache"}
APT_ENV = {"DEBIAN_FRONTEND": "noninteractive", "LC_ALL": "C.UTF-8"}
MAX_SAVE = 2 * 1024**3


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
    def __init__(self, platform: Platform, state: Path, store: FileStore, runner: Runner,
                 github: str = "https://github.com", fetch: analyze.Fetch = web.fetch_json, peek=web.peek_archive):
        self.platform, self.store, self.runner = platform, store, runner
        self.dir = state / "programs"
        self.github, self.fetch, self.peek = github, fetch, peek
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
            used = {(p["id"], p["version"]) for p in [*self.list(), *self.plans.values()]}
        for folder, versions in found:
            for version in versions:
                if (folder.name, version) not in used:
                    self._remove_dir(folder.name, version)
            try:
                folder.rmdir()  # klappt nur, wenn er leer ist
            except OSError:
                pass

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

    def inspect(self, url: object, job, update: dict | None = None) -> dict:
        owner, name, branch = (update["owner"], update["repo"], update["branch"]) if update else parse_repo(url)
        pid = update["id"] if update else self._slug(owner, name)
        if not update and (self.dir / f"{pid}.json").exists():
            raise UserError(f"„{self.get(pid)['name']}“ ist schon installiert.", "Öffne das Programm und tippe dort auf „Aktualisieren“.", 409, "installed", program=pid)
        self.store.need_space(500 * 1024 * 1024)
        remote = f"{self.github}/{owner}/{name}"
        if update:
            head = self._git("ls-remote", "--", remote, f"refs/heads/{branch}" if branch else "HEAD", job=job).split()
            if head and head[0] == update["commit"] and update["kind"] != "binary":
                return {"current": True}
        version = f"v-{secrets.token_hex(4)}"
        folder = self._host(pid, version)
        # Vorläufig eintragen, damit das Aufräumen diesen Ordner nicht anfasst.
        plan_id = secrets.token_hex(8)
        with self.lock:
            self.plans[plan_id] = {"id": pid, "version": version}
        folder.mkdir(parents=True)
        try:
            self._git("clone", "--quiet", "--depth", "1", "--no-tags", "--single-branch", *([f"--branch={branch}"] if branch else []), "--", remote, str(folder / "code"), job=job)
            commit = self._git("-C", str(folder / "code"), "rev-parse", "HEAD").strip()
            self._tag_version(remote, folder / "code", job)
            about = self.fetch(f"https://api.github.com/repos/{owner}/{name}")
            about = about if isinstance(about, dict) else {}
            release = self.fetch(f"https://api.github.com/repos/{owner}/{name}/releases/latest")
            job.advance(0)
            plan = analyze.analyze(folder / "code", name, fetch=self.fetch, python=self.platform.guest_python(), arch=self.platform.arch(), release=release,
                                   peek=self.peek, apt_names=self._apt_names())
            if update and plan["kind"] == "binary" and plan["install"].get("tag") == update.get("tag"):
                self.discard(plan_id)
                return {"current": True}
            job.advance(0)
        except BaseException:
            self.discard(plan_id)
            raise
        plan.update(id=pid, version=version, owner=owner, repo=name, branch=branch, commit=commit, name=update["name"] if update else name, plan=plan_id,
                    source=f"https://github.com/{owner}/{name}", about=str(about.get("description") or "")[:300], stars=about.get("stargazers_count"),
                    archived=bool(about.get("archived")), update=bool(update), size=self.store.size_of(folder / "code"))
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
        how = plan["install"]
        steps = []
        apt = [a for a in plan["apt_chosen"] if not self._apt_installed(a)]
        if apt:
            steps += [Step("Debian-Paketliste laden", self._debian(["apt-get", "update"], "/", APT_ENV)),
                      Step("Debian-Pakete installieren", self._debian(["apt-get", "install", "-y", "--no-install-recommends", *apt], "/", APT_ENV))]
        if plan["kind"] == "python":
            pip = [f"{venv}/bin/python", "-m", "pip", "install", "--no-cache-dir", "--disable-pip-version-check", "--progress-bar", "off"]
            site = ["--system-site-packages"] if "python3-tk" in plan["apt_chosen"] else []
            steps.append(Step("Python-Umgebung anlegen", self._debian(["python3", "-m", "venv", *site, venv], code)))
            if how["requirements"]:
                steps.append(Step("Python-Pakete installieren", self._debian([*pip, "-r", how["requirements"]], code)))
            if how["names"]:
                steps.append(Step("Python-Pakete installieren", self._debian([*pip, "--", *how["names"]], code)))
            if how["package"]:
                steps.append(Step("Programm einrichten", self._debian([*pip, "--", f".[{','.join(how['extras'])}]" if how.get("extras") else "."], code)))
        elif plan["kind"] == "node":
            env = {"npm_config_update_notifier": "false", "npm_config_fund": "false"}
            omit = [] if how["build"] else ["--omit=dev"]
            steps.append(Step("Zusatzpakete installieren", self._debian(["npm", "ci" if how["lock"] else "install", "--no-audit", *omit], code, env)))
            if how["build"]:
                steps.append(Step("Programm bauen", self._debian(["npm", "run", "build"], code, env)))
        elif plan["kind"] == "binary":
            steps.append(Step("Fertiges Programm laden", lambda run: self._load_binary(plan, run)))
        steps.append(Step("Abschließen", lambda run: self._manifest(plan)))
        return steps

    def _apt_names(self) -> set[str] | None:
        """Alle Pakete, die Debian kennt. None, wenn die Liste fehlt."""
        try:
            return set(self.platform.run_debian(["apt-cache", "pkgnames"], timeout=60, cwd="/").stdout.split()) or None
        except (OSError, subprocess.TimeoutExpired):
            return None

    def _apt_installed(self, name: str) -> bool:
        rootfs = self.platform.container_rootfs()
        info = rootfs / "var/lib/dpkg/info" if rootfs else None
        return bool(info and info.is_dir() and ((info / f"{name}.list").exists() or any(info.glob(f"{name}:*.list"))))

    def _load_binary(self, plan: dict, run: Run) -> None:
        how, arch = plan["install"], self.platform.arch()
        code = self._host(plan["id"], plan["version"]) / "code"
        shutil.rmtree(code)
        code.mkdir()
        file = code / safe_name(how["name"])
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

        with web.open_url(how["url"]) as response, open(file, "xb") as writer:
            web.copy(response, writer, progress, self.store.need_space)
        with open(file, "rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        if how["digest"].startswith("sha256:") and how["digest"][7:] != digest.hexdigest():
            raise UserError("Die geladene Datei ist beschädigt oder verändert.", "Versuche es noch einmal. Passiert es wieder, installiere das Programm nicht.")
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
                }
                if old:
                    program.update(values=old["values"], extra=old["extra"], installed=old["installed"], updated=time.time())
                    if old["custom"] or old["argv"] == chosen["argv"] and not chosen["fields"]:
                        program.update(argv=old["argv"], cwd=old["cwd"], fields=old["fields"], custom=old["custom"], gui=old["gui"])
                    self._carry_over(old, plan)
                self._save(program)
                run.extra["installed"] = plan["id"]
        self._remove_dir(plan["id"], old["version"] if ok and old else plan["version"]) if (old or not ok) else None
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
            shutil.move(file, new)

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
            if flag and not re.fullmatch(r"-{1,2}[\w][\w.-]*", flag):
                raise UserError(f"„{flag}“ ist keine gültige Option.", "Optionen sehen so aus: --name oder -n")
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
        places["{binary}"] = f"{places['{code}']}/{program['binary']}"
        argv = []
        for part in program["argv"]:
            for key, value in places.items():
                if part.startswith(key):
                    part = value + part[len(key):]
            argv.append(part)
        cwd = places["{code}"] if program["cwd"] == "code" else f"{self.platform.guest_files}/Ergebnisse"
        env = {}
        if program["kind"] == "python":
            env = {"VIRTUAL_ENV": places["{venv}"], "PATH": f"{places['{venv}']}/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"}
        return [*argv, *args], cwd, env

    def _guest_file(self, vpath: object, folder: bool) -> str:
        path = self.store.resolve(vpath)
        if folder != path.is_dir():
            raise UserError(f"„{path.name}“ ist {'kein Ordner' if folder else 'ein Ordner'}.", "Wähle noch einmal aus.")
        return (self.platform.guest_files + self.store.virtual(path)).rstrip("/")

    def arguments(self, program: dict, values: dict, extra: str) -> list[str]:
        """Macht aus dem ausgefüllten Formular eine Argumentliste. Nie ein Shell-Text."""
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
            raise UserError(f"„{program['name']}“ hat ein eigenes Fenster.", "Solche Programme startet TabDesk ab Phase 3. Stimmt das nicht, schalte unter „Anpassen“ den Punkt „Eigenes Fenster“ aus.", 409, "gui")
        args = self.arguments(program, values, extra)
        with self.lock:
            program = self.get(pid)
            program.update(values=values, extra=extra, used=time.time())
            self._save(program)
        return self._launch(pid, args)

    def _launch(self, pid: str, args: list[str]) -> Run:
        program = self.get(pid)
        if any(r.kind == "install" for r in self.runner.active(pid)):
            raise UserError(f"„{program['name']}“ wird gerade aktualisiert.", "Warte, bis das fertig ist.", 409, "running")
        if not self._host(pid, program["version"], "code").is_dir():
            raise UserError(f"Die Dateien von „{program['name']}“ fehlen.", "Deinstalliere das Programm und installiere es neu.", 409, "broken")
        (self.store.root / "Ergebnisse").mkdir(exist_ok=True)
        argv, cwd, env = self._command(program, args)
        before: dict = {}
        code = self._host(pid, program["version"], "code")

        def on_start(run: Run) -> None:
            before.update({p.relative_to(code).as_posix(): p.stat().st_mtime_ns for p in self._walk(code)})

        def on_end(run: Run) -> None:
            try:
                run.new_files = self.own_files(program, before)
            except OSError:
                run.new_files = []
            run.extra["files"] = len(run.new_files)

        return self.runner.start(Run(program["name"], "program", [Step("Start", self._debian(argv, cwd, env))], program=pid,
                                     again=lambda: self._launch(pid, args), on_start=on_start, on_end=on_end))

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


def describe(program: dict) -> str:
    """Startbefehl, wie er dem Nutzer gezeigt wird."""
    return shlex.join(re.sub(r"^\{(venv\}/bin|code)[}/]*/?", "", a) if a.startswith(("{venv}/bin", "{code}")) else program.get("binary") or a if a == "{binary}" else a for a in program["argv"])


__all__ = ["Programs", "describe", "parse_repo"]
