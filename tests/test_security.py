import re
import os
import stat
import time

import pytest

from tabdesk.config import WEB_DIR
from tabdesk.security import CODE_LIFETIME

HOST = {"Host": "127.0.0.1:8765"}


def test_every_api_route_needs_the_token(app):
    http = app.test_client()
    routes = [r for r in app.url_map.iter_rules() if r.rule.startswith("/api/") and r.rule not in ("/api/ping", "/api/login")]
    assert len(routes) > 15
    for rule in routes:
        method = next(iter(rule.methods - {"HEAD", "OPTIONS"}))
        url = rule.rule.replace("<job_id>", "x")
        for auth in ({}, {"Authorization": "Bearer falsch"}, {"Authorization": "Bearer ä"}):
            assert http.open(url, method=method, headers={**HOST, **auth}).status_code == 401, url


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1:1", "evil.example:8765", "127.0.0.1"])
def test_foreign_host_names_are_refused(app, parts, host):
    headers = {"Host": host, "Authorization": f"Bearer {parts['auth'].token}"}
    assert app.test_client().get("/api/files", headers=headers).status_code == 403
    assert app.test_client().get("/", headers=headers).status_code == 403


def test_token_file_is_private(parts):
    auth = parts["auth"]
    assert stat.S_IMODE(os.stat(auth.token_file).st_mode) == 0o600
    assert len(auth.token) >= 40


def test_start_code_works_once_and_expires(app, parts, monkeypatch):
    http, auth = app.test_client(), parts["auth"]
    code = auth.new_code()
    answer = http.post("/api/login", json={"code": code}, headers=HOST)
    assert answer.json["token"] == auth.token
    assert http.post("/api/login", json={"code": code}, headers=HOST).status_code == 401
    old = auth.new_code()
    now = time.time()
    monkeypatch.setattr("tabdesk.security.time.time", lambda: now + CODE_LIFETIME + 5)
    assert http.post("/api/login", json={"code": old}, headers=HOST).status_code == 401
    for bad in ("", "x", None, 5, ["a"], "../token"):
        assert http.post("/api/login", json={"code": bad}, headers=HOST).status_code == 401


def test_media_links_are_bound_to_one_file(app, client, root):
    (root / "Bilder/a.txt").write_text("A")
    (root / "Bilder/b.txt").write_text("B")
    a, b = sorted(client.get("/api/files", path="/Bilder").json["entries"], key=lambda e: e["name"])
    http = app.test_client()
    assert http.get(a["raw"], headers=HOST).data == b"A"
    assert http.get(a["raw"].replace("a.txt", "b.txt"), headers=HOST).status_code == 403
    assert http.get("/media/raw?path=/Bilder/a.txt", headers=HOST).status_code == 403
    assert http.get(a["raw"].replace("e=1", "e=2"), headers=HOST).status_code == 403


def test_media_links_expire(app, client, root, monkeypatch):
    (root / "x.txt").write_text("A")
    link = next(e for e in client.get("/api/files", path="/").json["entries"] if e["name"] == "x.txt")["raw"]
    now = time.time()
    monkeypatch.setattr("tabdesk.security.time.time", lambda: now + 14 * 3600)
    assert app.test_client().get(link, headers=HOST).status_code == 403


def test_user_files_cannot_run_scripts(app, client, root):
    (root / "böse.html").write_text("<script>alert(1)</script>")
    (root / "böse.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'><script>1</script></svg>")
    for entry in client.get("/api/files", path="/").json["entries"]:
        if entry["dir"]:
            continue
        response = app.test_client().get(entry["raw"], headers=HOST)
        assert response.headers["Content-Security-Policy"].startswith("sandbox")
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert "html" not in response.content_type


def test_web_folder_does_not_leak_files(app):
    http = app.test_client()
    assert http.get("/", headers=HOST).status_code == 200
    for path in ("/../tabdesk/api.py", "/%2e%2e/tabdesk/api.py", "/js/../../README.md", "/..%2f..%2fetc/passwd"):
        assert http.get(path, headers=HOST).status_code in (403, 404), path


def test_interface_is_self_contained():
    """Offline: Die Oberfläche lädt nichts aus dem Internet."""
    for file in [WEB_DIR / "index.html", *WEB_DIR.glob("js/*.js"), *WEB_DIR.glob("css/*.css")]:
        text = file.read_text("utf-8").replace("http://127.0.0.1:8765", "")
        assert not re.search(r"""(?:src|href|from|import|fetch|open)\W{1,3}https?://|url\(["']?https?:""", text), file


def test_service_worker_lists_all_modules():
    text = (WEB_DIR / "sw.js").read_text("utf-8")
    for file in WEB_DIR.glob("js/*.js"):
        assert f"'{file.stem}'" in text, file.name
