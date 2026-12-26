"""HTTP-Schnittstelle. Die Oberfläche in web/ benutzt ausschließlich diese Adressen."""

from __future__ import annotations

import logging
import re
import shutil
import threading
from pathlib import Path
from urllib.parse import urlencode

from flask import Flask, Response, jsonify, request, send_file, send_from_directory
from werkzeug.exceptions import HTTPException

from . import __version__, archives, config, procs, thumbs, web
from .catalog import Catalog
from .desktop import Desktop
from .errors import NotFound, UserError, from_os_error
from .files import FileStore
from .jobs import Jobs
from .platforms import Platform
from .programs import Programs, describe, parse_repo
from .runner import Runner
from .security import Auth
from .trash import Trash
from .upkeep import Upkeep
from .windows import Windows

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
    runner = Runner(state / "logs", port)
    once = threading.Lock()
    desktop = Desktop(platform, state, runner, settings)
    programs = Programs(platform, state, store, runner, desktop)
    windows = Windows(platform, state, store, runner, desktop, settings)
    catalog = Catalog(platform, state)
    upkeep = Upkeep(programs, state, trash)
    app.extensions["tabdesk"] = {"auth": auth, "store": store, "trash": trash, "jobs": jobs, "settings": settings,
                                 "runner": runner, "programs": programs, "desktop": desktop, "windows": windows, "catalog": catalog, "upkeep": upkeep}

    def housekeeping() -> None:
        try:
            store.clean_temp()
            thumbs.trim(cache)
        except Exception:
            log.exception("Aufräumen fehlgeschlagen")

    def housekeeping_debian() -> None:
        try:
            runner.recover()
            programs.clean_up()
        except Exception:
            log.exception("Aufräumen in Debian fehlgeschlagen")

    housekeeping()
    threading.Thread(target=housekeeping_debian, daemon=True).start()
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

    @app.put("/api/text")
    def text_save():
        data = body()
        return jsonify(store.write_text(data.get("path"), data.get("text"), data.get("stamp"), data.get("encoding"), data.get("eol")))

    @app.post("/api/text")
    def text_new():
        data = body()
        return jsonify(decorate(store.new_text(data.get("path"), data.get("name"))))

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
        data = body()
        path, password = store.resolve(data.get("path")), data.get("password")
        if not path.is_file():
            raise UserError("Das ist keine Datei.")
        password = password if isinstance(password, str) and "\0" not in password else ""

        def seven_zip() -> str:
            if not platform.seven_zip():
                platform.install_seven_zip()
            tool = platform.seven_zip()
            if not tool:
                raise UserError("Für dieses Archiv fehlt das Programm 7-Zip.", "Prüfe die Internetverbindung und versuche es noch einmal. Hilft das nicht, tippe in Termux: pkg install 7zip", code="no_tool")
            return tool

        return jsonify(jobs.start(f"„{path.name}“ entpacken", 0, lambda job: archives.extract(store, path, job.advance, seven_zip, password, state)).to_dict())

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
        return jsonify(paths=[(platform.guest_files + store.virtual(p)).rstrip("/") for p in real])

    # --- Aufgaben --------------------------------------------------------------

    @app.get("/api/jobs/<job_id>")
    def job_state(job_id: str):
        return jsonify(jobs.get(job_id).to_dict())

    @app.post("/api/jobs/<job_id>/cancel")
    def job_cancel(job_id: str):
        jobs.get(job_id).cancel()
        return jsonify(ok=True)

    # --- Programme --------------------------------------------------------------

    def show(program: dict) -> dict:
        return {**program, "command": describe(program)}

    @app.get("/api/programs")
    def program_list():
        return jsonify(programs=[show(p) for p in programs.list()])

    @app.get("/api/suitable")
    def suitable():
        return jsonify(programs=programs.suitable(request.args.get("name", "")))

    # --- Katalog, Updates, Speicher ----------------------------------------------

    @app.get("/api/catalog")
    def catalog_list():
        text = request.args.get("q", "").strip()
        here = {p["repo"]: p["id"] for p in programs.list() if p.get("debian")}
        mark = lambda items: [{**p, "installed": here.get(p["package"])} for p in items]  # noqa: E731
        return jsonify(age=catalog.age(), results=mark(catalog.search(text)) if text else [],
                       groups=[] if text else [{**g, "programs": mark(g["programs"])} for g in catalog.groups()])

    @app.post("/api/catalog/refresh")
    def catalog_refresh():
        def work(job):
            programs.apt_update(job)
            return catalog.build(job)

        return jsonify(jobs.start("Programmkatalog laden", 0, work).to_dict())

    @app.get("/api/updates")
    def updates_last():
        """Letztes Ergebnis, damit das Fenster nicht jedes Mal neu suchen muss."""
        last = [j for j in jobs.list("updates") if j.state in ("running", "done")]
        return jsonify(job=last[-1].to_dict() if last else None)

    @app.post("/api/updates")
    def updates_check():
        running = [j for j in jobs.list("updates") if j.state == "running"]
        return jsonify((running[0] if running else jobs.start("Nach Updates suchen", 0, upkeep.check, "updates")).to_dict())

    @app.post("/api/updates/debian")
    def updates_debian():
        return jsonify(upkeep.upgrade_debian().summary())

    @app.post("/api/programs/<pid>/back")
    def program_back(pid: str):
        return jsonify(show(programs.go_back(pid)))

    @app.post("/api/storage")
    def storage():
        return jsonify(jobs.start("Speicher ausmessen", 0, upkeep.storage).to_dict())

    @app.post("/api/storage/clean")
    def storage_clean():
        data = body()
        return jsonify(jobs.start("Platz schaffen", 0, lambda job: upkeep.clean(data.get("what"), data.get("confirm"))).to_dict())

    @app.post("/api/programs/inspect")
    def inspect():
        """Lädt und untersucht ein Projekt. Installiert oder startet dabei nichts."""
        data = body()
        if "debian" in data:
            return jsonify(jobs.start(f"„{str(data['debian'])[:60]}“ wird geprüft", 0, lambda job: programs.inspect_debian(data["debian"], job)).to_dict())
        update = programs.get(data["update"]) if "update" in data else None
        name = update["name"] if update else "/".join(parse_repo(data.get("url"))[:2])
        return jsonify(jobs.start(f"„{name}“ wird geprüft", 0, lambda job: programs.inspect(data.get("url"), job, update)).to_dict())

    @app.post("/api/programs/discard")
    def discard():
        programs.discard(body().get("plan"))
        return jsonify(ok=True)

    @app.post("/api/programs/install")
    def install():
        data = body()
        return jsonify(programs.install(data.get("plan"), data.get("start"), data.get("apt"), data.get("name")).summary())

    @app.get("/api/programs/<pid>")
    def program(pid: str):
        return jsonify(show(programs.get(pid)))

    @app.put("/api/programs/<pid>")
    def program_update(pid: str):
        return jsonify(show(programs.update_settings(pid, body())))

    @app.post("/api/programs/<pid>/help")
    def program_help(pid: str):
        programs.get(pid)
        return jsonify(jobs.start("Hilfetext lesen", 0, lambda job: programs.detect_from_help(pid)).to_dict())

    @app.post("/api/programs/<pid>/start")
    def program_start(pid: str):
        data = body()
        return jsonify(programs.start(pid, data.get("values"), data.get("extra")).summary())

    @app.post("/api/programs/<pid>/uninstall")
    def program_uninstall(pid: str):
        data = body()
        if data.get("confirm") is not True:
            raise UserError("Deinstallieren braucht eine Bestätigung.")
        name = programs.get(pid)["name"]
        return jsonify(jobs.start(f"„{name}“ deinstallieren", 0, lambda job: programs.uninstall(pid, data.get("keep") is True)).to_dict())

    @app.get("/api/programs/<pid>/own-files")
    def program_own_files(pid: str):
        return jsonify(count=len(programs.own_files(programs.get(pid))))

    @app.post("/api/terminal")
    def terminal():
        return jsonify(programs.terminal().summary())

    # --- Linux-Desktop ----------------------------------------------------------

    @app.get("/api/desktop")
    def desktop_status():
        return jsonify(desktop.status())

    @app.post("/api/desktop/setup")
    def desktop_setup():
        return jsonify(desktop.setup(programs.apt_names()).summary())

    def in_background(title: str, kind: str, work):
        """Kann Minuten dauern: läuft als Aufgabe, damit der Browser frei bleibt. Doppeltes Antippen startet nichts doppelt."""
        with once:
            job = next((j for j in jobs.list(kind) if j.state == "running"), None) or jobs.start(title, 0, lambda job: work(), kind)
        return jsonify(job.to_dict())

    @app.post("/api/desktop/open")
    def desktop_open():
        desktop.require()
        return in_background("Linux-Desktop öffnen", "desktop", desktop.open)

    @app.post("/api/desktop/restart")
    def desktop_restart():
        return in_background("Linux-Desktop neu starten", "desktop", desktop.restart)

    @app.post("/api/desktop/report")
    def desktop_report():
        return jsonify(desktop.report())

    @app.post("/api/desktop/sound")
    def desktop_sound():
        other = body().get("other") is True
        return in_background("Testton", "sound", lambda: desktop.sound.test(other, keep=desktop.session() is not None))

    # --- Windows-Programme --------------------------------------------------------

    @app.get("/api/windows")
    def windows_status():
        return jsonify(windows.status())

    @app.post("/api/windows/<action>")
    def windows_action(action: str):
        data = body()
        if action in ("setup", "test"):
            return jsonify(getattr(windows, action)().summary())
        if action == "start":
            return jsonify(windows.start(data.get("id"), data.get("args"), data.get("way")).summary())
        if action == "tool":
            return jsonify(windows.tool(data.get("name")).summary())
        if action == "inspect":
            return jsonify(windows.inspect(data.get("path")))
        if action == "report":
            return jsonify(windows.report())
        if action == "open":
            windows.require()
            return in_background("Windows öffnen", "windows", windows.open)
        if action == "stop":
            return in_background("Windows beenden", "windows-stop", windows.stop)
        if action == "forget":
            windows.forget(data.get("id"))
            return jsonify(ok=True)
        if action == "remove":
            if data.get("confirm") is not True:
                raise UserError("Endgültiges Löschen braucht eine Bestätigung.")
            return in_background("Windows entfernen", "windows-remove", windows.remove)
        raise UserError("Diese Funktion gibt es nicht.", "Lade die Seite neu.", 404, "http")

    @app.post("/api/runs/poll")
    def runs_poll():
        data = body()
        return jsonify(runner.poll(data.get("seen"), data.get("rev")))

    @app.get("/api/runs/usage")
    def runs_usage():
        return jsonify(runs=runner.meter.sample(), system=procs.system())

    @app.post("/api/runs/<run_id>/fix")
    def runs_fix(run_id):
        return jsonify((windows if runner.get(run_id).kind == "windows" else programs).fix(run_id).summary())

    @app.post("/api/runs/<run_id>/<action>")
    def run_action(run_id: str, action: str):
        data = body()
        if action == "input":
            runner.send(run_id, data.get("text"))
        elif action == "resize":
            runner.resize(run_id, data.get("rows"), data.get("cols"))
        elif action == "stop":
            runner.stop(run_id)
        elif action == "restart":
            return jsonify(runner.restart(run_id).summary())
        elif action == "forget":
            runner.forget(run_id)
        elif action == "save-files":
            run = runner.get(run_id)
            files = getattr(run, "new_files", [])
            owner = programs.get(run.program)
            return jsonify(jobs.start("Dateien nach „Ergebnisse“ kopieren", 0, lambda job: programs.save_files(owner, files)).to_dict())
        else:
            raise UserError("Diese Funktion gibt es nicht.", "Lade die Seite neu.", 404, "http")
        return jsonify(ok=True)

    @app.get("/api/logs/<name>")
    def log_list(name: str):
        return jsonify(logs=runner.list_logs(name))

    @app.get("/api/logs/<name>/<file>")
    def log_text(name: str, file: str):
        return jsonify(runner.read_log(name, file))

    # --- Downloads --------------------------------------------------------------

    @app.get("/api/downloads")
    def download_list():
        return jsonify(jobs=[j.to_dict() for j in reversed(jobs.list("download"))])

    @app.post("/api/downloads")
    def download():
        url = web.check_url(body().get("url"))
        try:
            parse_repo(url)
            is_repo = not re.search(r"github\.com/[^/]+/[^/]+/\w+/", url)
        except UserError:
            is_repo = False
        if is_repo:
            raise UserError("Das ist ein GitHub-Projekt, keine einzelne Datei.", "Projekte installierst du unter „Programme“.", 409, "repo", url=url)
        title = web.file_name(url, None, "")
        return jsonify(jobs.start(title, 0, lambda job: web.download(store, url, job), "download").to_dict())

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
