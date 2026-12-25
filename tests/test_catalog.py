"""Programmkatalog mit nachgebauten apt-Befehlen. TABDESK_LIVE=1 installiert zusätzlich ein echtes Paket."""

import os
import re
import shutil
import subprocess

import pytest

from direct import DirectPlatform
from tabdesk import catalog
from tabdesk.programs import _menu_fields

PACKAGES = {
    "geany": ("2.0-1", "Description: Fast and lightweight IDE\nSection: devel\nDepends: libc6, libgtk-3-0t64 (>= 3)"),
    "geany-plugins": ("2.0-1", "Description: Plugins for geany\nSection: devel"),
    "libreoffice": ("4:25", "Description: office suite\nSection: metapackages\nDepends: libreoffice-core"),
    "vlc": ("3", "Description: player\nSection: video"),
    "htop": ("3.3", "Description: interactive processes viewer\nSection: utils\nDepends: libc6"),
    "libfoo1": ("1", "Description: geany library\nSection: libs"),
    **{f"werkzeug{i}": ("1", "Description: Tool\nSection: utils") for i in range(20)},
}


@pytest.fixture
def platform(tmp_path, monkeypatch):
    monkeypatch.setenv("TABDESK_FILES", str(tmp_path / "TabDesk"))
    monkeypatch.setenv("TABDESK_STATE", str(tmp_path / "state"))
    return DirectPlatform(tmp_path)


@pytest.fixture
def debian(tmp_path, monkeypatch):
    """Kleines Debian aus Shell-Skripten."""
    folder = tmp_path / "bin"
    folder.mkdir()
    records = "\n\n".join(f"Package: {n}\nVersion: {v}\nSize: 1000\nInstalled-Size: 50\n{rest}" for n, (v, rest) in PACKAGES.items()) + "\n\n"
    (tmp_path / "alle").write_text(records)
    (tmp_path / "suche").write_text("".join(f"{n} - {'Kleine Entwicklungsumgebung' if n == 'geany' else 'Text'}\n" for n in PACKAGES))
    for n, (v, rest) in PACKAGES.items():
        (tmp_path / f"p-{n}").write_text(f"Package: {n}\nVersion: {v}\nHomepage: https://x\n{rest}\n")
    menu = tmp_path / "geany.desktop"
    menu.write_text("[Desktop Entry]\nExec=geany %F\nMimeType=text/plain;text/x-python;\n")
    scripts = {
        "apt-cache": f'case "$*" in *dumpavail*) cat {tmp_path}/alle;; *search*) cat {tmp_path}/suche;; *) for a; do :; done; cat {tmp_path}/p-$a 2>/dev/null;; esac',
        "apt-get": f'echo "$*" >> {tmp_path}/apt.log; case "$*" in *assume-no*) echo "0 upgraded, 7 newly installed, 0 to remove"; echo "Need to get 9,433 kB of archives."; echo "After this operation, 38.9 MB of additional disk space will be used.";;'
                   f' *-s*upgrade*) cat {tmp_path}/neu 2>/dev/null;; *install*) touch {tmp_path}/da;; *remove*) rm -f {tmp_path}/da;; esac; true',
        "dpkg": 'printf "/usr/bin/geany\\n/usr/share/applications/geany.desktop\\n"',
        "dpkg-query": f'test -e {tmp_path}/da && printf "installed 2.0-1"',
        "cat": f'case "$*" in "-- /usr/share"*) exec /bin/cat {menu};; esac; exec /bin/cat "$@"',
    }
    for name, text in scripts.items():
        (folder / name).write_text(f"#!/bin/sh\n{text}\n")
        (folder / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    return tmp_path


def test_catalog_install_update_remove(client, parts, debian):
    assert client.get("/api/catalog").json == {"age": None, "results": [], "groups": []}
    assert client.job(client.post("/api/catalog/refresh"))["result"] == len(PACKAGES) - 2, "ohne Bibliotheken und Zusätze"
    data = client.get("/api/catalog").json
    names = [p["name"] for g in data["groups"] for p in g["programs"]]
    assert names == ["LibreOffice", "Geany"] and data["age"] < 60
    found = client.get("/api/catalog", q="ENTWICKLUNGSUMGEBUNG").json["results"]
    assert [p["package"] for p in found] == ["geany"] and found[0]["window"] and not found[0]["installed"]
    assert client.get("/api/catalog", q="htop' or 1=1 --").json["results"] == []

    plan = client.job(client.post("/api/programs/inspect", debian="geany"))["result"]
    assert plan["packages"][0]["size"] == 9_433_000 and "6 weiteren" in plan["packages"][0]["note"] and "38,9 MB" in plan["packages"][0]["note"]
    run = parts["runner"].get(client.post("/api/programs/install", plan=plan["plan"], start=0, apt=[]).json["id"])
    assert run.done.wait(20) and run.state == "done", bytes(run.data).decode()
    program = client.get("/api/programs/geany").json
    assert program["gui"] and program["binary"] == "/usr/bin/geany" and program["name"] == "Geany" and program["apt_package"] == "geany"
    assert program["fields"][0]["type"] == "files" and {"txt", "py"} <= set(program["fields"][0]["accept"])
    assert [p["id"] for p in client.get("/api/suitable", name="a.py").json["programs"]] == ["geany"]
    assert client.get("/api/catalog", q="geany").json["results"][0]["installed"] == "geany"
    assert client.job(client.post("/api/programs/inspect", debian="geany"))["error"]["code"] == "installed"

    assert client.job(client.post("/api/programs/inspect", update="geany"))["result"] == {"current": True}
    assert client.job(client.post("/api/updates"))["result"]["programs"][0]["state"] == "ok"
    (debian / "neu").write_text("Inst geany [2.0-1] (2.1-1 Debian:13/stable [arm64])\nInst libfoo1 [1] (2 Debian:13/stable [arm64])\nConf geany (2.1-1)\n")
    result = client.job(client.post("/api/updates"))["result"]
    assert result["debian"] == 2 and result["programs"][0]["text"] == "Version 2.1-1" and client.get("/api/updates").json["job"]["result"] == result
    run = parts["runner"].get(client.post("/api/updates/debian").json["id"])
    assert run.done.wait(20) and run.state == "done" and not client.get("/api/programs/geany").json.get("previous")

    assert client.job(client.post("/api/programs/geany/uninstall", confirm=True))["state"] == "done"
    assert "remove -y --autoremove geany" in (debian / "apt.log").read_text()


def test_catalog_warns_and_rejects(client, debian):
    plan = client.job(client.post("/api/programs/inspect", debian="vlc"))["result"]
    assert "mpv" in plan["blockers"][0]
    for bad in ("fehlt", "-o=x", "a b", None, 5):
        assert client.job(client.post("/api/programs/inspect", debian=bad))["state"] == "error", bad


def test_menu_fields_only_for_own_entry():
    entry = "[Desktop Entry]\nExec=/usr/bin/bild %f\nMimeType=image/png;\n[Desktop Entry]\nExec=andere %U\n"
    assert _menu_fields(entry, "bild")[0]["type"] == "file" and _menu_fields(entry, "bild")[0]["accept"] == ["png"]
    assert _menu_fields(entry, "andere")[0]["type"] == "files" and _menu_fields(entry, "nichts") == []


def test_catalog_entries_are_consistent():
    every = [p for group in catalog.CHOICE.values() for p, _, _ in group]
    assert len(every) == len(set(every)) and all(re.fullmatch(r"[a-z0-9][a-z0-9+.-]+", p) for p in every)
    assert set(catalog.EXTRA) | set(catalog.FIELDS) | set(catalog.COMMAND) <= set(every)


@pytest.mark.skipif(not os.environ.get("TABDESK_LIVE") or not shutil.which("apt-get"), reason="nur mit TABDESK_LIVE=1")
@pytest.mark.parametrize("package", ["gnome-mines", "ncdu"])
def test_real_package(client, parts, package):
    if subprocess.run(["dpkg-query", "-W", package], capture_output=True).returncode == 0:
        pytest.skip("schon auf diesem Rechner")
    assert client.job(client.post("/api/catalog/refresh"), 6000)["state"] == "done"
    assert client.get("/api/catalog", q=package).json["results"][0]["package"] == package
    plan = client.job(client.post("/api/programs/inspect", debian=package), 6000)["result"]
    run = parts["runner"].get(client.post("/api/programs/install", plan=plan["plan"], start=0, apt=[]).json["id"])
    assert run.done.wait(200) and run.state == "done", bytes(run.data[-3000:]).decode()
    assert bool(client.get(f"/api/programs/{package}").json["gui"]) == (package == "gnome-mines")
    assert client.job(client.post(f"/api/programs/{package}/uninstall", confirm=True), 6000)["state"] == "done"
