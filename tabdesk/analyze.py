"""Untersucht ein heruntergeladenes Projekt, ohne etwas davon auszuführen.

Ergebnis ist ein Plan: Art, mögliche Startbefehle, was installiert würde und
was dagegen spricht. Erst nach dem OK des Nutzers wird daraus eine Installation.
"""

from __future__ import annotations

import ast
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

    def __init__(self, root: Path):
        self.root = root
        self.files: list[str] = []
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
    with ThreadPoolExecutor(8) as pool:
        packages = list(pool.map(lambda r: check_package(r, fetch, python or "3.13", arch, peek), list(requirements.values())[:80]))
    plan["packages"] = packages
    for option in options:
        if re.match(r"(--extra-index-url|--index-url|-i|--find-links|-f|--trusted-host)", option):
            plan["notes"].append(f"Achtung, Pakete kommen auch aus einer anderen Quelle: {option[:150]}")
    for package in packages:
        if package["state"] == "blocked":
            plan["blockers"].append(f"Das Paket „{package['name']}“ {package['note']}.")
    needs = data.get("project", {}).get("requires-python") or data.get("tool", {}).get("poetry", {}).get("dependencies", {}).get("python")
    if not needs:
        found = re.search(r"python_requires\s*=\s*[\"']?([^\"'\n]+)", project.read("setup.py") + "\n" + project.read("setup.cfg"))
        needs = found[1].strip(" ,)") if found else None
    if isinstance(needs, str) and needs.startswith(("^", "~")) and "=" not in needs[:2]:
        needs = f">={needs[1:]}" + (",<4" if needs[0] == "^" else "")
    if python and not _python_ok(needs, python):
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
    plan.update(kind="python", starts=starts)
    plan["install"] = {"requirements": requirement_file, "package": is_package, "extras": extras, "names": [str(r) for r in requirements.values()] if guessed else []}
    _add_apt(plan, apt)
    return True


# --- Andere Arten ------------------------------------------------------------------------------------


def _node_plan(project: Project, plan: dict) -> bool:
    try:
        data = json.loads(project.read("package.json"))
        assert isinstance(data, dict)
    except (ValueError, AssertionError):
        return False
    deps = {**(data.get("dependencies") or {}), **(data.get("optionalDependencies") or {})}
    every = {**deps, **(data.get("devDependencies") or {})}
    starts = []
    bins = data.get("bin")
    bins = {str(data.get("name") or "start").split("/")[-1]: bins} if isinstance(bins, str) else bins if isinstance(bins, dict) else {}
    for name, file in bins.items():
        if isinstance(file, str) and ".." not in file:
            starts.append({"label": name, "argv": ["node", f"{{code}}/{file.removeprefix('./')}"], "file": file, "cwd": "results"})
    if "start" in (data.get("scripts") or {}):
        starts.append({"label": "npm start", "argv": ["npm", "start", "--"], "file": "", "cwd": "code"})
    main = data.get("main") if isinstance(data.get("main"), str) else "index.js"
    if not starts and main.removeprefix("./") in project.files:
        starts.append({"label": f"node {main}", "argv": ["node", main], "file": main, "cwd": "code"})
    if not starts:
        return False
    if "electron" in every:
        plan["gui"] = "Electron"
    plan.update(kind="node", starts=starts)
    plan["packages"] = [{"name": n, "spec": str(v), "version": "", "size": None, "state": "ok", "note": ""} for n, v in list(deps.items())[:80]]
    plan["install"] = {"lock": "package-lock.json" in project.top, "build": "build" in (data.get("scripts") or {}) and bool(data.get("devDependencies"))}
    _add_apt(plan, [("nodejs", "führt das Programm aus"), ("npm", "lädt die Zusatzpakete, bringt selbst viele kleine Pakete mit")])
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


def pick_asset(release: object, arch: str) -> tuple[dict | None, list[str]]:
    """Sucht im neuesten GitHub-Release die fertige Datei für dieses Gerät."""
    if not isinstance(release, dict):
        return None, []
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
        archive = bool(re.search(r"\.(tar\.(gz|xz|bz2)|tgz|txz|zip)$", name))
        if not archive and "." in re.sub(r"v?\d+(\.\d+)+", "", name):
            continue
        good.append(("linux" not in name, "musl" in name, not archive, len(name), asset))
    good.sort(key=lambda g: g[:4])
    return (good[0][4] if good else None), names


def _release_plan(repo: str, release: object, arch: str, plan: dict, compiled: str) -> bool:
    asset, names = pick_asset(release, arch)
    if asset:
        plan.update(kind="binary", starts=[{"label": repo, "argv": ["{binary}"], "file": "", "cwd": "results"}])
        plan["install"] = {"url": asset.get("browser_download_url"), "name": asset["name"], "digest": asset.get("digest") or "", "tag": release.get("tag_name") or ""}
        plan["packages"] = [{"name": asset["name"], "spec": "", "version": release.get("tag_name") or "", "size": asset.get("size"), "state": "ok", "note": "fertiges Programm aus dem GitHub-Release"}]
        return True
    text = " ".join(names).lower()
    if re.search(r"(aarch64|arm64)[^ ]*\.(deb|appimage)|_arm64\.deb", text):
        reason = "Dieses Programm gibt es für ARM64 nur als .deb- oder AppImage-Paket. Das kann TabDesk noch nicht."
    elif re.search(r"linux[^ ]*(x86_64|amd64|x64)|(x86_64|amd64|x64)[^ ]*linux|amd64\.deb|\.appimage", text):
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


def _add_apt(plan: dict, items: list[tuple[str, str]]) -> None:
    known = {a["name"] for a in plan["apt"]}
    for name, why in items:
        if name not in known and re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", name):
            known.add(name)
            plan["apt"].append({"name": name, "why": why})


def _readme_apt(readme: str) -> list[tuple[str, str]]:
    found = []
    for block in [*forms.code_blocks(readme), *re.findall(r"`([^`\n]+)`", readme)]:
        for line in re.findall(r"^\s*[$#]?\s*(?:sudo\s+)?apt(?:-get)?\s+(?:-\S+\s+)*install\s+([^\n&|;#]+)", block, re.M):
            found += [(w, "laut Anleitung des Programms") for w in line.replace("\\", " ").split() if re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", w) and w not in BASE_APT]
    return found[:15]


def analyze(root: Path, repo: str, *, fetch: Fetch, python: str, arch: str, release: object = None, peek=lambda url: None,
            apt_names: set[str] | None = None) -> dict:
    project = Project(root)
    plan: dict = {"kind": None, "starts": [], "packages": [], "apt": [], "notes": [], "blockers": [], "gui": "", "install": {}, "fields": []}
    compiled = next((lang for file, lang in (("Cargo.toml", "Rust"), ("go.mod", "Go"), ("CMakeLists.txt", "C/C++"), ("meson.build", "C"), ("configure.ac", "C"), ("Makefile", "C"), ("pom.xml", "Java"), ("build.gradle", "Java"), ("build.gradle.kts", "Java/Kotlin"), ("Package.swift", "Swift"), ("pubspec.yaml", "Dart"))
                     if file in project.top and not (file == "Makefile" and not any(f.endswith((".c", ".cpp", ".cc")) for f in project.files))), "")
    native = compiled in ("Rust", "Go", "C/C++", "C") and not ({"pyproject.toml", "setup.py", "requirements.txt"} & project.top)
    done = (native and _release_plan(repo, release, arch, plan, compiled)) or _python_plan(project, repo, fetch, python, arch, plan, peek) \
        or ("package.json" in project.top and _node_plan(project, plan)) or (not compiled and _script_plan(project, repo, plan)) \
        or _release_plan(repo, release, arch, plan, compiled)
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
        if plan["kind"] != "binary":
            if apt_names:
                _add_apt(plan, [a for a in _readme_apt(project.readme()) if a[0] != canonicalize_name(repo)])
                missing = [a["name"] for a in plan["apt"] if a["name"] not in apt_names]
                plan["apt"] = [a for a in plan["apt"] if a["name"] in apt_names]
                if missing:
                    plan["notes"].append(f"Diese Zusätze gibt es in Debian nicht unter diesem Namen: {', '.join(missing)}.")
        for start in plan["starts"]:
            start["fields"] = fields_for(project, start)
        if plan["gui"]:
            plan["notes"].append(f"Das Programm hat ein eigenes Fenster ({plan['gui']}). Installieren geht schon, starten kannst du es erst ab Phase 3.")
        if ".gitmodules" in project.top:
            plan["notes"].append("Das Projekt bindet weitere Projekte ein, die TabDesk nicht mitlädt.")
    return plan


def elf_arch(path: Path) -> str:
    """Für welchen Prozessor ist diese Programmdatei? Leer, wenn es keine ist."""
    try:
        with open(path, "rb") as handle:
            head = handle.read(20)
    except OSError:
        return ""
    if len(head) < 20 or head[:4] != b"\x7fELF":
        return ""
    return {183: "aarch64", 62: "x86_64", 40: "arm", 3: "i686"}.get(int.from_bytes(head[18:20], "little"), "unbekannt")
