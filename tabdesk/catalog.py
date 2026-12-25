"""Programmkatalog: ausgesuchte Programme und die Suche in der Paketsammlung von Debian."""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import time
from pathlib import Path

from .errors import UserError
from .platforms import Platform

# Paket, Name, Beschreibung. Was es in Debian nicht (mehr) gibt, blendet der Katalog aus.
CHOICE: dict[str, list[tuple[str, str, str]]] = {
    "Büro und Lesen": [
        ("libreoffice", "LibreOffice", "Texte, Tabellen und Präsentationen, öffnet auch Word und Excel"),
        ("xournalpp", "Xournal++", "PDF beschriften und Notizen mit dem S Pen"),
        ("pdfarranger", "PDF Arranger", "PDF-Seiten sortieren, drehen, zusammenfügen und trennen"),
        ("evince", "Evince", "PDF ansehen"),
        ("gimagereader", "gImageReader", "Text aus Bildern und gescannten PDF lesen"),
        ("calibre", "Calibre", "E-Books verwalten und umwandeln"),
        ("scribus", "Scribus", "Flyer, Hefte und Plakate gestalten"),
        ("zim", "Zim", "Notizen, die sich wie ein kleines Wiki verknüpfen lassen"),
        ("homebank", "HomeBank", "Einnahmen und Ausgaben im Blick behalten"),
        ("gnucash", "GnuCash", "Buchhaltung für Privat und kleine Betriebe"),
    ],
    "Bilder und Zeichnen": [
        ("gimp", "GIMP", "Fotos bearbeiten, das freie Gegenstück zu Photoshop"),
        ("inkscape", "Inkscape", "Logos und Zeichnungen als Vektorgrafik"),
        ("krita", "Krita", "Malen und Zeichnen, reagiert aber langsamer als Android-Apps"),
        ("mypaint", "MyPaint", "Schlichtes Malprogramm mit vielen Pinseln"),
        ("darktable", "darktable", "Fotos im RAW-Format entwickeln"),
        ("gthumb", "gThumb", "Bilder ansehen, ordnen und schnell bearbeiten"),
        ("librecad", "LibreCAD", "Technische Zeichnungen und Grundrisse in 2D"),
    ],
    "Musik und Video": [
        ("audacity", "Audacity", "Töne schneiden und bearbeiten"),
        ("mpv", "mpv", "Spielt fast jedes Video und jede Musikdatei ab"),
        ("handbrake", "HandBrake", "Videos in andere Formate umwandeln"),
        ("soundconverter", "SoundConverter", "Musikdateien umwandeln, zum Beispiel in MP3"),
        ("easytag", "EasyTAG", "Titel und Interpret in Musikdateien ändern"),
        ("lmms", "LMMS", "Eigene Musik mit Beats und Synthesizern bauen"),
        ("yt-dlp", "yt-dlp", "Lädt Videos über einen Link"),
        ("ffmpeg", "FFmpeg", "Wandelt Videos und Töne im Terminal um"),
    ],
    "Programmieren": [
        ("geany", "Geany", "Kleiner, schneller Editor für viele Sprachen"),
        ("thonny", "Thonny", "Python lernen, für Anfänger gemacht"),
        ("meld", "Meld", "Zwei Dateien oder Ordner vergleichen"),
        ("sqlitebrowser", "DB Browser for SQLite", "Datenbank-Dateien ansehen und ändern"),
        ("bluefish", "Bluefish", "Editor für Webseiten"),
    ],
    "Lernen und Spielen": [
        ("gcompris-qt", "GCompris", "Lernspiele für Kinder von 2 bis 10 Jahren"),
        ("tuxpaint", "Tux Paint", "Malprogramm für Kinder"),
        ("anki", "Anki", "Lernen mit Karteikarten"),
        ("aisleriot", "AisleRiot", "Über 80 Solitär-Kartenspiele"),
        ("gnome-sudoku", "Sudoku", "Zahlenrätsel in mehreren Schwierigkeiten"),
        ("gnome-mines", "Minen", "Der Klassiker Minesweeper"),
        ("gnome-chess", "Schach", "Schach gegen den Computer"),
        ("scummvm", "ScummVM", "Alte Adventure-Spiele, die Spieldateien brauchst du selbst"),
    ],
    "Werkzeuge": [
        ("keepassxc", "KeePassXC", "Passwörter sicher in einer Datei aufbewahren"),
        ("filezilla", "FileZilla", "Dateien mit einem Server austauschen (FTP, SFTP)"),
        ("qalculate-gtk", "Qalculate!", "Rechner mit Einheiten, Währungen und Formeln"),
        ("ocrmypdf", "OCRmyPDF", "Macht gescannte PDF durchsuchbar"),
        ("mc", "Midnight Commander", "Dateimanager im Terminal"),
        ("ncdu", "ncdu", "Zeigt, was in Debian Platz braucht"),
    ],
}
KNOWN = {package: (name, text) for group in CHOICE.values() for package, name, text in group}
# Startbefehl, wenn er nicht so heißt wie das Paket oder in einem anderen Paket steckt
COMMAND = {"libreoffice": "/usr/bin/libreoffice"}
# Zusätze, die Debian nur empfiehlt, ohne die das Programm aber unvollständig wäre
EXTRA = {
    "libreoffice": [("libreoffice-l10n-de", "deutsche Oberfläche"), ("libreoffice-gtk3", "passt sich dem Desktop an")],
    "gimagereader": [("tesseract-ocr-deu", "deutsche Texterkennung")], "ocrmypdf": [("tesseract-ocr-deu", "deutsche Texterkennung")],
    "yt-dlp": [("ffmpeg", "fügt Bild und Ton zusammen")], "gimp": [("gimp-help-de", "deutsche Hilfe")],
    "gnome-chess": [("stockfish", "Computergegner")], "calibre": [("python3-pyqt6.qtsvg", "Symbole")],
}
FIELDS = {
    "yt-dlp": [{"label": "Link zum Video", "type": "text", "required": True}],
    "ocrmypdf": [{"label": "Gescanntes PDF", "type": "file", "accept": ["pdf"], "required": True}, {"label": "Neues PDF", "type": "save", "required": True, "default": "durchsuchbar.pdf"},
                 {"label": "Sprache", "type": "text", "flag": "--language", "default": "eng", "help": "deu für Deutsch, eng für Englisch"}],
}
REFUSE = {
    "vlc": "VLC startet nicht als Administrator, und das ist in Debian auf dem Tablet jeder. Nimm stattdessen „mpv“ oder die Android-App von VLC.",
    "chromium": "Chromium braucht einen eigenen Schutz, den Android ohne Root nicht erlaubt. Benutze den Browser von Android.",
    "docker.io": "Docker braucht Root-Rechte. Die gibt es auf dem Tablet nicht.",
    "virtualbox": "Virtuelle Computer brauchen Root-Rechte. Die gibt es auf dem Tablet nicht.",
}
_HIDDEN = {"libs", "libdevel", "oldlibs", "debug", "doc", "localization", "kernel", "introspection", "perl", "python", "ruby", "php", "java", "javascript", "haskell", "ocaml", "rust", "golang", "lisp", "gnu-r", "fonts", "metapackages", "zope", "raku", "httpd"}
_PARTS = re.compile(r"^(lib(?!re)|python3?-|fonts-|linux-|node-|golang-)|-(dev|dbg|dbgsym|doc|docs|data|common|locales|headers|theme|themes|plugins?|modules?)$|-l10n(-|$)|-help(-|$)")
_WINDOW = re.compile(r"\b(libgtk|libqt[456]|libkf[56]|libwx|libfltk|libsdl|libx11-6|gir1\.2-gtk|python3-(tk|pyqt|pyside|wxgtk))")
_FIELDS = re.compile(r"^(Package|Version|Size|Installed-Size|Section|Depends|Description): (.*)$")


class Catalog:
    def __init__(self, platform: Platform, state: Path):
        self.platform, self.file = platform, state / "katalog.db"

    def age(self) -> float | None:
        try:
            return time.time() - self.file.stat().st_mtime
        except OSError:
            return None

    def build(self, job) -> int:
        """Liest die Paketliste von Debian in eine kleine Datenbank, damit die Suche sofort antwortet."""
        texts = {}
        env = {"LC_ALL": "de_DE.UTF-8" if self.platform.debian_german() else "C.UTF-8"}
        for line in self._lines(["apt-cache", "-o", "Acquire::Languages=de", "search", "."], env, job):
            name, _, text = line.rstrip("\n").partition(" - ")
            texts[name] = text
        rows: dict[str, tuple] = {}
        entry: dict[str, str] = {}

        def close() -> None:
            name = entry.get("Package", "")
            section = entry.get("Section", "").rsplit("/", 1)[-1]
            if name and name not in rows and (name in KNOWN or section not in _HIDDEN and not _PARTS.search(name)):
                title, text = KNOWN.get(name, (name, texts.get(name) or entry.get("Description", "")))
                size, room = (int(entry[k]) if entry.get(k, "").isdigit() else None for k in ("Size", "Installed-Size"))
                rows[name] = (name, title, text, entry.get("Version", ""), size, room * 1024 if room else None, int(bool(_WINDOW.search(entry.get("Depends", "")))),
                              f"{name} {title} {text} {texts.get(name, '')} {entry.get('Description', '')}".casefold())
            entry.clear()

        for line in self._lines(["apt-cache", "dumpavail"], {"LC_ALL": "C.UTF-8"}, job):
            if line == "\n":
                close()
            elif match := _FIELDS.match(line):
                entry.setdefault(match[1], match[2])
        close()
        if len(rows) < 20:
            raise UserError("Die Paketliste von Debian ist leer.", "Prüfe die Internetverbindung und versuche es noch einmal.")
        fresh = self.file.with_suffix(".neu")
        fresh.unlink(missing_ok=True)
        base = sqlite3.connect(fresh)
        try:
            base.execute("create table p (name primary key, title, text, version, size, room, win, words)")
            base.executemany("insert into p values (?,?,?,?,?,?,?,?)", rows.values())
            base.commit()
        finally:
            base.close()
        os.replace(fresh, self.file)
        return len(rows)

    def _lines(self, argv: list[str], env: dict[str, str], job):
        process = subprocess.Popen(self.platform.debian_command(argv, cwd="/", env=env), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
        try:
            for number, line in enumerate(process.stdout):
                if number % 5000 == 0:
                    job.advance(0)
                yield line
        finally:
            process.kill()
            process.stdout.close()
            process.wait()

    def _ask(self, query: str, values: list = ()) -> list[dict]:
        if not self.file.exists():
            return []
        base = sqlite3.connect(self.file)
        try:
            base.row_factory = sqlite3.Row
            return [{"package": r["name"], "name": r["title"], "text": r["text"], "size": r["size"], "room": r["room"], "window": bool(r["win"])} for r in base.execute(query, values)]
        finally:
            base.close()

    def groups(self) -> list[dict]:
        """Die ausgesuchten Programme, soweit Debian sie hat."""
        found = {p["package"]: p for p in self._ask(f"select * from p where name in ({','.join('?' * len(KNOWN))})", [*KNOWN])}
        return [{"title": title, "programs": here} for title, items in CHOICE.items() if (here := [found[i[0]] for i in items if i[0] in found])]

    def search(self, text: str, limit: int = 60) -> list[dict]:
        words = text.casefold().split()[:6]
        if not words:
            return []
        first = words[0]
        where = " and ".join("instr(words, ?) > 0" for _ in words)
        known = ",".join("?" * len(KNOWN))
        return self._ask(f"select * from p where {where} order by name <> ?, name not in ({known}), instr(name, ?) <> 1, instr(name, ?) = 0, win = 0, length(name), name limit ?",
                         [*words, first, *KNOWN, first, first, limit])
