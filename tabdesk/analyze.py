"""Untersucht ein heruntergeladenes Projekt, ohne etwas davon auszuführen.

Ergebnis ist ein Plan: Art, mögliche Startbefehle, was installiert würde und
was dagegen spricht. Erst nach dem OK des Nutzers wird daraus eine Installation.
"""

from __future__ import annotations

import ast
import functools
import json
import os
import re
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from packaging.markers import InvalidMarker
from packaging.requirements import InvalidRequirement, Requirement
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import InvalidWheelFilename, canonicalize_name, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from . import forms

Fetch = Callable[[str], object]  # Adresse → JSON oder None

SKIP_DIRS = {".git", "venv", ".venv", "env", "node_modules", "__pycache__", "build", "dist", "site-packages", ".github", ".tox"}
SIDE_DIRS = {"tests", "test", "docs", "doc", "examples", "example", "scripts", "tools", "benchmarks"}

WINDOWS_ONLY = {"pywin32", "pypiwin32", "pywinauto", "wmi", "win10toast", "winshell", "comtypes", "windows-curses", "pywinpty", "winsdk", "pycaw"}
MAC_ONLY = {"rumps", "appscript", "py2app", "pyobjc"}
GUI = {"pyqt5": "PyQt", "pyqt6": "PyQt", "pyside2": "PySide", "pyside6": "PySide", "wxpython": "wxPython", "kivy": "Kivy", "pygame": "Pygame", "pygame-ce": "Pygame",
       "customtkinter": "Tkinter", "ttkbootstrap": "Tkinter", "pysimplegui": "Tkinter", "freesimplegui": "Tkinter", "dearpygui": "DearPyGui", "pyglet": "Pyglet", "arcade": "Arcade", "pygobject": "GTK", "pywebview": "WebView", "flet": "Flet"}
GUI_IMPORTS = {"tkinter": "Tkinter", "PyQt5": "PyQt", "PyQt6": "PyQt", "PySide2": "PySide", "PySide6": "PySide", "wx": "wxPython", "kivy": "Kivy", "pygame": "Pygame", "customtkinter": "Tkinter", "gi": "GTK", "turtle": "Tkinter"}
# Import-Name → Paketname, nur bekannte Fälle. Raten wäre gefährlich (gefälschte Pakete).
IMPORTS = {"PIL": "pillow", "cv2": "opencv-python-headless", "bs4": "beautifulsoup4", "yaml": "PyYAML", "sklearn": "scikit-learn", "dotenv": "python-dotenv", "dateutil": "python-dateutil", "docx": "python-docx", "fitz": "PyMuPDF",
           "Crypto": "pycryptodome", "serial": "pyserial", "pptx": "python-pptx", "magic": "python-magic", **{n: n for n in (
               "requests", "numpy", "pandas", "matplotlib", "click", "typer", "rich", "tqdm", "flask", "fastapi", "uvicorn", "django", "jinja2", "lxml", "openpyxl", "scipy", "seaborn", "httpx", "aiohttp", "selenium",
               "pypdf", "PyPDF2", "reportlab", "qrcode", "colorama", "termcolor", "tabulate", "psutil", "pydub", "mutagen", "feedparser", "markdown", "pygments", "streamlit", "gradio", "pytesseract", "pdfplumber", "xmltodict",
               "chardet", "regex", "sqlalchemy", "pydantic", "plotly", "networkx", "sympy", "imageio", "pygame", "customtkinter", "textual", "prompt_toolkit", "questionary", "pyfiglet", "folium", "emoji", "gtts", "yt_dlp", "openai", "anthropic")}}
IMPORTS["prompt_toolkit"], IMPORTS["yt_dlp"], IMPORTS["gtts"] = "prompt-toolkit", "yt-dlp", "gTTS"
# Python-Paket → Debian-Pakete, die es zusätzlich braucht
APT = {"pytesseract": ["tesseract-ocr", "tesseract-ocr-deu"], "opencv-python": ["libgl1", "libglib2.0-0t64"], "opencv-contrib-python": ["libgl1", "libglib2.0-0t64"], "pydub": ["ffmpeg"], "moviepy": ["ffmpeg"], "ffmpeg-python": ["ffmpeg"], "openai-whisper": ["ffmpeg"], "whisper": ["ffmpeg"],
       "yt-dlp": ["ffmpeg"], "soundfile": ["libsndfile1"], "librosa": ["libsndfile1", "ffmpeg"], "pdf2image": ["poppler-utils"], "python-magic": ["libmagic1t64"], "weasyprint": ["libpango-1.0-0", "libpangoft2-1.0-0"], "cairosvg": ["libcairo2"],
       "pyaudio": ["portaudio19-dev"], "sounddevice": ["libportaudio2"], "psycopg2": ["libpq-dev"], "mysqlclient": ["default-libmysqlclient-dev", "pkg-config"], "graphviz": ["graphviz"], "pyzbar": ["libzbar0t64"], "wand": ["libmagickwand-7.q16-10"], "ocrmypdf": ["tesseract-ocr", "tesseract-ocr-deu", "ghostscript"]}
AI = {"torch", "tensorflow", "onnxruntime", "transformers", "diffusers", "openai-whisper"}
BUILD_TOOLS = ["build-essential", "python3-dev"]
BASE_APT = {"python3", "python3-pip", "python3-venv", "python", "git", "sudo", "curl", "wget", "ca-certificates", "python-pip", "pip", "python3-dev", "python3-full"}
ENTRY_NAMES = ["__main__.py", "main.py", "app.py", "cli.py", "run.py", "start.py", "gui.py"]
OTHER_SYSTEMS = {".sln": "Windows", ".csproj": "Windows", ".vcxproj": "Windows", ".ps1": "Windows (PowerShell)", ".bat": "Windows", ".xcodeproj": "macOS oder iOS", ".ahk": "Windows (AutoHotkey)"}


class Project:
    """Liest Dateien des Projekts, folgt dabei nie Verknüpfungen nach draußen."""

    def __init__(self, root: Path, names: list[str] | None = None):
        """names: Inhaltsverzeichnis, wenn noch nicht alle Dateien geladen sind."""
        self.root = root
        self.files: list[str] = []
        if names is not None:
            kept = [n for n in names if not any(d in SKIP_DIRS or d.endswith(".egg-info") for d in n.split("/")[:-1])]
            self.files = sorted(kept, key=lambda f: (f.count("/"), f))[:20_000]
            self.top = {f for f in self.files if "/" not in f}
            return
        for folder, dirs, names in os.walk(root):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.endswith(".egg-info"))
            rel = os.path.relpath(folder, root)
            self.files += [n if rel == "." else f"{rel}/{n}" for n in sorted(names)]
            if len(self.files) > 20_000:
                break
        self.top = {f for f in self.files if "/" not in f}

    def read(self, name: str, limit: int = 1_000_000) -> str:
        path = self.root / name
        try:
            if path.is_symlink() or not path.is_file() or self.root.resolve() not in path.resolve().parents:
                return ""
            with open(path, "rb") as handle:
                return handle.read(limit).decode("utf-8", "replace")
        except OSError:
            return ""

    def readme(self) -> str:
        name = next((f for f in sorted(self.top) if f.lower().startswith("readme")), "")
        return self.read(name) if name else ""

    def python_files(self, side: bool = False) -> list[str]:
        return [f for f in self.files if f.endswith(".py") and (side or not SIDE_DIRS & set(f.lower().split("/")[:-1])) and not re.search(r"(^|/)(test_[^/]*|conftest|[^/]*_test)\.py$", f)][:400]


def wanted_files(names: list[str]) -> list[str]:
    """Die wenigen Dateien, die für die Prüfung nötig sind. Der Rest wird erst nach dem OK geladen."""
    project = Project(Path("."), names)
    top = r"(?i)(readme[^/]*|.*\.(toml|cfg|in|txt|mod|sum|go|py|sh|bash|gradle|kts)|cargo\.lock|package\.json|\.?env\.[^/]*|example\.env|sample\.env|(docker-)?compose[^/]*\.ya?ml|\.gitattributes|\.nvmrc|meson\.build|configure\.ac|[^/.]+)"
    found = [f for f in project.files if "/" not in f and re.fullmatch(top, f)]
    found += [f for f in project.files if "/" in f and (f.endswith(("/Cargo.toml", "/requirements.txt")) or f.startswith("requirements/") or re.fullmatch(r"(cmd/)?[^/]+/main\.go", f)
                                                       or (f.count("/") == 1 and (f.endswith((".sh", ".bash")) or "." not in f)))][:300]
    return found + [f for f in project.python_files() if "/" in f][:1200]


# --- Python ------------------------------------------------------------------------------------


def _toml(text: str) -> dict:
    try:
        return tomllib.loads(text)
    except (tomllib.TOMLDecodeError, ValueError):
        return {}


def _scripts(project: Project, data: dict) -> dict[str, str]:
    """Befehle, die das Projekt selbst anlegt: {"name": "paket.modul:funktion"}."""
    found = {**(data.get("project", {}).get("gui-scripts") or {}), **(data.get("project", {}).get("scripts") or {})}
    poetry = data.get("tool", {}).get("poetry", {}).get("scripts") or {}
    found.update({k: v for k, v in poetry.items() if isinstance(v, str)})
    for text in (project.read("setup.cfg"), project.read("setup.py")):
        match = re.search(r"(?:console|gui)_scripts[\"']?\s*[=:]\s*(\[.*?\]|(?:\n[ \t]+[^\n\[]+)+)", text, re.S)
        if match:
            found.update(re.findall(r"([\w.-]+)\s*=\s*([\w.]+:[\w.]+)", match[1]))
    return {k: v for k, v in found.items() if isinstance(v, str) and re.fullmatch(r"[\w.-]+", k) and not k.startswith("-")}


def _poetry_line(name: str, spec: object) -> str | None:
    """Poetry-Schreibweise („^1.2“) → übliche Schreibweise. None für freiwillige Pakete."""
    marker = ""
    if isinstance(spec, list):
        spec = spec[0] if spec else "*"
    if isinstance(spec, dict):
        marker = f" ; {spec['markers']}" if isinstance(spec.get("markers"), str) else ""
        if spec.get("git") or spec.get("url"):
            return f"{name} @ {spec.get('url') or 'git+' + str(spec['git'])}{marker}"
        spec = spec.get("version", "*")
    text = str(spec).strip()
    if match := re.fullmatch(r"([~^])\s*(\d[\w.]*)", text):
        parts = [int(p) if p.isdigit() else 0 for p in match[2].split(".")]
        at = next((i for i, p in enumerate(parts) if p), len(parts) - 1) if match[1] == "^" else min(1, len(parts) - 1)
        text = f">={match[2]},<{'.'.join(map(str, [*parts[:at], parts[at] + 1]))}"
    elif re.fullmatch(r"\d[\w.]*(\.\*)?", text):
        text = f"=={text}"
    return f"{name}{'' if text == '*' else text}{marker}"


def _toml_requires(data: dict) -> tuple[list[str], list[str]]:
    """Abhängigkeiten aus pyproject.toml und die Zusatzgruppen, die der Startbefehl meist braucht."""
    lines = [d for d in data.get("project", {}).get("dependencies") or [] if isinstance(d, str)]
    poetry = data.get("tool", {}).get("poetry", {})
    wanted = poetry.get("dependencies") or {}
    lines += [_poetry_line(n, s) for n, s in wanted.items() if n != "python" and not (isinstance(s, dict) and s.get("optional"))]
    groups = {**(poetry.get("extras") or {}), **(data.get("project", {}).get("optional-dependencies") or {})}
    extras = [g for g in groups if g.lower() in ("cli", "cpu") and isinstance(groups[g], list)]
    for group in extras:
        lines += [_poetry_line(d, wanted[d]) if d in wanted else d for d in groups[group] if isinstance(d, str)]
    return lines, extras


def _python_needs(project: Project, data: dict) -> str | None:
    needs = data.get("project", {}).get("requires-python") or data.get("tool", {}).get("poetry", {}).get("dependencies", {}).get("python")
    if not needs:
        found = re.search(r"python_requires\s*=\s*[\"']?([^\"'\n]+)", project.read("setup.py") + "\n" + project.read("setup.cfg"))
        needs = found[1].strip(" ,)") if found else None
    if isinstance(needs, str) and needs.startswith(("^", "~")) and "=" not in needs[:2]:
        needs = f">={needs[1:]}" + (",<4" if needs[0] == "^" else "")
    return needs if isinstance(needs, str) else None


def _setup_requires(project: Project) -> list[str]:
    try:
        module = forms._Module(ast.parse(project.read("setup.py")))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    found = next((module.value(k.value) for n in ast.walk(module.tree) if isinstance(n, ast.Call) for k in n.keywords if k.arg == "install_requires"), None)
    if isinstance(found, (list, tuple)):
        return [f for f in found if isinstance(f, str)]
    match = re.search(r"^install_requires\s*=((?:\n?[ \t]+[^\n]+)+)", project.read("setup.cfg"), re.M)
    return [line.strip() for line in match[1].splitlines() if line.strip()] if match else []


def _requirement_lines(project: Project, name: str, seen: set[str]) -> tuple[list[str], list[str]]:
    lines, options = [], []
    if name in seen:
        return lines, options
    seen.add(name)
    for raw in project.read(name).replace("\\\n", " ").splitlines():
        line = re.sub(r"(^|\s)#.*$", "", raw).strip()
        if not line:
            continue
        nested = re.match(r"(?:-r|--requirement)[ =]?(\S+)", line)
        if nested:
            sub = os.path.normpath(os.path.join(os.path.dirname(name), nested[1]))
            if not sub.startswith(("..", "/")):
                more, opts = _requirement_lines(project, sub, seen)
                lines += more
                options += opts
        elif line.startswith("-"):
            options.append(line)
        else:
            lines.append(re.split(r"\s--hash", line)[0].strip())
    return lines, options


def _environment(python: str, arch: str) -> dict[str, str]:
    return {"python_version": python, "python_full_version": f"{python}.0", "sys_platform": "linux", "platform_system": "Linux", "os_name": "posix",
            "platform_machine": arch, "platform_python_implementation": "CPython", "implementation_name": "cpython", "extra": ""}


def _wheel_fits(filename: str, python: str, arch: str) -> bool:
    try:
        tags = parse_wheel_filename(filename)[3]
    except (InvalidWheelFilename, InvalidVersion):
        return False
    minor = int(python.split(".")[1])
    for tag in tags:
        platform = tag.platform == "any" or (tag.platform.startswith(("manylinux", "linux")) and tag.platform.endswith(arch))
        digits = re.fullmatch(r"cp3(\d+)", tag.interpreter)
        stable = tag.abi == "abi3" and digits and int(digits[1]) <= minor
        plain = tag.abi == "none" and (tag.interpreter.startswith("py3") or tag.interpreter == f"cp3{minor}")
        if platform and (stable or plain or (tag.interpreter == f"cp3{minor}" and tag.abi == f"cp3{minor}")):
            return True
    return False


def _needs_compiler(names: list[str] | None) -> bool:
    """Reine Python-Pakete ohne fertige Datei brauchen keinen Compiler."""
    return names is None or any(re.search(r"\.(c|cc|cpp|cxx|pyx|rs|f|f90|S)$|(^|/)(Cargo\.toml|CMakeLists\.txt|meson\.build)$", n) for n in names)


def check_package(req: Requirement, fetch: Fetch, python: str, arch: str, peek: Callable[[str], list[str] | None] = lambda url: None) -> dict:
    """Sieht bei PyPI nach, ob es das Paket fertig für dieses Gerät gibt."""
    name = canonicalize_name(req.name)
    result = {"name": req.name, "spec": str(req.specifier), "version": "", "size": None, "state": "ok", "note": ""}
    if name in WINDOWS_ONLY:
        return {**result, "state": "blocked", "note": "gibt es nur für Windows"}
    if name in MAC_ONLY or name.startswith("pyobjc"):
        return {**result, "state": "blocked", "note": "gibt es nur für macOS"}
    if req.url:
        return {**result, "state": "build", "note": f"kommt nicht von PyPI, sondern von {req.url[:120]}"}
    data = fetch(f"https://pypi.org/pypi/{name}/json")
    if data == 404:
        return {**result, "state": "blocked", "note": "gibt es bei PyPI nicht"}
    if not isinstance(data, dict):
        return {**result, "state": "unknown", "note": "konnte nicht geprüft werden"}
    versions = []
    for text, files in (data.get("releases") or {}).items():
        try:
            version = Version(text)
        except InvalidVersion:
            continue
        files = [f for f in files if not f.get("yanked") and _python_ok(f.get("requires_python"), python)]
        if files and req.specifier.contains(version, prereleases=None):
            versions.append((not version.is_prerelease, version, files))
    if not versions:
        return {**result, "state": "blocked", "note": f"passt nicht zu Python {python}"}
    _, version, files = max(versions, key=lambda v: v[:2])
    result["version"] = str(version)
    wheels = [f for f in files if f["filename"].endswith(".whl")]
    fitting = [f for f in wheels if _wheel_fits(f["filename"], python, arch)]
    if fitting:
        return {**result, "size": min(f.get("size") or 0 for f in fitting)}
    source = [f for f in files if f["filename"].endswith((".tar.gz", ".zip"))]
    if source:
        result["size"] = source[0].get("size")
        if not _needs_compiler(peek(source[0].get("url", "")) if (result["size"] or 0) < 8_000_000 else None):
            return result
        return {**result, "state": "build", "note": "muss auf dem Tablet gebaut werden, das kann dauern"}
    return {**result, "state": "blocked", "note": f"gibt es nicht für ARM64-Linux mit Python {python}" if arch == "aarch64" else "gibt es nicht für dieses Gerät"}


def _python_ok(spec: object, python: str) -> bool:
    if not isinstance(spec, str) or not spec or not python:
        return True
    try:
        return SpecifierSet(spec).contains(f"{python}.5", prereleases=True)
    except InvalidSpecifier:
        return True


def _imports(project: Project, files: list[str]) -> set[str]:
    local = {f.split("/")[0].removesuffix(".py") for f in project.files if f.endswith(".py")} | {Path(f).stem for f in files}
    found = set()
    for file in files:
        try:
            tree = ast.parse(project.read(file))
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                found |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                found.add(node.module.split(".")[0])
    return found - local


def _module_file(project: Project, module: str) -> str:
    base = module.replace(".", "/")
    for prefix in ("", "src/", "lib/"):
        for name in (f"{prefix}{base}.py", f"{prefix}{base}/__main__.py", f"{prefix}{base}/__init__.py"):
            if name in project.files:
                return name
    return ""


def fields_for(project: Project, start: dict) -> list[dict]:
    """Formularfelder: zuerst aus der Startdatei, dann aus ihren Nachbarn, dann aus dem README."""
    main = start.get("file") or ""
    files = [main] if main else []
    folder = os.path.dirname(main)
    files += [f for f in project.python_files() if f != main and (os.path.dirname(f) == folder or folder and f.startswith(folder + "/"))] if main.endswith(".py") else []
    best: list[dict] = []
    for i, file in enumerate(files[:80]):
        found = forms.from_python(project.read(file))
        if i == 0 and found:
            return found
        if len(found) > len(best):
            best = found
    return best or forms.from_readme(project.readme(), start["label"].split()[-1])


PYTHONS = ["3.13", "3.12", "3.14", "3.11", "3.10"]


def _python_plan(project: Project, repo: str, fetch: Fetch, python: str, arch: str, plan: dict, peek) -> bool:
    data = _toml(project.read("pyproject.toml"))
    code = project.python_files()
    requirement_file = next((f for f in ("requirements.txt", "requirements/base.txt", "requirements/main.txt", "requirements.in", "src/requirements.txt") if f in project.files), "")
    is_package = bool(data.get("project") or data.get("tool", {}).get("poetry", {}).get("name") or "setup.py" in project.top or ("setup.cfg" in project.top and "[options" in project.read("setup.cfg")))
    if not code or not (is_package or requirement_file or any("/" not in f or f.count("/") == 1 for f in code)):
        return False

    scripts = _scripts(project, data) if is_package else {}
    readme = project.readme()
    texts = {f: project.read(f) for f in code}
    starts = []

    def add(label: str, argv: list[str], file: str, cwd: str) -> None:
        if argv not in [s["argv"] for s in starts]:
            starts.append({"label": label, "argv": argv, "file": file, "cwd": cwd})

    streamlit = [f for f, t in texts.items() if re.search(r"^\s*(import streamlit|from streamlit)", t, re.M)]
    if streamlit:
        file = min(streamlit, key=lambda f: (f.count("/"), ENTRY_NAMES.index(Path(f).name) if Path(f).name in ENTRY_NAMES else 99, f"python {f}" not in readme, f))
        add(f"streamlit run {file}", ["{venv}/bin/streamlit", "run", file, "--server.headless", "true", "--server.address", "127.0.0.1"], file, "code")
    for name, target in sorted(scripts.items(), key=lambda s: canonicalize_name(s[0]) != canonicalize_name(repo)):
        add(name, [f"{{venv}}/bin/{name}"], _module_file(project, target.split(":")[0]), "results")

    def rank(file: str) -> tuple:
        name = Path(file).name
        shown = re.search(rf"python3?\s+(\./)?{re.escape(file)}\b", readme)
        return (not shown, name not in ENTRY_NAMES and canonicalize_name(Path(file).stem) != canonicalize_name(repo), file.count("/"), ENTRY_NAMES.index(name) if name in ENTRY_NAMES else 50, file)

    runnable = [f for f, t in texts.items() if "__name__" in t and "__main__" in t or Path(f).name in ENTRY_NAMES or (f in project.top and f != "setup.py")]
    for file in sorted((f for f in runnable if Path(f).name != "setup.py"), key=rank)[:12]:
        if Path(file).name == "__main__.py" and "/" in file:
            module = re.sub(r"^(src|lib)/", "", os.path.dirname(file)).replace("/", ".")
            if is_package or not file.startswith("src/"):
                add(f"python -m {module}", ["{venv}/bin/python", "-m", module], file, "code")
        elif not is_package or not scripts or file in project.top:
            add(f"python {file}", ["{venv}/bin/python", file], file, "code")
    if not starts:
        return False

    # Abhängigkeiten
    lines, options, extras, guessed = [], [], [], False
    # Fertige Pakete nennen ihre Abhängigkeiten selbst, dort stehen in requirements.txt oft nur
    # Werkzeuge der Entwickler. Ohne eigenen Startbefehl ist es umgekehrt.
    if is_package and scripts:
        requirement_file = ""
    elif requirement_file:
        is_package = False
    if requirement_file:
        lines, options = _requirement_lines(project, requirement_file, set())
    if is_package:
        lines += _setup_requires(project)
        more, extras = _toml_requires(data)
        lines += more
    imports = _imports(project, [f for f in code if not (is_package and requirement_file)][:300])
    if not requirement_file and not is_package:
        outside = {i for i in imports if i not in sys.stdlib_module_names}
        lines = sorted({IMPORTS[i] for i in outside if i in IMPORTS})
        guessed = bool(lines)
        unknown = sorted(outside - set(IMPORTS))[:10]
        if unknown:
            plan["notes"].append(f"Das Projekt nennt seine Zusatzpakete nicht. Unbekannt und deshalb nicht installiert: {', '.join(unknown)}.")
        if guessed:
            plan["notes"].append("Das Projekt nennt seine Zusatzpakete nicht. TabDesk hat sie aus dem Quelltext abgeleitet.")
    environment = _environment(python or "3.13", arch)
    requirements: dict[str, Requirement] = {}
    for line in lines:
        try:
            req = Requirement(re.sub(r"\s*;.*$", "", line) if "git+" in line and " @ " not in line else line)
            if req.marker and not req.marker.evaluate(environment):
                continue
        except (InvalidRequirement, InvalidMarker):
            plan["notes"].append(f"Diese Angabe konnte TabDesk nicht prüfen: {line[:120]}")
            continue
        requirements.setdefault(canonicalize_name(req.name), req)
    needs = _python_needs(project, data)

    def check_all(version: str) -> list[dict]:
        with ThreadPoolExecutor(8) as pool:
            return list(pool.map(lambda r: check_package(r, fetch, version, arch, peek), list(requirements.values())[:80]))

    fetch, peek = functools.cache(fetch), functools.cache(peek)  # sonst lädt jede Python-Version alles neu
    packages = check_all(python or "3.13")
    own = ""
    if python and (not _python_ok(needs, python) or any(p["state"] == "blocked" for p in packages)):
        # Vielleicht passt eine andere Python-Version. Die lädt TabDesk dann nur für dieses Programm.
        fixed = sum(p["state"] == "blocked" for p in packages) if _python_ok(needs, python) else len(packages) + 1
        for version in PYTHONS:
            if version != python and _python_ok(needs, version):
                other = check_all(version)
                blocked = sum(p["state"] == "blocked" for p in other)
                if blocked < fixed:
                    fixed, packages, own = blocked, other, version
                if not blocked:
                    break
    if own:
        plan["notes"].append(f"Das Programm passt nicht zu Python {python} aus Debian. TabDesk lädt dafür zusätzlich Python {own}.")
    plan["packages"] = packages
    for option in options:
        if re.match(r"(--extra-index-url|--index-url|-i|--find-links|-f|--trusted-host)", option):
            plan["notes"].append(f"Achtung, Pakete kommen auch aus einer anderen Quelle: {option[:150]}")
    for package in packages:
        if package["state"] == "blocked":
            plan["blockers"].append(f"Das Paket „{package['name']}“ {package['note']}.")
    if python and not own and not _python_ok(needs, python):
        plan["blockers"].append(f"Das Programm braucht Python {needs}, in Debian ist Python {python}.")

    apt = [(p, f"für {name}") for name in dict.fromkeys([*requirements, canonicalize_name(repo), canonicalize_name(str(data.get("project", {}).get("name") or repo))]) for p in APT.get(name, [])]
    if any(p["state"] == "build" for p in packages):
        apt += [(p, "zum Bauen von Python-Paketen") for p in BUILD_TOOLS]
    if AI & set(requirements):
        plan["notes"].append("Das Programm nutzt KI-Modelle. Der Download kann mehrere GB groß sein, und ohne Grafikkarte rechnet es langsam.")
    toolkit = next((GUI[n] for n in requirements if n in GUI), "") or next((GUI_IMPORTS[i] for i in sorted(imports) if i in GUI_IMPORTS), "")
    if toolkit:
        plan["gui"] = toolkit
        if toolkit == "Tkinter":
            apt.append(("python3-tk", "für das Programmfenster"))
        if toolkit == "GTK":
            text = " ".join(texts.values())
            apt += [("python3-gi", "für das Programmfenster"), ("gir1.2-gtk-4.0" if re.search(r"['\"]Gtk['\"], *['\"]4", text) else "gir1.2-gtk-3.0", "für das Programmfenster")]
            if "Adw" in text:
                apt.append(("gir1.2-adw-1", "für das Programmfenster"))
    plan.update(kind="python", starts=starts)
    plan["install"] = {"requirements": requirement_file, "package": is_package, "extras": extras, "python": own, "names": [str(r) for r in requirements.values()] if guessed else []}
    _add_apt(plan, apt)
    return True


# --- Andere Arten ------------------------------------------------------------------------------------


NATIVE_NODE = {"better-sqlite3", "sqlite3", "bcrypt", "canvas", "node-pty", "usb", "serialport", "argon2", "re2", "isolated-vm"}


def _node_plan(project: Project, plan: dict) -> bool:
    try:
        data = json.loads(project.read("package.json"))
        assert isinstance(data, dict)
    except (ValueError, AssertionError):
        return False

    def table(key: str) -> dict:
        return data[key] if isinstance(data.get(key), dict) else {}

    deps = {**table("dependencies"), **table("optionalDependencies")}
    every = {**deps, **table("devDependencies")}
    scripts = table("scripts")
    starts = []
    bins = data.get("bin")
    bins = {str(data.get("name") or "start").split("/")[-1]: bins} if isinstance(bins, str) else bins if isinstance(bins, dict) else {}
    for name, file in bins.items():
        if isinstance(file, str) and ".." not in file:
            starts.append({"label": name, "argv": ["node", f"{{code}}/{file.removeprefix('./')}"], "file": file, "cwd": "results"})
    for name in ("start", "start:prod", "serve", "preview", "dev"):
        if name in scripts:
            starts.append({"label": f"npm run {name}", "argv": ["npm", "run", name, "--"], "file": "", "cwd": "code"})
    main = data.get("main") if isinstance(data.get("main"), str) else "index.js"
    if not starts and main.removeprefix("./") in project.files:
        starts.append({"label": f"node {main}", "argv": ["node", main], "file": main, "cwd": "code"})
    if not starts:
        return False
    if "electron" in every:
        plan["gui"] = "Electron"
    manager = str(data.get("packageManager") or "")
    match = re.fullmatch(r"(pnpm|yarn|npm|bun)@(\d+(?:\.\d+)*)\S*", manager)
    tool, version = (match[1], match[2]) if match else next(((t, "") for t, f in (("pnpm", "pnpm-lock.yaml"), ("yarn", "yarn.lock"), ("bun", "bun.lock"), ("bun", "bun.lockb")) if f in project.top), ("npm", ""))
    if any("bun " in str(v) for v in scripts.values()) and tool == "npm":
        tool, version = "bun", ""
    engines = str(table("engines").get("node") or "")
    if not engines and re.fullmatch(r"v?\d+(\.\d+)*\s*", project.read(".nvmrc") or "-"):
        engines = f">={project.read('.nvmrc').strip().lstrip('v')}"
    plan.update(kind="node", starts=starts)
    plan["packages"] = [{"name": n, "spec": str(v), "version": "", "size": None, "state": "ok", "note": ""} for n, v in list(deps.items())[:80]]
    dev_needed = any(s["argv"][0] == "npm" for s in starts) or "build" in scripts or "prepare" in scripts
    plan["install"] = {"lock": "package-lock.json" in project.top or "npm-shrinkwrap.json" in project.top, "build": "build" in scripts, "dev": dev_needed, "node": engines, "manager": tool, "manager_version": version}
    plan["tools"] = [f"Node.js {engines}".strip() + " von nodejs.org", *([f"{tool} (Paketverwaltung)"] if tool != "npm" else [])]
    _add_apt(plan, [("libatomic1", "für Node.js")])
    _add_apt(plan, [(p, "zum Bauen einzelner Zusatzpakete, falls die Installation sonst abbricht") for p in ("build-essential", "python3")], on=bool(NATIVE_NODE & set(every)))
    return True


# --- Go und Rust aus dem Quelltext bauen -----------------------------------------------------------

CRATE_APT = {"openssl-sys": ["libssl-dev"], "alsa-sys": ["libasound2-dev"], "libdbus-sys": ["libdbus-1-dev"], "libudev-sys": ["libudev-dev"], "libsqlite3-sys": [], "pcap": ["libpcap-dev"], "libclang-sys": ["clang"], "clang-sys": ["clang"],
             "clang-runtime": ["clang"], "protobuf-src": ["cmake"], "cmake": ["cmake"], "prost-build": ["protobuf-compiler"], "yeslogic-fontconfig-sys": ["libfontconfig-dev"], "fontconfig-sys": ["libfontconfig-dev"]}
RUST_GUI = {"eframe", "iced", "gtk4", "gtk", "tauri", "slint", "druid", "bevy", "winit", "egui"}


def _native_gui(project: Project) -> str:
    """Fensterbibliothek eines Programms, das nicht in Python geschrieben ist."""
    package = project.read("package.json")
    if re.search(r'"@tauri-apps/', package):
        return "Tauri"
    if re.search(r'"electron(-builder|-packager|-forge)?"\s*:', package):
        return "Electron"
    for file in (f for f in project.files if f == "Cargo.toml" or f.endswith("/Cargo.toml")):
        if RUST_GUI & set(_toml(project.read(file)).get("dependencies") or {}):
            return "Rust"
    if re.search(r"fyne\.io|gioui\.org|wailsapp", project.read("go.mod")):
        return "Go"
    build = "".join(project.read(f) for f in ("CMakeLists.txt", "meson.build", "configure.ac"))
    match = re.search(r"\b(Qt[56]|gtk\+?-?[34]|wxWidgets|FLTK)\b", build, re.I)
    return match[1] if match else ""


def _go_plan(project: Project, repo: str, plan: dict) -> bool:
    text = project.read("go.mod")
    mains = []
    for file in project.files:
        folder = os.path.dirname(file)
        if file.endswith(".go") and not file.endswith("_test.go") and (not folder or re.fullmatch(r"(cmd/)?[^/]+/main\.go", file)):
            if re.search(r"^package main\b", project.read(file), re.M) and folder not in mains:
                mains.append(folder)
    if not text or not mains:
        return False
    module = (re.search(r"^module\s+(\S+)", text, re.M) or ["", repo])[1]
    module_name = next(p for p in reversed(module.split("/")) if not re.fullmatch(r"v\d+", p))
    named = [(f, os.path.basename(f) if f else module_name) for f in mains]
    named.sort(key=lambda m: (canonicalize_name(m[1]) != canonicalize_name(repo), bool(m[0]), m[0].split("/")[0] in SIDE_DIRS, m[0]))
    version = re.search(r"^(?:toolchain\s+go|go\s+)(\d[\d.]*)", text, re.M)
    plan.update(kind="go", starts=[{"label": n, "argv": [f"{{venv}}/bin/{n}"], "file": f"{f}/main.go" if f else "main.go", "cwd": "results"} for f, n in named[:8]])
    cgo = bool(re.search(r"mattn/go-sqlite3|google/gopacket|libpcap", text))
    plan["install"] = {"go": version[1] if version else "1.0", "targets": {n: f"./{f}" if f else "." for f, n in named[:8]}, "cgo": cgo}
    plan["tools"] = ["Go von golang.org, baut das Programm aus dem Quelltext"]
    if cgo:
        _add_apt(plan, [(p, "zum Bauen") for p in ("build-essential", "libpcap-dev") if p != "libpcap-dev" or "pcap" in text])
    plan["gui"] = _native_gui(project)
    return True


def _rust_plan(project: Project, repo: str, plan: dict) -> bool:
    found = []
    for file in (f for f in project.files if f == "Cargo.toml" or f.endswith("/Cargo.toml")):
        data, folder = _toml(project.read(file)), os.path.dirname(file)
        if not isinstance(data.get("package"), dict) or SIDE_DIRS & set(folder.split("/")):
            continue
        prefix = f"{folder}/" if folder else ""
        bins = [b.get("name") for b in data.get("bin") or [] if isinstance(b, dict)]
        if f"{prefix}src/main.rs" in project.files and not bins:
            bins = [data["package"].get("default-run") or data["package"].get("name")]
        bins += [Path(f).stem for f in project.files if f.startswith(f"{prefix}src/bin/") and f.endswith(".rs")]
        found += [(folder, b) for b in dict.fromkeys(bins) if isinstance(b, str) and re.fullmatch(r"[\w.-]+", b)]
    if not found:
        return False
    plan["gui"] = _native_gui(project)
    found.sort(key=lambda f: (canonicalize_name(f[1]) != canonicalize_name(repo), "cli" not in f[1], f[0].count("/"), f[0]))
    folder = found[0][0]
    plan.update(kind="rust", starts=[{"label": b, "argv": [f"{{venv}}/bin/{b}"], "file": "", "cwd": "results"} for f, b in found if f == folder][:8])
    lock = project.read("Cargo.lock", 5_000_000)
    plan["install"] = {"folder": folder or ".", "locked": bool(lock)}
    plan["tools"] = ["Rust von rust-lang.org, baut das Programm aus dem Quelltext"]
    plan["notes"].append("Rust-Programme zu bauen dauert auf dem Tablet oft 5 bis 30 Minuten und braucht mehrere GB Platz. Schließe das Tablet am besten ans Ladegerät an.")
    _add_apt(plan, [(p, "zum Bauen") for p in ("build-essential", "pkg-config")])
    crates = set(re.findall(r'^name = "([^"]+)"', lock, re.M))
    _add_apt(plan, [(p, f"für {crate}") for crate, packages in CRATE_APT.items() if crate in crates for p in packages])
    return True


def _script_plan(project: Project, repo: str, plan: dict) -> bool:
    readme = project.readme()
    scripts = []
    for file in project.files:
        if file.count("/") > 1 or SIDE_DIRS & set(file.split("/")[:-1]) - {"scripts"}:
            continue
        head = project.read(file, 200)
        shebang = re.match(r"#!\s*(?:/usr/bin/env\s+|/(?:usr/)?bin/)(bash|sh|zsh|perl|awk|dash)\b", head)
        if file.endswith((".sh", ".bash")) or shebang:
            scripts.append((file, shebang[1] if shebang else "bash"))
    scripts = [s for s in scripts if not re.search(r"(^|/)(install|setup|uninstall|build|configure|test)[^/]*$", s[0])] or scripts
    if not scripts:
        return False
    scripts.sort(key=lambda s: (canonicalize_name(Path(s[0]).stem) != canonicalize_name(repo), s[0] not in readme, s[0].count("/"), s[0]))
    plan.update(kind="script", install={}, starts=[{"label": f, "argv": [shell, f"{{code}}/{f}"], "file": f, "cwd": "results"} for f, shell in scripts[:12]])
    _add_apt(plan, [(s, "führt das Skript aus") for s in ("zsh",) if scripts[0][1] == s])
    return True


def pick_assets(release: object, arch: str) -> tuple[list[dict], list[str]]:
    """Sucht im neuesten GitHub-Release fertige Dateien, die dem Namen nach passen. Die beste zuerst."""
    if not isinstance(release, dict):
        return [], []
    wanted = r"(aarch64|arm64|armv8)" if arch == "aarch64" else r"(x86_64|amd64|x64)"
    assets = [a for a in release.get("assets") or [] if isinstance(a, dict) and isinstance(a.get("name"), str)]
    names = [a["name"] for a in assets]
    good = []
    for asset in assets:
        name = asset["name"].lower()
        if not re.search(wanted, name) or re.search(r"(darwin|macos|apple|osx|windows|win32|win64|freebsd|android|\.exe|\.msi|\.dmg)", name):
            continue
        if re.search(r"\.(sha\d*|sha256sum|sig|asc|minisig|sbom|json|txt|deb|rpm|apk|appimage|zsync|pem|zst|md5)$", name):
            continue
        if re.search(r"(^|[._-])(symbols?|debug|dbg|debuginfo|pdbs?|src|source|sdk|headers|dev|devel|unsigned)([._-]|$)", name):
            continue
        archive = bool(re.search(r"\.(tar\.(gz|xz|bz2)|tgz|txz|zip)$", name))
        if not archive and "." in re.sub(r"v?\d+(\.\d+)+", "", name):
            continue
        good.append(("linux" not in name, "musl" in name, not archive, len(name), asset))
    good.sort(key=lambda g: g[:4])
    return [g[4] for g in good], names


def _asset_plan(repo: str, release: object, arch: str, plan: dict, probe) -> bool:
    """Fertiges Programm, .deb-Paket, AppImage oder .jar aus dem neuesten Release."""
    # Der Name allein kann täuschen: hineinsehen, bevor hunderte MB geladen werden.
    asset = next((a for a in pick_assets(release, arch)[0][:4] if probe(a.get("browser_download_url") or "", a["name"], arch) is not False), None)
    assets = [a for a in (release.get("assets") or [] if isinstance(release, dict) else []) if isinstance(a, dict) and isinstance(a.get("name"), str)]
    debian = "arm64" if arch == "aarch64" else "amd64"
    kind, start = "binary", {"label": repo, "argv": ["{binary}"], "file": "", "cwd": "auto"}
    if not asset:
        asset = next((a for a in assets if re.search(rf"(?:{debian}|{arch}|_all)\.deb$", a["name"].lower())), None)
        kind, start = "apt", {**start, "cwd": "results"}
    if not asset:
        asset = next((a for a in assets if a["name"].lower().endswith(".appimage") and re.search(r"(aarch64|arm64)" if arch == "aarch64" else r"(x86_64|amd64|x64)", a["name"].lower())), None)
        kind = "binary"
        if asset:
            plan["gui"] = plan["gui"] or "AppImage"
    if not asset:
        jars = [a for a in assets if a["name"].lower().endswith(".jar") and not re.search(r"sources|javadoc|(windows|darwin|macos|x86_64|amd64)", a["name"].lower())]
        asset = min(jars, key=lambda a: len(a["name"]), default=None)
        kind, start = "binary", {**start, "argv": ["java", "-jar", "{binary}"]}
        if asset:
            _add_apt(plan, [("default-jre-headless", "Java, führt das Programm aus")])
    if not asset or not asset.get("browser_download_url"):
        return False
    tag = release.get("tag_name") or ""
    plan.update(kind=kind, starts=[start])
    plan["install"] = {"url": asset["browser_download_url"], "name": asset["name"], "digest": asset.get("digest") or "", "tag": tag}
    plan["packages"] = [{"name": asset["name"], "spec": "", "version": tag, "size": asset.get("size"), "state": "ok", "note": "fertiges Programm aus dem GitHub-Release"}]
    return True


def _debian_plan(repo: str, debian: dict | None, plan: dict) -> bool:
    """Viele bekannte Programme gibt es fertig in Debian."""
    if not debian:
        return False
    plan.update(kind="apt", starts=[{"label": repo, "argv": ["{binary}"], "file": "", "cwd": "results"}])
    plan["install"] = {"package": debian["name"], "tag": debian["version"]}
    plan["packages"] = [{"name": debian["name"], "spec": "", "version": debian["version"], "size": debian.get("size"), "state": "ok", "note": "fertiges Paket aus Debian"}]
    plan["notes"].append("Für ARM64 gibt es auf GitHub keine fertige Datei. Debian hat das Programm aber in seiner Paketsammlung, vielleicht nicht in der allerneuesten Version.")
    return True


def _why_not(release: object, arch: str, plan: dict, compiled: str) -> bool:
    _, names = pick_assets(release, arch)
    text = " ".join(names).lower()
    if re.search(r"linux[^ ]*(x86_64|amd64|x64)|(x86_64|amd64|x64)[^ ]*linux|amd64\.deb|\.appimage", text):
        reason = "Dieses Programm gibt es für Linux nur mit Intel/AMD-Prozessor (x86_64), nicht für ARM64. Auf deinem Tablet läuft es nicht."
    elif re.search(r"\.(exe|msi)\b", text):
        reason = "Dieses Programm gibt es nur für Windows. Auf deinem Tablet läuft es nicht."
    elif re.search(r"\.apk\b", text):
        reason = "Das ist eine Android-App. Lade die APK-Datei und installiere sie direkt in Android."
    elif compiled and release is None:
        reason = f"Das Projekt enthält {compiled}-Quelltext. Ob es ein fertiges Programm für dein Tablet gibt, konnte TabDesk nicht nachsehen: GitHub hat nicht geantwortet. Versuche es in einer Stunde noch einmal."
    elif compiled:
        reason = f"Dieses Programm liegt nur als {compiled}-Quelltext vor und müsste erst übersetzt werden. Das kann TabDesk nicht."
    else:
        return False
    plan["blockers"].append(reason)
    return True


def _add_apt(plan: dict, items: list[tuple[str, str]], on: bool = True) -> None:
    known = {a["name"] for a in plan["apt"]}
    for name, why in items:
        if name not in known and re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", name):
            known.add(name)
            plan["apt"].append({"name": name, "why": why, "on": on})


def _readme_apt(readme: str) -> list[tuple[str, str]]:
    found = []
    for block in [*forms.code_blocks(readme), *re.findall(r"`([^`\n]+)`", readme)]:
        for line in re.findall(r"^\s*[$#]?\s*(?:sudo\s+)?apt(?:-get)?\s+(?:-\S+\s+)*install\s+([^\n&|;#]+)", block, re.M):
            found += [(w, "laut Anleitung des Programms") for w in line.replace("\\", " ").split() if re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", w) and w not in BASE_APT]
    return found[:15]


def _warn_limits(project: Project, plan: dict) -> None:
    """Sagt schon vor dem Installieren, was unter proot erfahrungsgemäß Ärger macht."""
    compose = "".join(project.read(f) for f in project.top if re.fullmatch(r"(docker-)?compose[^/]*\.ya?ml", f))
    images = re.findall(r"^\s*image:\s*[\"']?(?:\S*/)?(postgres|pgvector|mysql|mariadb|redis|valkey|mongo|elasticsearch|opensearch|rabbitmq|minio|qdrant|clickhouse)", compose, re.M)
    if images:
        plan["notes"].append(f"Das Projekt startet normalerweise in Docker zusammen mit: {', '.join(sorted(set(images)))}. Diese Dienste richtet TabDesk nicht ein. Braucht das Programm sie zwingend, startet es nicht.")
    found = re.findall(r"\b(bubblewrap|bwrap|firejail|nsjail|gvisor|seccomp|user namespaces?|network namespaces?|CAP_[A-Z_]+|eBPF|/dev/kvm|systemd|systemctl|WireGuard|iptables|nftables)\b", project.readme(), re.I)
    if found:
        names = ", ".join(sorted({f.lower() for f in found})[:5])
        plan["notes"].append(f"In der Anleitung kommt vor: {names}. Das geht auf Android ohne Root nicht. Einzelne Funktionen oder das ganze Programm könnten deshalb nicht laufen.")


def analyze(root: Path, repo: str, *, fetch: Fetch, python: str, arch: str, release: object = None, peek=lambda url: None,
            apt_names: set[str] | None = None, names: list[str] | None = None, debian: dict | None = None, probe=lambda url, name, arch: None) -> dict:
    project = Project(root, names)
    plan: dict = {"kind": None, "starts": [], "packages": [], "apt": [], "notes": [], "blockers": [], "gui": "", "install": {}, "fields": [], "tools": []}
    compiled = next((lang for file, lang in (("Cargo.toml", "Rust"), ("go.mod", "Go"), ("CMakeLists.txt", "C/C++"), ("meson.build", "C"), ("configure.ac", "C"), ("Makefile", "C"), ("pom.xml", "Java"), ("build.gradle", "Java"), ("build.gradle.kts", "Java/Kotlin"), ("Package.swift", "Swift"), ("pubspec.yaml", "Dart"))
                     if file in project.top and not (file == "Makefile" and not any(f.endswith((".c", ".cpp", ".cc")) for f in project.files))), "")
    native = compiled in ("Rust", "Go", "C/C++", "C") and not ({"pyproject.toml", "setup.py", "requirements.txt"} & project.top)

    def prebuilt() -> bool:
        plan["gui"] = _native_gui(project)
        if _asset_plan(repo, release, arch, plan, probe):
            return True
        plan["gui"] = ""
        return _debian_plan(repo, debian, plan)

    def from_source() -> bool:
        built = (compiled == "Go" and _go_plan(project, repo, plan)) or (compiled == "Rust" and _rust_plan(project, repo, plan))
        if built and release is None:
            plan["notes"].append("GitHub hat nicht geantwortet. Vielleicht gibt es ein fertiges Programm, das schneller installiert wäre. Versuche es dann in einer Stunde noch einmal.")
        return built

    python_plan = (lambda: False) if native else lambda: _python_plan(project, repo, fetch, python, arch, plan, peek)
    # Electron und Tauri: Das fertige Paket ist viel kleiner und schneller als selbst zu bauen.
    packaged = "package.json" in project.top and bool(_native_gui(project))
    done = ((packaged and prebuilt()) or (native and (prebuilt() or from_source())) or python_plan() or ("package.json" in project.top and _node_plan(project, plan))
            or (not compiled and _script_plan(project, repo, plan)) or (not native and (prebuilt() or from_source())) or _why_not(release, arch, plan, compiled))
    if not done:
        other = next((system for ext, system in OTHER_SYSTEMS.items() if any(f.endswith(ext) or f"{ext}/" in f for f in project.files)), "")
        if other:
            reason = f"Dieses Programm ist für {other}. Auf deinem Tablet läuft es nicht."
        elif "Dockerfile" in project.top or any("docker-compose" in f or f == "compose.yaml" for f in project.top):
            reason = "Dieses Programm läuft nur in Docker. Das geht auf Android ohne Root nicht."
        elif any(f.endswith(".ipynb") for f in project.files):
            reason = "Das ist eine Sammlung von Jupyter-Notizbüchern, kein Programm zum Starten."
        else:
            reason = "TabDesk findet hier nichts, was sich starten lässt. Vielleicht ist es eine Bibliothek oder eine Sammlung von Texten."
        plan["blockers"].append(reason)
        return plan
    if plan["kind"]:
        if plan["kind"] not in ("binary", "apt"):
            if apt_names:
                _add_apt(plan, [a for a in _readme_apt(project.readme()) if a[0] != canonicalize_name(repo)])
                missing = [a["name"] for a in plan["apt"] if a["name"] not in apt_names]
                plan["apt"] = [a for a in plan["apt"] if a["name"] in apt_names]
                if missing:
                    plan["notes"].append(f"Diese Zusätze gibt es in Debian nicht unter diesem Namen: {', '.join(missing)}.")
        settings = forms.from_env_file(next((t for f in forms.ENV_FILES if (t := project.read(f))), ""))
        for start in plan["starts"]:
            start["fields"] = forms.unique([*fields_for(project, start), *settings])
        _warn_limits(project, plan)
        if plan["gui"]:
            plan["notes"].append(f"Das Programm hat ein eigenes Fenster ({plan['gui']}). Es öffnet sich im Linux-Desktop, dafür schaltet TabDesk zur App Termux:X11 um.")
        if ".gitmodules" in project.top and plan["kind"] not in ("binary", "apt"):
            plan["notes"].append("Das Projekt bindet weitere Projekte ein, die TabDesk nicht mitlädt.")
    return plan


def elf_arch(path: Path) -> str:
    """Für welchen Prozessor ist diese Programmdatei? Leer, wenn es keine ist."""
    try:
        with open(path, "rb") as handle:
            return elf_head(handle.read(20))
    except OSError:
        return ""


def elf_head(head: bytes) -> str:
    if len(head) < 20 or head[:4] != b"\x7fELF":
        return ""
    return {183: "aarch64", 62: "x86_64", 40: "arm", 3: "i686"}.get(int.from_bytes(head[18:20], "little"), "unbekannt")
