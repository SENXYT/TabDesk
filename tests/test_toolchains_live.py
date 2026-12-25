"""Baut kleine eigene Programme mit den echten Werkzeugen. Braucht Internet, läuft nur mit TABDESK_LIVE=1."""

import json
import os

import pytest

from test_programs import github, install, platform, wait  # noqa: F401
from tabdesk import web

pytestmark = pytest.mark.skipif(not os.environ.get("TABDESK_LIVE"), reason="lädt mehrere hundert MB")

SAMPLES = {
    "go": {"go.mod": "module example.com/demo\n\ngo 1.24\n", "main.go": 'package main\n\nimport "fmt"\n\nfunc main() { fmt.Println("HALLO") }\n'},
    "rust": {"Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n', "src/main.rs": 'fn main() { println!("HALLO"); }\n'},
    "npm": {"package.json": json.dumps({"name": "demo", "version": "1.0.0", "bin": "cli.js", "engines": {"node": "^22"}, "dependencies": {"ms": "2.1.3"}, "scripts": {"build": "node -e 1"}}), "cli.js": 'require("ms"); console.log("HALLO", process.version)\n'},
    "pnpm": {"package.json": json.dumps({"name": "demo", "version": "1.0.0", "scripts": {"start": "node s.js"}, "packageManager": "pnpm@10.12.1", "dependencies": {"ms": "2.1.3"}}), "s.js": 'require("ms"); console.log("HALLO")\n'},
    "yarn": {"package.json": json.dumps({"name": "demo", "version": "1.0.0", "scripts": {"start": "node s.js"}, "dependencies": {"ms": "2.1.3"}}), "yarn.lock": "", "s.js": 'require("ms"); console.log("HALLO")\n'},
    "python": {"pyproject.toml": '[project]\nname="demo"\nversion="1"\nrequires-python="<3.13"\n[project.scripts]\ndemo="demo:main"\n', "demo.py": "import sys\ndef main(): print('HALLO', sys.version)\n"},
}


@pytest.mark.parametrize("kind", SAMPLES)
def test_builds_and_runs(client, parts, github, tmp_path, kind):  # noqa: F811
    url = github(SAMPLES[kind])
    parts["programs"].fetch = lambda u: web.fetch_json(u) if "api.github.com" not in u else 404
    plan, run = install(client, parts, url)
    assert run.state == "done", bytes(run.data)[-3000:].decode()
    assert plan["blockers"] == []
    done = wait(parts["runner"], client.post("/api/programs/demo/start").json["id"])
    assert done.state == "done" and b"HALLO" in done.data, bytes(done.data).decode()
    tools = tmp_path / "programme/.werkzeuge"
    assert any(tools.iterdir())
    assert client.job(client.post("/api/programs/demo/uninstall", confirm=True, keep=False))["state"] == "done"
    assert not list(tools.iterdir())
