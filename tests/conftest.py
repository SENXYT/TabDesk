import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tabdesk.api import create_app  # noqa: E402
from tabdesk.platforms import LinuxPlatform  # noqa: E402

PORT = 8765


@pytest.fixture
def platform(tmp_path, monkeypatch):
    monkeypatch.setenv("TABDESK_FILES", str(tmp_path / "TabDesk"))
    monkeypatch.setenv("TABDESK_STATE", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    return LinuxPlatform()


@pytest.fixture
def app(platform):
    return create_app(platform, PORT)


@pytest.fixture
def parts(app):
    return app.extensions["tabdesk"]


@pytest.fixture
def root(parts):
    return parts["store"].root


class Client:
    """Angemeldeter Testclient mit kurzen Hilfen."""

    def __init__(self, app, token):
        self.http = app.test_client()
        self.headers = {"Host": f"127.0.0.1:{PORT}", "Authorization": f"Bearer {token}"}

    def get(self, path, /, **params):
        return self.http.get(path, query_string=params, headers=self.headers)

    def post(self, path, /, **body):
        return self.http.post(path, json=body, headers=self.headers)

    def job(self, response, patience=500):
        import time

        assert response.status_code == 200, response.json
        job = response.json
        for _ in range(patience):
            if job["state"] != "running":
                return job
            time.sleep(0.01)
            job = self.get(f"/api/jobs/{job['id']}").json
        raise AssertionError("Aufgabe wurde nicht fertig")


@pytest.fixture
def client(app, parts):
    return Client(app, parts["auth"].token)
