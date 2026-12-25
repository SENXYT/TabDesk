import io
import json
import shutil
import subprocess
import sys
import tarfile
import time

import psutil
import pytest

from direct import DirectPlatform
from tabdesk import analyze, diagnose, forms, procs, toolchains, web
from tabdesk.errors import UserError
from tabdesk.programs import parse_repo
from tabdesk.runner import Run, Runner, Step

DEMO = '''
import argparse, os, subprocess, sys, time
p = argparse.ArgumentParser()
p.add_argument("bild", help="Path to image")
p.add_argument("--groesse", type=int, default=10)
p.add_argument("--art", choices=["rund", "eckig"], default="rund")
p.add_argument("--schnell", action="store_true")
p.add_argument("--output", "-o", help="output file")
if __name__ == "__main__":
    a = p.parse_args()
    print("ARGS", vars(a))
    open("konfig.txt", "w").write("meins")
'''


@pytest.fixture
def platform(tmp_path, monkeypatch):
    monkeypatch.setenv("TABDESK_FILES", str(tmp_path / "TabDesk"))
    monkeypatch.setenv("TABDESK_STATE", str(tmp_path / "state"))
    return DirectPlatform(tmp_path)


@pytest.fixture
def github(tmp_path, parts):
    """Lokaler Ersatz für GitHub."""
    programs = parts["programs"]
    programs.github, programs.fetch, programs.peek = str(tmp_path / "github"), lambda url: None, lambda url: None
    programs.probe = lambda *args: None

    def commit(files, name="demo"):
        folder = tmp_path / "github/ich" / name
        folder.mkdir(parents=True, exist_ok=True)
        for file, text in files.items():
            (folder / file).parent.mkdir(parents=True, exist_ok=True)
            (folder / file).write_text(text)
        git = ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t"]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "add", "-A"], check=True)
        subprocess.run([*git, "commit", "-qm", "x"], check=True)
        return f"https://github.com/ich/{name}"

    return commit


def wait(runner, run_id):
    run = runner.get(run_id)
    assert run.done.wait(240)
    return run


def install(client, parts, url, start=0, apt=()):
    plan = client.job(client.post("/api/programs/inspect", url=url))
    assert plan["state"] == "done", plan
    plan = plan["result"]
    response = client.post("/api/programs/install", plan=plan["plan"], start=start, apt=list(apt))
    assert response.status_code == 200, response.json
    return plan, wait(parts["runner"], response.json["id"])


# --- Links ------------------------------------------------------------------------------


@pytest.mark.parametrize("text,expected", [
    ("https://github.com/psf/black", ("psf", "black", "")), ("github.com/psf/black.git", ("psf", "black", "")), (" https://www.github.com/a/b.c/tree/main/x ", ("a", "b.c", "main")),
    ("https://github.com/a/b?tab=readme", ("a", "b", "")), ("https://github.com/a/b#x", ("a", "b", "")), ("git@github.com:a/b.git", ("a", "b", "")),
])
def test_repo_links(text, expected):
    assert parse_repo(text) == expected


@pytest.mark.parametrize("text", ["", None, "https://gitlab.com/a/b", "https://github.com/a", "https://github.com/-x/y", "https://github.com/a/..", "https://evil.com/github.com/a/b", "https://github.com/a/b;rm -rf", "--upload-pack=x"])
def test_bad_repo_links(text):
    with pytest.raises(UserError):
        parse_repo(text)


# --- Formulare ----------------------------------------------------------------------------


def by_id(fields):
    return {f["id"]: f for f in fields}


def test_argparse_form():
    fields = by_id(forms.from_python(DEMO))
    assert list(fields) == ["bild", "--groesse", "--art", "--schnell", "--output"]
    assert fields["bild"]["type"] == "file" and fields["bild"]["required"] and "jpg" in fields["bild"]["accept"]
    assert fields["--groesse"]["type"] == "number" and fields["--groesse"]["default"] == "10"
    assert fields["--art"]["choices"] == ["rund", "eckig"]
    assert fields["--schnell"]["type"] == "switch"
    assert fields["--output"]["type"] == "save"


def test_argparse_subcommands_and_lists():
    fields = forms.from_python('''
import argparse
MODES = ("a", "b")
parser = argparse.ArgumentParser()
parser.add_argument("-v", "--verbose", action="count")
sub = parser.add_subparsers(dest="cmd")
one = sub.add_parser("eins")
one.add_argument("files", nargs="+")
two = sub.add_parser("zwei")
group = two.add_argument_group("x")
group.add_argument("--mode", choices=MODES)
group.add_argument("--out-dir")
''')
    got = by_id(fields)
    assert got["--verbose"]["command"] is None
    assert got["eins.files"]["type"] == "files" and got["eins.files"]["command"] == "eins"
    assert got["zwei.--mode"]["choices"] == ["a", "b"]
    assert got["zwei.--out-dir"]["type"] == "folder"


def test_click_and_typer_forms():
    fields = by_id(forms.from_python('''
import click
@click.command()
@click.argument("src", type=click.Path(exists=True), nargs=-1)
@click.option("--format", "-f", type=click.Choice(["png", "jpg"]), default="png", help="Format")
@click.option("--color/--no-color", default=True)
@click.option("--count", default=3)
def main(src, format, color, count): pass
'''))
    assert fields["src"]["type"] == "files" and fields["src"]["command"] is None
    assert fields["--format"]["choices"] == ["png", "jpg"] and fields["--format"]["default"] == "png"
    assert fields["--no-color"]["type"] == "switch" and fields["--count"]["type"] == "number"
    fields = by_id(forms.from_python('''
import typer
from typing import Annotated
app = typer.Typer()
@app.command()
def main(bild: Path, breite: int = 5, laut: bool = False, ziel: Annotated[Path, typer.Option("--ziel", help="output folder")] = None): pass
'''))
    assert fields["bild"]["type"] == "file" and fields["bild"]["required"]
    assert fields["--breite"]["type"] == "number" and fields["--laut"]["type"] == "switch"
    assert fields["--ziel"]["type"] == "folder"


def test_form_from_help_text():
    fields = by_id(forms.from_help('''usage: x [-h] [--size N] FILE

positional arguments:
  file                  input file

options:
  -h, --help            show this help message and exit
  -s SIZE, --size SIZE  size of the
                        thing (default: 5)
  --mode {a,b}          mode
  --fast                be fast
'''))
    assert set(fields) == {"file", "--size", "--mode", "--fast"}
    assert fields["file"]["type"] == "file" and fields["--fast"]["type"] == "switch"
    assert fields["--mode"]["choices"] == ["a", "b"]


def test_optparse_form():
    fields = by_id(forms.from_python('''
import optparse
p = optparse.OptionParser(usage="%prog [OPTIONS] URL [URL...]")
p.add_option("-f", "--format", help="Format")
p.add_option("-r", "--retries", type="int", default=3)
p.add_option("--alt", help=optparse.SUPPRESS_HELP)
'''))
    assert list(fields) == ["url", "--format", "--retries"] and fields["url"]["multiple"] == "once"
    assert forms.from_python("import optparse\np = optparse.OptionParser(usage='%prog [options] [data]')\np.add_option('--x')")[0]["multiple"] is None
    assert fields["url"]["label"] == "URL" and fields["url"]["flag"] is None and fields["--retries"]["type"] == "number"


def test_readme_examples_only_for_this_program():
    text = "```\npython andere.py --falsch 1\npython main.py --input a.jpg --fast\n```"
    assert [f["id"] for f in forms.from_readme(text, "main.py")] == ["--input", "--fast"]


def test_forms_survive_nonsense():
    for text in ("def (", "\0", "import argparse\np.add_argument(*x, **y)", "add_argument"):
        assert forms.from_python(text) == []


# --- Erkennen ----------------------------------------------------------------------------------


def project(tmp_path, files):
    root = tmp_path / "projekt"
    shutil.rmtree(root, ignore_errors=True)
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def pypi(**packages):
    """name=[(Version, [Dateien])]"""
    def fetch(url):
        name = url.split("/")[-2]
        if name not in packages:
            return 404
        return {"releases": {v: [{"filename": f, "size": 5} for f in files] for v, files in packages[name].items()}}
    return fetch


def check(root, fetch=lambda url: None, release=None, name="demo", python="3.13"):
    return analyze.analyze(root, name, fetch=fetch, python=python, arch="aarch64", release=release)


def test_python_packages_for_arm(tmp_path):
    fetch = pypi(
        good={"1.0": ["good-1.0-cp313-cp313-manylinux_2_17_aarch64.whl"], "2.0": ["good-2.0-cp313-cp313-win_amd64.whl"]},
        pure={"1.0": ["pure-1.0-py3-none-any.whl"]}, abi={"1.0": ["abi-1.0-cp38-abi3-manylinux2014_aarch64.whl"]},
        source={"1.0": ["source-1.0.tar.gz"]}, intel={"1.0": ["intel-1.0-cp313-cp313-manylinux_2_17_x86_64.whl"]}, musl={"1.0": ["musl-1.0-cp313-cp313-musllinux_1_1_aarch64.whl"]},
    )
    root = project(tmp_path, {"main.py": "import tkinter", "requirements.txt": "good==1.0\npure  # x\nabi\nsource\nintel\nmusl\nfehlt\npywin32; sys_platform == 'win32'\n-r mehr.txt\n", "mehr.txt": "pytesseract\n"})
    plan = check(root, fetch)
    states = {p["name"]: p["state"] for p in plan["packages"]}
    assert states == {"good": "ok", "pure": "ok", "abi": "ok", "source": "build", "intel": "blocked", "musl": "blocked", "fehlt": "blocked", "pytesseract": "blocked"}
    apt = {a["name"] for a in plan["apt"]}
    assert {"build-essential", "tesseract-ocr", "python3-tk"} <= apt
    assert plan["gui"] == "Tkinter" and any("intel" in b and "ARM64" in b for b in plan["blockers"])


def test_python_version_and_scripts(tmp_path):
    root = project(tmp_path, {"pyproject.toml": '[project]\nname="demo"\nrequires-python=">=3.14"\ndependencies=[]\n[project.scripts]\ndemo="demo.cli:main"\n', "demo/__init__.py": "", "demo/cli.py": DEMO, "demo/__main__.py": ""})
    plan = check(root)
    assert plan["blockers"] == [] and plan["install"]["python"] == "3.14"
    old = check(project(tmp_path / "alt", {"setup.cfg": "[options]\npython_requires = <3.5\n", "demo.py": ""}))
    assert "Python <3.5" in old["blockers"][0]
    assert plan["starts"][0]["argv"] == ["{venv}/bin/demo"] and len(plan["starts"][0]["fields"]) == 5
    assert plan["starts"][1]["argv"] == ["{venv}/bin/python", "-m", "demo"]


def test_guessed_packages_only_known_names(tmp_path):
    plan = check(project(tmp_path, {"x.py": "import PIL, os, komisch\nimport helfer", "helfer.py": ""}))
    assert plan["install"]["names"] == ["pillow"]
    assert any("komisch" in n and "helfer" not in n for n in plan["notes"])


@pytest.mark.parametrize("names,arch_ok", [
    (["app-linux-arm64.tar.gz", "app-linux-amd64.tar.gz", "app-darwin-arm64.tar.gz", "app-linux-arm64.tar.gz.sha256"], True),
    (["app_Linux_x86_64.tar.gz"], False), (["setup.exe"], False), (["app-arm64.AppImage"], True),
])
def test_release_choice(tmp_path, names, arch_ok):
    release = {"tag_name": "v1", "assets": [{"name": n, "browser_download_url": "https://x/" + n, "size": 1} for n in names]}
    plan = check(project(tmp_path, {"Cargo.toml": "", "src/main.rs": ""}), release=release)
    assert (plan["kind"] == "binary") == arch_ok
    if arch_ok:
        assert plan["install"]["name"] == names[0]
    else:
        assert plan["blockers"]


@pytest.mark.parametrize("files,word", [({"a.sln": ""}, "Windows"), ({"Dockerfile": ""}, "Docker"), ({"README.md": "x"}, "nichts"), ({"go.mod": ""}, "nicht nachsehen"), ({"n.ipynb": "{}"}, "Jupyter")])
def test_clear_no(tmp_path, files, word):
    plan = check(project(tmp_path, files))
    assert plan["kind"] is None and word in plan["blockers"][0]


def test_developer_tools_and_apt_names(tmp_path):
    root = project(tmp_path, {
        "setup.py": 'from setuptools import setup\nsetup(install_requires=["pydub"], entry_points={"console_scripts": ["demo = demo:main"]})', "demo.py": "def main(): pass",
        "requirements.txt": "flake8", "README.md": "```\nsudo apt install sox gibtsnicht demo\n➜ apt install vim\n```",
    })
    plan = analyze.analyze(root, "demo", fetch=lambda url: None, python="3.13", arch="aarch64", apt_names={"ffmpeg", "sox", "vim", "demo"})
    assert [p["name"] for p in plan["packages"]] == ["pydub"] and plan["install"]["requirements"] == ""
    assert [a["name"] for a in plan["apt"]] == ["ffmpeg", "sox"]
    assert any("gibtsnicht" in n for n in plan["notes"])


def test_poetry_and_extras(tmp_path):
    root = project(tmp_path, {"demo/cli.py": "", "demo/__init__.py": "", "pyproject.toml": """
[tool.poetry]
name = "demo"
[tool.poetry.scripts]
demo = "demo.cli:main"
[tool.poetry.dependencies]
python = "^3.10"
rich = "^13.2"
tiny = "^0.3.1"
near = "~1.4"
gpu = {version = "*", optional = true}
click = {version = "^8.5", optional = true}
[tool.poetry.extras]
cli = ["click"]
gpu = ["gpu"]
"""})
    plan = check(root)
    assert {p["name"]: p["spec"] for p in plan["packages"]} == {"rich": "<14,>=13.2", "tiny": "<0.4,>=0.3.1", "near": "<1.5,>=1.4", "click": "<9,>=8.5"}
    assert plan["install"]["extras"] == ["cli"] and plan["blockers"] == []


def test_pure_source_packages_need_no_compiler():
    from packaging.requirements import Requirement
    fetch = pypi(a={"1": ["a-1.tar.gz"]})
    for names, state in ((["a/x.py"], "ok"), (["a/x.c"], "build"), (None, "build")):
        assert analyze.check_package(Requirement("a"), fetch, "3.13", "aarch64", lambda url: names)["state"] == state


def test_node_and_shell(tmp_path):
    plan = check(project(tmp_path, {"package.json": json.dumps({"name": "x", "bin": {"x": "./cli.js"}, "dependencies": {"a": "1"}}), "cli.js": ""}))
    assert plan["kind"] == "node" and plan["starts"][0]["argv"] == ["node", "{code}/cli.js"]
    plan = check(project(tmp_path, {"demo.sh": "echo", "install.sh": ""}))
    assert plan["kind"] == "script" and [s["file"] for s in plan["starts"]] == ["demo.sh"]


def assets(*names):
    return {"tag_name": "v1", "assets": [{"name": n, "browser_download_url": "https://x/" + n, "size": 1} for n in names]}


def test_release_names_that_are_no_programs(tmp_path):
    root = project(tmp_path, {"a.sln": ""})
    names = ["symbols-arm64.zip", "PowerToysSetup-0.9-arm64.exe", "x-arm64-debug.zip", "sdk_arm64.tar.gz"]
    plan = check(root, release=assets(*names))
    assert plan["kind"] is None and "Windows" in plan["blockers"][0]
    # Der Name passt, der Inhalt nicht: TabDesk sieht vor dem Laden hinein und nimmt die nächste Datei.
    asked = []

    def probe(url, name, arch):
        asked.append((name, arch))
        return name != "x-arm64.zip"

    plan = analyze.analyze(root, "demo", fetch=lambda url: None, python="3.13", arch="aarch64", release=assets("x-arm64.zip", "y-arm64.zip"), probe=probe)
    assert plan["install"]["name"] == "y-arm64.zip" and {a for _, a in asked} == {"aarch64"}
    plan = analyze.analyze(root, "demo", fetch=lambda url: None, python="3.13", arch="aarch64", release=assets("x-arm64.zip"), probe=lambda *args: False)
    assert plan["kind"] is None and plan["blockers"]


def test_window_programs(tmp_path):
    plan = check(project(tmp_path / "a", {"package.json": '{"devDependencies": {"electron": "1"}}'}), release=assets("demo-arm64.AppImage", "demo-x86_64.AppImage"))
    assert plan["kind"] == "binary" and plan["install"]["name"] == "demo-arm64.AppImage" and plan["gui"] == "Electron"
    plan = check(project(tmp_path / "b", {"CMakeLists.txt": "find_package(Qt6 REQUIRED)"}), release=assets("demo_arm64.deb"))
    assert plan["gui"] == "Qt6" and any("Linux-Desktop" in n for n in plan["notes"])
    plan = check(project(tmp_path / "c", {"main.py": "import gi\ngi.require_version('Gtk', '4.0')\nfrom gi.repository import Gtk, Adw"}))
    assert plan["gui"] == "GTK" and {"python3-gi", "gir1.2-gtk-4.0", "gir1.2-adw-1"} <= {a["name"] for a in plan["apt"]}


def test_deb_and_jar_releases(tmp_path):
    plan = check(project(tmp_path, {"go.mod": ""}), release=assets("x_1_amd64.deb", "x_1_arm64.deb"))
    assert plan["kind"] == "apt" and plan["install"]["name"] == "x_1_arm64.deb"
    plan = check(project(tmp_path, {"pom.xml": ""}), release=assets("x-1.jar", "x-1-sources.jar"))
    assert plan["starts"][0]["argv"] == ["java", "-jar", "{binary}"] and plan["apt"][0]["name"] == "default-jre-headless"


def test_go_and_rust_from_source(tmp_path):
    main = "package main\nfunc main() {}\n"
    plan = check(project(tmp_path, {"go.mod": "module github.com/x/demo/v2\n\ngo 1.24.0\n", "cmd/demo/main.go": main, "cmd/zweites/main.go": main, "lib.go": "package demo"}), release=404)
    assert plan["kind"] == "go" and plan["blockers"] == []
    assert [s["label"] for s in plan["starts"]] == ["demo", "zweites"] and plan["install"]["go"] == "1.24.0" and plan["install"]["targets"]["demo"] == "./cmd/demo"
    plan = check(project(tmp_path, {"Cargo.toml": '[workspace]\nmembers=["cli"]', "cli/Cargo.toml": '[package]\nname="demo"', "cli/src/main.rs": "", "Cargo.lock": '[[package]]\nname = "openssl-sys"'}), release=404)
    assert plan["kind"] == "rust" and plan["install"] == {"folder": "cli", "locked": True} and "libssl-dev" in {a["name"] for a in plan["apt"]}


def test_other_python_when_packages_need_it(tmp_path):
    fetch = pypi(alt={"1.0": ["alt-1.0-cp312-cp312-manylinux_2_17_aarch64.whl"]})
    plan = check(project(tmp_path, {"main.py": "", "requirements.txt": "alt"}), fetch)
    assert plan["install"]["python"] == "3.12" and plan["blockers"] == [] and any("Python 3.12" in n for n in plan["notes"])


def test_server_settings_and_warnings(tmp_path):
    plan = check(project(tmp_path, {"main.py": "", ".env.example": "# Dein Schlüssel\nOPENAI_API_KEY=your-key\nPORT=3000 # Anschluss\n#DEBUG=1\nPATH=/x\nLEER=\n",
                                    "docker-compose.yml": "services:\n  db:\n    image: postgres:16\n", "README.md": "Uses bubblewrap for isolation"}))
    fields = by_id(plan["starts"][0]["fields"])
    assert list(fields) == ["OPENAI_API_KEY", "PORT", "DEBUG", "LEER"]
    assert fields["OPENAI_API_KEY"]["default"] is None and fields["PORT"]["default"] is None and "Beispiel: 3000" in fields["PORT"]["help"]
    assert any("postgres" in n for n in plan["notes"]) and any("bubblewrap" in n for n in plan["notes"])


@pytest.mark.parametrize("version,wanted,ok", [
    ("v24.1.0", ">=20", True), ("v24.1.0", "^22", False), ("v22.5.0", ">=20.9 <23 || ^24", True), ("v18.0.0", ">= 20", False), ("v22.4.0", "22.x", True), ("v22.4.0", "~22.3", False),
    ("v22.4.0", "*", True), ("v22.4.0", "18 - 22", True), ("v24.0.0", "18 - 22", False), ("v22.4.0", "<=22", True), ("v24.0.0", ">22", True), ("v22.9.0", ">22", False),
])
def test_node_versions(version, wanted, ok):
    assert toolchains.node_fits(version, wanted) == ok


def test_tool_choice():
    index = [{"version": "v25.0.0", "lts": False, "files": ["linux-arm64"]}, {"version": "v24.2.0", "lts": "X", "files": ["linux-arm64"]}, {"version": "v22.1.0", "lts": "Y", "files": ["linux-arm64"]}]
    assert toolchains.pick_node(index, "", "aarch64") == "v24.2.0" and toolchains.pick_node(index, "^22", "aarch64") == "v22.1.0" and toolchains.pick_node(index, ">=25", "aarch64") == "v25.0.0"
    with pytest.raises(UserError):
        toolchains.pick_node(index, "^30", "aarch64")
    listing = "v0.0.1-go1.9.2.linux-arm64\nv0.0.1-go1.26.5.linux-arm64\nv0.0.1-go1.27rc1.linux-arm64\nv0.0.1-go1.99.1.linux-amd64\n"
    assert toolchains.pick_go(listing, "1.24", "aarch64") == "go1.26.5"
    with pytest.raises(UserError):
        toolchains.pick_go(listing, "1.27", "aarch64")


ARTEX = b"""  version 0.7.2  \xc2\xb7  listening on 127.0.0.1:8787
2026/12/25 20:44:43 ERROR [config] enforce isolation failed err="agent isolation self-test failed: file tool identity 10001:10001 did not take effect (fsuid -1, fsgid -1)"
"""


@pytest.mark.parametrize("text,word,fix", [
    (ARTEX, "Selbstschutz", None), (b"bwrap: setting up uid map: Permission denied", "Selbstschutz", None),
    (b"ModuleNotFoundError: No module named 'yaml'", "yaml", ("pip", "PyYAML")), (b"No module named komisch\nModuleNotFoundError: No module named 'komisch.x'", "komisch", None),
    (b"FileNotFoundError: [Errno 2] No such file or directory: 'ffmpeg'", "ffmpeg", ("apt", "ffmpeg")), (b"x: error while loading shared libraries: libGL.so.1: cannot open", "libGL", ("apt", "libgl1")),
    (b"FileNotFoundError: [Errno 2] No such file or directory: 'config.yaml'", "config.yaml", None), (b"bash: jq: command not found", "jq", ("apt", "jq")),
    (b"dial tcp 127.0.0.1:5432: connect: connection refused", "PostgreSQL", None), (b"Error: listen EADDRINUSE: address already in use :::3000", "belegt", None),
    (b"KeyError: 'OPENAI_API_KEY'", "OPENAI_API_KEY", None), (b"docker: command not found", "Docker", None), (b"/lib/x: version `GLIBC_2.43' not found", "neueres Linux", None),
])
def test_explains_errors(text, word, fix):
    advice = diagnose.explain(text, 1)
    assert word in advice["title"]
    assert advice.get("fix") == (fix and {"kind": fix[0], "name": fix[1]})


@pytest.mark.parametrize("text", [b"", b"Traceback\nValueError: x", b"Fertig. 3 Dateien", b"404 page not found", b"using API_KEY from file\nboom"])
def test_does_not_invent_explanations(text):
    assert diagnose.explain(text, 1) is None


def test_analysis_never_leaves_project(tmp_path):
    (tmp_path / "geheim.txt").write_text("requests")
    root = project(tmp_path, {"main.py": ""})
    (root / "requirements.txt").symlink_to(tmp_path / "geheim.txt")
    assert check(root)["packages"] == []


# --- Installieren, starten, aktualisieren, entfernen --------------------------------------------------


def test_whole_life(client, parts, github, root, tmp_path, monkeypatch):
    url = github({"main.py": DEMO, "README.md": "x"})
    plan, run = install(client, parts, url)
    assert run.state == "done", bytes(run.data).decode()
    assert plan["source"] == url and plan["fields"] == []
    program = client.get("/api/programs/demo").json
    assert program["command"] == "python main.py" and len(program["fields"]) == 5
    assert client.job(client.post("/api/programs/inspect", url=url))["error"]["code"] == "installed"

    (root / "Bilder/a; touch x $(id).png").write_text("")
    missing = client.post("/api/programs/demo/start", values={}, extra="")
    assert missing.status_code == 400 and missing.json["field"] == "bild"
    values = {"bild": ["/Bilder/a; touch x $(id).png"], "--groesse": "7", "--art": "eckig", "--schnell": True, "--output": {"folder": "/Ergebnisse", "name": "neu.png"}}
    started = client.post("/api/programs/demo/start", values=values, extra="")
    run = wait(parts["runner"], started.json["id"])
    text = bytes(run.data).decode()
    assert run.state == "done" and "a; touch x $(id).png" in text and "'groesse': 7" in text and "'schnell': True" in text and "/Ergebnisse/neu.png" in text
    assert client.get("/api/programs/demo").json["values"]["--groesse"] == "7"
    assert run.summary()["files"] == 1
    assert client.job(client.post(f"/api/runs/{run.id}/save-files"))["result"][1] == 1
    assert (root / "Ergebnisse/demo/konfig.txt").read_text() == "meins"
    log = client.get("/api/logs/demo").json["logs"][0]
    assert "ARGS" in client.get(f"/api/logs/demo/{log['log']}").json["text"]

    # Aktualisieren: nichts Neues, dann Neues. Eigene Dateien und Eingaben bleiben.
    assert client.job(client.post("/api/programs/inspect", update="demo"))["result"] == {"current": True}
    github({"main.py": DEMO + "    print('NEU')\n"})
    plan = client.job(client.post("/api/programs/inspect", update="demo"))["result"]
    run = wait(parts["runner"], client.post("/api/programs/install", plan=plan["plan"], start=0, apt=[]).json["id"])
    assert run.state == "done"
    new = client.get("/api/programs/demo").json
    assert new["version"] != program["version"] and new["values"]["--groesse"] == "7"
    assert {p.name for p in (tmp_path / "programme/demo").iterdir()} == {program["version"], new["version"]}, "die alte Version bleibt für den Rückweg"
    assert (tmp_path / "programme/demo" / new["version"] / "code/konfig.txt").read_text() == "meins"

    # Zurück zur alten Version und wieder vor. Aufräumen lässt beide stehen.
    (tmp_path / "programme/demo" / new["version"] / "code/spaeter.txt").write_text("x")
    parts["programs"].clean_up()
    back = client.post("/api/programs/demo/back").json
    assert back["version"] == program["version"] and back["previous"]["version"] == new["version"] and back["values"]["--groesse"] == "7"
    assert (tmp_path / "programme/demo" / program["version"] / "code/spaeter.txt").exists()
    text = lambda: bytes(wait(parts["runner"], client.post("/api/programs/demo/start", values=values, extra="").json["id"]).data)  # noqa: E731
    assert b"NEU" not in text()
    monkeypatch.setattr(parts["programs"], "apt_update", lambda job: None)  # nicht wirklich ins Netz
    assert client.job(client.post("/api/updates"))["result"]["programs"] == [{"id": "demo", "name": "demo", "state": "new", "text": "neuer Stand auf GitHub", "version": program["version"]}]
    assert client.post("/api/programs/demo/back").json["version"] == new["version"] and b"NEU" in text()
    use = client.job(client.post("/api/storage"))["result"]
    assert use["programs"][0]["size"] > 0 < use["programs"][0]["previous"] and {f["name"] for f in use["folders"]} >= {"Bilder", "Downloads"}
    assert client.job(client.post("/api/storage/clean", what="previous"))["state"] == "error", "nur nach Nachfrage"
    assert client.job(client.post("/api/storage/clean", what="previous", confirm=True))["state"] == "done"
    assert [p.name for p in (tmp_path / "programme/demo").iterdir()] == [new["version"]]
    assert client.post("/api/programs/demo/back").json["code"] == "no_previous"

    assert client.post("/api/programs/demo/uninstall").status_code == 400
    assert client.job(client.post("/api/programs/demo/uninstall", confirm=True, keep=True))["state"] == "done"
    assert not (tmp_path / "programme/demo").exists()
    assert client.get("/api/programs/demo").status_code == 404


def test_only_small_files_before_ok(client, parts, github, tmp_path):
    url = github({"main.py": "print(open('daten/gross.bin').read())", "a b[1]*!.py": "", "daten/gross.bin": "INHALT"})
    plan = client.job(client.post("/api/programs/inspect", url=url))["result"]
    code = tmp_path / "programme/demo" / plan["version"] / "code"
    assert (code / "main.py").exists() and (code / "a b[1]*!.py").exists() and not (code / "daten").exists()
    run = wait(parts["runner"], client.post("/api/programs/install", plan=plan["plan"], start=0, apt=[]).json["id"])
    assert run.state == "done", bytes(run.data).decode()
    assert b"INHALT" in wait(parts["runner"], client.post("/api/programs/demo/start").json["id"]).data


def test_settings_as_environment(client, parts, github):
    install(client, parts, github({"main.py": "import os, sys; print(sys.argv[1:], [os.environ.get(k) for k in ('SCHLUESSEL', 'PORT', 'AN')])", ".env.example": "SCHLUESSEL=your-key\nPORT=3000\n"}))
    fields = [*client.get("/api/programs/demo").json["fields"], {"label": "An", "flag": "AN", "type": "switch"}]
    assert client.http.put("/api/programs/demo", json={"fields": fields}, headers=client.headers).status_code == 200
    run = client.post("/api/programs/demo/start", values={"SCHLUESSEL": "-ge; $(heim)", "AN": True}).json
    assert b"[] ['-ge; $(heim)', None, '1']" in wait(parts["runner"], run["id"]).data
    for name in ("PATH", "LD_PRELOAD", "TABDESK_RUN"):
        assert client.http.put("/api/programs/demo", json={"fields": [{"label": "x", "flag": name, "type": "text"}]}, headers=client.headers).status_code == 400


def test_advice_and_fix(client, parts, github, monkeypatch):
    install(client, parts, github({"main.py": "import sys; print(\"ModuleNotFoundError: No module named 'yaml'\"); sys.exit(1)"}))
    run = wait(parts["runner"], client.post("/api/programs/demo/start").json["id"])
    assert run.summary()["advice"]["fix"] == {"kind": "pip", "name": "PyYAML"}
    monkeypatch.setattr(parts["programs"], "_pip", lambda venv: ["echo", "PIP"])
    fixed = wait(parts["runner"], client.post(f"/api/runs/{run.id}/fix", name="boese").json["id"])
    assert fixed.state == "done" and b"PIP -- PyYAML" in fixed.data and fixed.summary()["installed"] == "demo"
    assert client.get("/api/programs/demo").json["added"] == [{"kind": "pip", "name": "PyYAML"}]
    assert client.post(f"/api/runs/{fixed.id}/fix").status_code == 400


def test_failed_install_leaves_nothing(client, parts, github, tmp_path):
    url = github({"main.py": "", "requirements.txt": "./gibt-es-nicht\n"})
    _, run = install(client, parts, url)
    assert run.state == "error"
    assert client.get("/api/programs").json["programs"] == []
    assert not (tmp_path / "programme/demo").exists()


def test_failed_update_keeps_old(client, parts, github, tmp_path):
    install(client, parts, github({"main.py": "print('ALT')"}))
    github({"requirements.txt": "./gibt-es-nicht\n"})
    plan = client.job(client.post("/api/programs/inspect", update="demo"))["result"]
    run = wait(parts["runner"], client.post("/api/programs/install", plan=plan["plan"], start=0, apt=[]).json["id"])
    assert run.state == "error"
    run = wait(parts["runner"], client.post("/api/programs/demo/start").json["id"])
    assert b"ALT" in run.data


def test_discard_and_clean_up(client, parts, github, tmp_path):
    plan = client.job(client.post("/api/programs/inspect", url=github({"main.py": ""})))["result"]
    folder = tmp_path / "programme/demo"
    parts["programs"].clean_up()
    assert folder.exists()
    assert client.post("/api/programs/discard", plan=plan["plan"]).status_code == 200
    assert not folder.exists()
    (folder / "v-00000000/code").mkdir(parents=True)
    parts["programs"].clean_up()
    assert not folder.exists()


def test_version_from_git_tags(client, parts, github, tmp_path):
    github({"main.py": "", "setup.cfg": "[metadata]\nversion = setuptools_scm"})
    source = tmp_path / "github/ich/demo"
    for tag in ("v1.9.0", "v1.10.0", "v2.0.0rc1", "unsinn"):
        subprocess.run(["git", "-C", str(source), "tag", tag], check=True)
    url = github({"b.py": ""})
    plan = client.job(client.post("/api/programs/inspect", url=url))["result"]
    code = tmp_path / "programme/demo" / plan["version"] / "code"
    assert subprocess.check_output(["git", "-C", str(code), "tag"], text=True).split() == ["v1.10.0"]


def test_missing_repo(client, github):
    job = client.job(client.post("/api/programs/inspect", url="https://github.com/ich/fehlt"))
    assert job["state"] == "error" and "gibt es nicht" in job["error"]["error"]


def test_binary_release(client, parts, github, tmp_path, monkeypatch, platform):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        archive.add(shutil.which("true"), "demo-1/demo")
    machine = platform.arch()
    release = {"tag_name": "v1", "assets": [{"name": f"demo-linux-{machine}.tar.gz", "browser_download_url": "https://x/y", "size": 1, "digest": "sha256:falsch"}]}
    parts["programs"].fetch = lambda url: release if url.endswith("latest") else None
    monkeypatch.setattr(web, "open_url", lambda url, *a: io.BufferedReader(io.BytesIO(buffer.getvalue())))
    url = github({"go.mod": ""})
    assert install(client, parts, url)[1].state == "error"
    release["assets"][0]["digest"] = ""
    _, run = install(client, parts, url)
    assert run.state == "done", bytes(run.data).decode()
    assert client.get("/api/programs/demo").json["binary"] == "demo-1/demo"
    assert wait(parts["runner"], client.post("/api/programs/demo/start").json["id"]).state == "done"


def test_program_from_deb_menu_entry(client, parts, github, monkeypatch, platform):
    from tabdesk.programs import _menu_programs
    menu = '[Desktop Entry]\nName=Demo\nExec="/opt/Mein Demo/demo" %U\n[Desktop Action x]\nExec=falsch\n[Desktop Entry]\nExec=htop\nTerminal=true\n'
    assert _menu_programs(menu) == ["/opt/Mein Demo/demo"]
    listing = "/opt/Mein Demo/demo\n/opt/Mein Demo/chrome-sandbox\n/usr/share/applications/demo.desktop\n"
    programs, run = parts["programs"], Run("x", "install", [])
    monkeypatch.setattr(parts["runner"], "write", lambda *args: None)
    monkeypatch.setattr(platform, "run_debian", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, listing if argv[0] == "dpkg" else menu, ""))
    (platform.programs_dir() / "demo/v-1/code").mkdir(parents=True)
    plan = {"id": "demo", "version": "v-1", "repo": "Demo", "gui": "", "install": {"package": "demo"}, "start": 0, "starts": [{"fields": []}]}
    programs._find_apt_program(plan, run)
    assert plan["binary"] == "/opt/Mein Demo/demo" and plan["gui"] == "Linux"


def test_appimage_is_unpacked(client, parts, github, monkeypatch, platform):
    script = b"""#!/bin/sh
test "$1" = --appimage-extract && mkdir squashfs-root && printf '#!/bin/sh\necho GESTARTET\n' > squashfs-root/AppRun && chmod 755 squashfs-root/AppRun
"""
    release = {"tag_name": "v1", "assets": [{"name": f"Demo-{platform.arch()}.AppImage", "browser_download_url": "https://x/y", "size": 1}]}
    parts["programs"].fetch = lambda url: release if url.endswith("latest") else None
    monkeypatch.setattr(web, "open_url", lambda url, *a: io.BufferedReader(io.BytesIO(script)))
    _, run = install(client, parts, github({"package.json": '{"devDependencies": {"electron": "1"}}'}))
    assert run.state == "done", bytes(run.data).decode()
    assert client.get("/api/programs/demo").json["gui"] == "Electron"
    client.http.put("/api/programs/demo", json={"gui": False}, headers=client.headers)
    assert b"GESTARTET" in wait(parts["runner"], client.post("/api/programs/demo/start").json["id"]).data


def test_edit_form_and_command(client, parts, github):
    install(client, parts, github({"main.py": "import sys; print('ARGS', sys.argv[1:])"}))
    fields = [{"label": "Text", "type": "text"}, {"label": "Tempo", "flag": "--tempo", "type": "choice", "choices": ["1", "2"]}, {"label": "Neg", "flag": "--neg", "type": "number"}]
    response = client.http.put("/api/programs/demo", json={"fields": fields, "name": "Mein Demo"}, headers=client.headers)
    assert response.status_code == 200, response.json
    run = client.post("/api/programs/demo/start", values={"Text": "-x y", "--tempo": "2", "--neg": "-1,5"}, extra="--mehr 'a b'").json
    text = bytes(wait(parts["runner"], run["id"]).data).decode()
    assert "['--mehr', 'a b', '--tempo', '2', '--neg=-1.5', '--', '-x y']" in text
    for bad in ({"fields": [{"label": "x", "flag": "--a b", "type": "text"}]}, {"fields": [{"label": "x", "type": "switch"}]}, {"command": "'"}, {"command": ""}, {"name": "a/b"}):
        assert client.http.put("/api/programs/demo", json=bad, headers=client.headers).status_code == 400
    client.http.put("/api/programs/demo", json={"command": "python main.py fest", "fields": []}, headers=client.headers)
    run = client.post("/api/programs/demo/start").json
    assert b"['fest']" in wait(parts["runner"], run["id"]).data


def test_paths_outside_are_refused(client, parts, github):
    install(client, parts, github({"main.py": DEMO}))
    for path in ("/../../etc/passwd", "/etc/passwd", "etc/passwd", "/Bilder"):
        assert client.post("/api/programs/demo/start", values={"bild": [path]}).status_code >= 400
    for pid in ("..", "%2e%2e", "Demo", "a/b"):
        assert client.get(f"/api/programs/{pid}").status_code == 404
    assert client.get("/api/logs/demo/..%2f..%2ftoken").status_code == 404


def test_suitable_programs(client, parts, github):
    install(client, parts, github({"main.py": DEMO}))
    assert client.get("/api/suitable", name="x.JPG").json["programs"][0]["field"] == "bild"
    assert client.get("/api/suitable", name="x.mp3").json["programs"] == []


def test_gui_programs_need_the_desktop(client, parts, github, platform, monkeypatch):
    monkeypatch.setattr(platform, "has_x11_server", lambda: False)
    install(client, parts, github({"main.py": "import tkinter"}))
    assert client.post("/api/programs/demo/start").json["code"] == "desktop_setup"
    client.http.put("/api/programs/demo", json={"gui": False}, headers=client.headers)
    assert client.post("/api/programs/demo/start").status_code == 200


# --- Ausführen ------------------------------------------------------------------------------------------


@pytest.fixture
def runner(tmp_path):
    runner = Runner(tmp_path / "logs", 8765)
    yield runner
    runner.stop_all()


def shell(runner, script, **kw):
    return runner.start(Run("Test", kw.pop("kind", "program"), [Step("x", ["bash", "-c", script])], **kw))


def until(condition, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.05)
    return False


def test_input_size_and_exit_code(runner):
    run = shell(runner, 'read -p "Pfad? " x; echo "=$x="; stty size; exit 3')
    assert until(lambda: b"Pfad?" in run.data)
    runner.resize(run.id, 33, 99)
    runner.send(run.id, "/TabDesk/ä b.txt\r")
    assert run.done.wait(5)
    assert "=/TabDesk/ä b.txt=" in bytes(run.data).decode() and b"33 99" in run.data
    assert run.state == "error" and run.code == 3
    with pytest.raises(UserError):
        runner.send(run.id, "x")


def test_stop_kills_whole_tree(runner):
    # Ignoriert SIGTERM, löst sich ab und löscht seine Umgebung.
    run = shell(runner, "trap '' TERM; (setsid sleep 301 &) ; env -i sleep 302 & sleep 303")
    assert until(lambda: len(procs.by_run().get(run.id, [])) >= 3)
    pids = [p.pid for p in procs.by_run()[run.id]]
    runner.stop(run.id, wait=True)
    assert run.state == "stopped" and not any(psutil.pid_exists(p) and psutil.Process(p).status() != "zombie" for p in pids)


def test_stop_right_after_start(runner):
    runs = [shell(runner, "sleep 306") for _ in range(5)]
    for run in runs:
        runner.stop(run.id)
    assert all(run.done.wait(10) for run in runs) and {r.state for r in runs} == {"stopped"}
    assert not any(run.id in procs.by_run() for run in runs)


def test_background_children_end_with_program(runner):
    run = shell(runner, "setsid sleep 304 & echo fertig")
    assert run.done.wait(10) and not procs.by_run().get(run.id)


def test_usage(runner):
    run = shell(runner, "while :; do :; done")
    assert until(lambda: run.id in procs.by_run())
    runner.meter.sample()
    time.sleep(1.6)
    usage = runner.meter.sample()[run.id]
    assert usage["ram"] > 0 and usage["cpu"] > 5


def test_unreadable_values_are_none(monkeypatch):
    def denied(*args, **kw):
        raise PermissionError
    monkeypatch.setattr(psutil, "virtual_memory", denied)
    monkeypatch.setattr("builtins.open", denied)
    assert procs.system() == {"ram": None, "cpu": None}


def test_poll(runner):
    run = shell(runner, "echo eins; sleep 0.4; echo zwei; sleep 30")
    assert until(lambda: b"eins" in run.data)
    first = runner.poll({run.id: 0}, None)
    offset = first["out"][run.id]["to"]
    begin = time.monotonic()
    second = runner.poll({run.id: offset}, first["rev"])
    assert second["out"][run.id]["from"] == offset and time.monotonic() - begin < 3
    assert runner.poll({"weg": 0}, second["rev"])["gone"] == ["weg"]
    assert runner.poll({run.id: run.total}, runner.rev, timeout=0.1)["out"] == {}


@pytest.mark.parametrize("text,url", [
    ("listening on 127.0.0.1:8787", "http://127.0.0.1:8787/"), ("Server started on port 3000", "http://127.0.0.1:3000/"), ("Listening on :8080", "http://127.0.0.1:8080/"),
    ("started 12:30:4567", None), ("running 5000 tests", None), ("listening on 127.0.0.1:80", None), ("listening on 127.0.0.1:8765", None),
])
def test_server_address_without_http(runner, text, url):
    run = shell(runner, f"echo '{text}'")
    assert run.done.wait(10) and run.url == url


def test_web_address_and_log_limits(runner, monkeypatch):
    monkeypatch.setattr("tabdesk.runner.MAX_LOG", 5000)
    run = shell(runner, "echo 'Running on http://0.0.0.0:7860/ (Press)'; head -c 2000000 /dev/zero | tr '\\0' x")
    assert run.done.wait(20) and run.url == "http://127.0.0.1:7860/"
    assert len(run.data) <= 700_000 and run.total >= 2_000_000
    assert run.logfile.stat().st_size < 6000
    own = shell(runner, "echo 'http://127.0.0.1:8765/ x'")
    assert own.done.wait(5) and own.url is None


def test_restart_and_recover(runner):
    def again():
        return shell(runner, "sleep 305", program="p", again=again)
    run = again()
    new = runner.restart(run.id)
    assert run.state == "stopped" and new.state == "running"
    assert until(lambda: new.id in procs.by_run())
    # Neuer Server nach einem Absturz räumt auf.
    after = Runner(runner.logs)
    after.recover()
    assert not procs.by_run().get(new.id)
    assert after.list_logs("p")[0]["state"] == "lost" or new.done.wait(5)


# --- Downloads -------------------------------------------------------------------------------------------


class Response(io.BytesIO):
    def __init__(self, data, url="https://x.de/a.pdf", **headers):
        super().__init__(data)
        from email.message import Message
        self.url, self.headers = url, Message()
        for key, value in headers.items():
            self.headers[key.replace("_", "-")] = value


def test_download(client, root, monkeypatch):
    answer = {}
    monkeypatch.setattr(web, "open_url", lambda url, *a: answer["r"])
    answer["r"] = Response(b"abc", Content_Length="3", Content_Type="application/pdf", Content_Disposition="attachment; filename*=UTF-8''..%2F%C3%BCber.pdf")
    job = client.job(client.post("/api/downloads", url="https://x.de/a"))
    assert job["result"] == "/Downloads/über.pdf" and (root / "Downloads/über.pdf").read_bytes() == b"abc"
    assert client.get("/api/downloads").json["jobs"][0]["title"] == "über.pdf"
    answer["r"] = Response(b"abc", Content_Length="30")
    assert "unterbrochen" in client.job(client.post("/api/downloads", url="x.de/a.pdf"))["error"]["error"]
    answer["r"] = Response(b"<html>", url="https://x.de/seite", Content_Type="text/html")
    assert "Webseite" in client.job(client.post("/api/downloads", url="x.de/seite"))["error"]["error"]
    assert sorted(p.name for p in (root / "Downloads").iterdir()) == ["über.pdf"]


def test_download_names_lose_folders(monkeypatch):
    monkeypatch.setattr("email.message.Message.get_filename", lambda self: "../../.bashrc/..\\x:y.pdf")
    assert web.file_name("https://x.de/a", "attachment", "") == "x_y.pdf"


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://x.de/a", "", "javascript:alert(1)", "https://", "https://x.de/\nb"])
def test_bad_download_links(client, url):
    assert client.post("/api/downloads", url=url).json["code"] == "bad_url"


def test_github_links(client):
    assert client.post("/api/downloads", url="https://github.com/a/b").json["code"] == "repo"
    assert web.check_url("https://github.com/a/b/blob/main/x.pdf") == "https://github.com/a/b/raw/main/x.pdf"


def test_program_may_close_its_terminal_before_it_ends(parts):
    """rm und andere schließen kurz vor dem Ende alle Ausgaben. Das darf nicht als Abbruch zählen."""
    code = "import os, time\nfor n in (0, 1, 2): os.close(n)\ntime.sleep(0.3)"
    run = parts["runner"].start(Run("x", "install", [Step("a", [sys.executable, "-c", code]), Step("b", ["true"])]))
    assert run.done.wait(10) and (run.state, run.code) == ("done", 0)
