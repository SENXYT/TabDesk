"""HTTP-Schnittstelle. Die Oberfläche in web/ benutzt ausschließlich diese Adressen."""

from __future__ import annotations

import logging
import shutil
import threading
from pathlib import Path
from urllib.parse import urlencode

from flask import Flask, Response, jsonify, request, send_file, send_from_directory
from werkzeug.exceptions import HTTPException

from . import __version__, archives, config, thumbs
from .errors import NotFound, UserError, from_os_error
from .files import FileStore
from .jobs import Jobs
from .platforms import Platform
from .platforms.base import GUEST_FILES
from .security import Auth
from .trash import Trash

log = logging.getLogger("tabdesk")

# Termux hat keine /etc/mime.types, deshalb eine eigene Liste.
WEB_TYPES = {
    ".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".mjs": "text/javascript",
    ".json": "application/json", ".webmanifest": "application/manifest+json", ".png": "image/png",
    ".svg": "image/svg+xml", ".wasm": "application/wasm",
}
MEDIA_TYPES = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp",
    "bmp": "image/bmp", "avif": "image/avif", "ico": "image/x-icon", "svg": "image/svg+xml", "pdf": "application/pdf",
    "mp4": "video/mp4", "m4v": "video/mp4", "webm": "video/webm", "mkv": "video/x-matroska", "mov": "video/mp4",
    "3gp": "video/3gpp", "mp3": "audio/mpeg", "m4a": "audio/mp4", "aac": "audio/aac", "ogg": "audio/ogg",
    "opus": "audio/ogg", "wav": "audio/wav", "flac": "audio/flac",
}
CSP = ("default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline'; "
       "script-src 'self' 'wasm-unsafe-eval'; worker-src 'self' blob:; font-src 'self' data: blob:; "
       "object-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")


def create_app(platform: Platform, port: int = config.DEFAULT_PORT, on_shutdown=None) -> Flask:
    storage_error: UserError | None = None
    try:
        root, state = config.prepare(platform)
    except OSError as exc:
        # Ohne Speicherzugriff trotzdem starten: Die Oberfläche erklärt dann, was zu tun ist.
        root, state = platform.files_root(), platform.state_dir()
        storage_error = from_os_error(exc)

    app = Flask("tabdesk", static_folder=None)
    auth = Auth(state)
    store = FileStore(root)
    trash = Trash(store)
    jobs = Jobs()
    settings = config.Settings(state / "settings.json")
    cache = state / "vorschau"
    app.extensions["tabdesk"] = {"auth": auth, "store": store, "trash": trash, "jobs": jobs, "settings": settings}

    def housekeeping() -> None:
        try:
            store.clean_temp()
            thumbs.trim(cache)
        except Exception:
            log.exception("Aufräumen fehlgeschlagen")

    housekeeping()
    allowed_hosts = {f"{h}:{port}" for h in ("127.0.0.1", "localhost")}
    public = {"/api/ping", "/api/login"}

    @app.before_request
    def guard():
        # Schutz gegen DNS-Rebinding: Fremde Webseiten kommen unter anderem Namen an.
        if request.host not in allowed_hosts:
            raise UserError("Unbekannte Adresse.", "Öffne TabDesk über den Startknopf.", 403, "bad_host")
        if request.path.startswith("/api/") and request.path not in public:
            if not auth.check(request.headers.get("Authorization")):
                raise UserError("Du bist nicht angemeldet.", "Öffne TabDesk über den Startknopf.", 401, "login")

    @app.after_request
    def headers(response: Response):
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(Exception)
    def failed(exc: Exception):
        if isinstance(exc, OSError):
            exc = from_os_error(exc)
        if isinstance(exc, UserError):
            return jsonify(exc.to_dict()), exc.status
        if isinstance(exc, HTTPException):
            return jsonify(error="Diese Anfrage kennt TabDesk nicht.", hint="Lade die Seite neu.", code="http"), exc.code or 500
        log.exception("Unerwarteter Fehler bei %s", request.path)
        return jsonify(error="Unerwarteter Fehler.", hint="Versuche es noch einmal. Einzelheiten: „tabdesk log“ in Termux.", code="internal"), 500

    def body() -> dict:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise UserError("Die Anfrage ist unvollständig.", "Lade die Seite neu.")
        return data

    def link(kind: str, path: str, **extra) -> str:
        expires, signature = auth.sign(path)
        return f"/media/{kind}?" + urlencode({"path": path, "e": expires, "s": signature, **extra})

    def decorate(entry: dict) -> dict:
        if not entry["dir"]:
            version = int(entry["mtime"])
            entry["raw"] = link("raw", entry["path"], v=version)
            if thumbs.possible(entry["name"]):
                entry["thumb"] = link("thumb", entry["path"], v=version)
        return entry

    # --- Anmeldung und Allgemeines ------------------------------------------

    @app.get("/api/ping")
    def ping():
        return jsonify(app="tabdesk", version=__version__, proof=auth.prove(request.args.get("nonce", "")[:100]))

    @app.post("/api/login")
    def login():
        code = body().get("code")
        token = auth.redeem(code) if isinstance(code, str) else None
        if not token:
            raise UserError("Dieser Startlink ist abgelaufen.", "Öffne TabDesk noch einmal über den Startknopf.", 401, "login")
        return jsonify(token=token)

    @app.get("/api/info")
    def info():
        nonlocal storage_error
        if storage_error:
            try:
                config.prepare(platform)
                storage_error = None
            except OSError as exc:
                storage_error = from_os_error(exc)
        return jsonify(version=__version__, platform=platform.name, folders=config.STANDARD_FOLDERS,
                       settings=settings.load(), can_open_external=platform.can_open_external,
                       storage_error=storage_error.to_dict() if storage_error else None)

    @app.put("/api/settings")
    def save_settings():
        return jsonify(settings.update(body()))

    @app.get("/api/checks")
    def checks():
        return jsonify(checks=platform.checks())

    @app.post("/api/shutdown")
    def shutdown():
        if (request.get_json(silent=True) or {}).get("sleep") is True:
            platform.keep_awake(False)
        if on_shutdown:
            threading.Timer(0.3, on_shutdown).start()
        return jsonify(ok=True)

    # --- Dateien -------------------------------------------------------------

    @app.get("/api/files")
    def list_files():
        path = request.args.get("path", "/")
        hidden = request.args.get("hidden") == "1"
        return jsonify(entries=[decorate(e) for e in store.list(path, hidden)],
                       free=free_space(store.root))

    @app.get("/api/search")
    def search():
        found, more = store.search(request.args.get("path", "/"), request.args.get("q", ""))
        return jsonify(entries=[decorate(e) for e in found], more=more)

    @app.get("/api/details")
    def details():
        path = store.resolve(request.args.get("path"))
        entry = decorate(store.entry(path))
        if entry["dir"]:
            entry["size"] = store.size_of(path)
            entry["count"] = len(store.list(entry["path"]))
        return jsonify(entry)

    @app.get("/api/text")
    def text():
        return jsonify(store.read_text(request.args.get("path")))

    @app.post("/api/mkdir")
    def mkdir():
        data = body()
        return jsonify(store.mkdir(data.get("path"), data.get("name")))

    @app.post("/api/rename")
    def rename():
        data = body()
        return jsonify(decorate(store.rename(data.get("path"), data.get("name"))))

    @app.post("/api/transfer")
    def transfer():
        data = body()
        move = data.get("op") == "move"
        conflict = data.get("conflict", "ask")
        if data.get("op") not in ("copy", "move") or conflict not in ("ask", "keep", "replace", "skip"):
            raise UserError("Die Anfrage ist unvollständig.")
        sources, dest, names = store.plan_transfer(data.get("items"), data.get("dest"), move)
        if names and conflict == "ask":
            raise UserError("Am Ziel gibt es schon Dateien mit diesem Namen.", status=409, code="conflict", names=names)

        def work(job):
            if not move:
                job.total = sum(store.size_of(s) for s in sources)
                store.need_space(job.total)
            return store.transfer(sources, dest, move, conflict, job.advance, trash.put)

        title = ("Verschieben" if move else "Kopieren") + f" nach „{dest.name if dest != store.root else 'TabDesk'}“"
        return jsonify(jobs.start(title, 0, work).to_dict())

    @app.post("/api/extract")
    def extract():
        path = store.resolve(body().get("path"))
        if not path.is_file():
            raise UserError("Das ist keine Datei.")
        return jsonify(jobs.start(f"„{path.name}“ entpacken", 0, lambda job: archives.extract(store, path, job.advance)).to_dict())

    @app.post("/api/upload")
    def upload():
        return jsonify(decorate(store.save_upload(request.args.get("dir"), request.args.get("name"),
                                                  request.stream, request.content_length)))

    @app.post("/api/open-external")
    def open_external():
        path = store.resolve(body().get("path"))
        if not platform.can_open_external:
            raise UserError("Das geht nur auf dem Tablet.", code="unsupported")
        platform.open_external(path)
        return jsonify(ok=True)

    @app.post("/api/pick")
    def pick():
        """Übersetzt ausgewählte Dateien in Pfade, wie Programme in Debian sie sehen."""
        paths = body().get("paths")
        if not isinstance(paths, list) or not paths:
            raise UserError("Es ist nichts ausgewählt.")
        real = [store.resolve(p) for p in paths]
        return jsonify(paths=[(GUEST_FILES + store.virtual(p)).rstrip("/") for p in real])

    # --- Aufgaben --------------------------------------------------------------

    @app.get("/api/jobs/<job_id>")
    def job_state(job_id: str):
        return jsonify(jobs.get(job_id).to_dict())

    @app.post("/api/jobs/<job_id>/cancel")
    def job_cancel(job_id: str):
        jobs.get(job_id).cancel()
        return jsonify(ok=True)

    # --- Papierkorb --------------------------------------------------------------

    @app.post("/api/delete")
    def delete():
        return jsonify(ids=trash.delete(body().get("items")))

    @app.get("/api/trash")
    def trash_list():
        return jsonify(items=trash.list())

    @app.post("/api/trash/restore")
    def trash_restore():
        return jsonify(paths=trash.restore(body().get("ids")))

    @app.post("/api/trash/purge")
    def trash_purge():
        data = body()
        return jsonify(count=trash.purge(data.get("ids"), data.get("confirm")))

    # --- Bilder, Videos, PDF -------------------------------------------------------

    def media_path() -> Path:
        path = request.args.get("path", "")
        if not auth.check_link(path, request.args.get("e", ""), request.args.get("s", "")):
            raise UserError("Dieser Link ist abgelaufen.", "Tippe auf „Aktualisieren“.", 403, "expired")
        real = store.resolve(path)
        if not real.is_file():
            raise NotFound(real.name)
        return real

    @app.get("/media/raw")
    def raw():
        path = media_path()
        mime = MEDIA_TYPES.get(path.name.rsplit(".", 1)[-1].lower())
        response = send_file(path, mimetype=mime or "application/octet-stream", conditional=True,
                             as_attachment=mime is None, download_name=path.name)
        # Dateien dürfen niemals Skripte mit TabDesk-Rechten ausführen.
        response.headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
        response.headers["Cache-Control"] = "private, no-cache"
        return response

    @app.get("/media/thumb")
    def thumb():
        file = thumbs.thumbnail(media_path(), cache)
        if file is None:
            return Response(status=404)
        response = send_file(file, mimetype="image/webp")
        response.headers["Cache-Control"] = "private, max-age=43200"
        return response

    # --- Oberfläche (nur statische Dateien) -------------------------------------------

    @app.get("/")
    def index():
        return web_file("index.html")

    @app.get("/<path:name>")
    def web_file(name: str):
        if name.startswith("api/"):
            raise UserError("Diese Funktion gibt es nicht.", "Lade die Seite neu.", 404, "http")
        response = send_from_directory(config.WEB_DIR, name, mimetype=WEB_TYPES.get(Path(name).suffix, "application/octet-stream"))
        response.headers["Cache-Control"] = "no-cache"
        return response

    return app


def free_space(root: Path) -> int | None:
    try:
        return shutil.disk_usage(root).free
    except OSError:
        return None
