"""Übersetzt typische Fehlermeldungen von Programmen in verständliche Hinweise.

Ergebnis: {title, text} und wenn möglich fix = {kind: "pip"|"apt"|"gui", name}, das der Nutzer antippen kann.
"""

from __future__ import annotations

import re

from .analyze import IMPORTS
from .runner import strip_ansi

COMMANDS = {
    "ffmpeg": "ffmpeg", "ffprobe": "ffmpeg", "tesseract": "tesseract-ocr", "git": "git", "curl": "curl", "wget": "wget", "convert": "imagemagick", "magick": "imagemagick", "pdftotext": "poppler-utils", "pdftoppm": "poppler-utils",
    "gs": "ghostscript", "unzip": "unzip", "zip": "zip", "jq": "jq", "sox": "sox", "pandoc": "pandoc", "make": "make", "gcc": "build-essential", "cc": "build-essential", "g++": "build-essential", "java": "default-jre-headless",
    "nmap": "nmap", "whois": "whois", "dig": "dnsutils", "ping": "iputils-ping", "file": "file", "xxd": "xxd", "bc": "bc", "rsync": "rsync", "ssh": "openssh-client", "7z": "7zip", "exiftool": "libimage-exiftool-perl", "sqlite3": "sqlite3", "tmux": "tmux", "fzf": "fzf",
}
LIBRARIES = {
    "libGL.so.1": "libgl1", "libgthread-2.0.so.0": "libglib2.0-0t64", "libglib-2.0.so.0": "libglib2.0-0t64", "libgomp.so.1": "libgomp1", "libsndfile.so.1": "libsndfile1", "libportaudio.so.2": "libportaudio2", "libatomic.so.1": "libatomic1",
    "libmagic.so.1": "libmagic1t64", "libzbar.so.0": "libzbar0t64", "libusb-1.0.so.0": "libusb-1.0-0", "libpcap.so.0.8": "libpcap0.8t64", "libsqlite3.so.0": "libsqlite3-0", "libssl.so.3": "libssl3t64", "libstdc++.so.6": "libstdc++6", "libasound.so.2": "libasound2t64",
}
DATABASES = {"5432": "PostgreSQL", "3306": "MySQL", "6379": "Redis", "27017": "MongoDB", "9200": "Elasticsearch", "5672": "RabbitMQ"}


def _module(match: re.Match) -> dict:
    name = match[1].split(".")[0]
    known = IMPORTS.get(name)
    return {"title": f"Dem Programm fehlt das Zusatzpaket „{name}“", "text": "Das Projekt nennt es nicht in seiner Liste." + ("" if known else " TabDesk kennt den genauen Paketnamen nicht. Sieh in der Anleitung des Projekts nach."),
            **({"fix": {"kind": "pip", "name": known}} if known else {})}


def _command(match: re.Match) -> dict:
    name = next(g for g in match.groups() if g).rsplit("/", 1)[-1]
    package = COMMANDS.get(name)
    if match[1] and not package:
        return {"title": f"Das Programm findet die Datei „{name}“ nicht", "text": "Prüfe das Formular. Gehört die Datei zum Programm, stelle unter „Anpassen“ den Arbeitsordner auf „Programmordner“."}
    if name in ("docker", "docker-compose", "podman"):
        return {"title": "Das Programm braucht Docker", "text": "Docker geht auf Android ohne Root nicht. Dieses Programm läuft auf dem Tablet leider nicht."}
    if name in ("systemctl", "service", "systemd"):
        return {"title": "Das Programm will einen Systemdienst einrichten", "text": "Dienste (systemd) gibt es in proot nicht. Suche in der Anleitung nach einem direkten Startbefehl und trage ihn unter „Anpassen“ ein."}
    return {"title": f"Der Befehl „{name}“ fehlt in Debian", "text": "Das Programm ruft ihn auf." + ("" if package else " Suche in der Anleitung, zu welchem Paket er gehört, und installiere es im Terminal mit „apt install NAME“."),
            **({"fix": {"kind": "apt", "name": package}} if package else {})}


def _library(match: re.Match) -> dict:
    package = LIBRARIES.get(match[1])
    return {"title": f"Eine Systembibliothek fehlt: {match[1]}", "text": "Debian kann sie nachinstallieren." if package else "TabDesk weiß nicht, zu welchem Debian-Paket sie gehört. Sieh in der Anleitung des Projekts nach.",
            **({"fix": {"kind": "apt", "name": package}} if package else {})}


def _say(title: str, text: str):
    return lambda match: {"title": title, "text": text}


def _database(match: re.Match) -> dict:
    name = DATABASES[match[1]]
    return {"title": f"Das Programm findet keine {name}-Datenbank", "text": f"Es erwartet, dass {name} schon läuft. TabDesk richtet Datenbanken nicht ein. Manche Programme können stattdessen SQLite benutzen, das steht dann in ihrer Anleitung."}


KEY = r"([A-Z][A-Z0-9_]*(?:API_KEY|TOKEN|SECRET|PASSWORD))"
UNSET = r"KeyError|missing|not set|unset|required|provide|must|not found|invalid|empty|export"

# Reihenfolge: Das Genaueste zuerst.
RULES = [
    (r"(?:isolation (?:self-test )?failed|fail-closed|did not take effect \(fsuid|unshare: |clone\d?\(?.*CLONE_NEW|user namespaces?.*(?:not|disabled|denied)|bwrap: |bubblewrap.*(?:fail|error|not)|seccomp.*(?:fail|not supported)|No usable sandbox|setting up sandbox|(?:setuid|setgid|setgroups|setresuid|chroot)\b.*(?:operation not permitted|not permitted|failed|invalid argument))",
     _say("Der Selbstschutz des Programms funktioniert auf dem Tablet nicht",
          "Das Programm will seine Teile voneinander abschotten und bricht ab, weil das ohne Root unter proot nicht geht. Das ist Absicht und kein Installationsfehler. Manche Programme lassen sich ohne diesen Schutz starten. Das ist riskant: Ihre Teile könnten dann auf deine Dateien und Zugangsdaten zugreifen.")),
    (r"Running as root without --no-sandbox", _say("Der eingebaute Browser startet nicht als Root", "In proot gilt alles als Root. Gibt es im Programm eine Option „--no-sandbox“, trage sie unter „Zusätzliche Angaben“ ein.")),
    (r"ModuleNotFoundError: No module named ['\"]([\w.]+)['\"]", _module),
    (r"error while loading shared libraries: (\S+?):", _library),
    (r"(?:ImportError|OSError): (lib[\w.+-]+\.so[\w.]*): cannot open shared object", _library),
    (r"GLIBC(?:XX)?_[\d.]+['’]? not found", _say("Das Programm ist für ein neueres Linux gebaut", "Die Systembibliotheken von Debian sind dafür zu alt. Suche auf GitHub nach einer „musl“- oder „static“-Version.")),
    (r"(?:Exec format error|cannot execute binary file)", _say("Das Programm ist für einen anderen Prozessor gebaut", "Dein Tablet hat einen ARM64-Prozessor, das Programm oder ein Teil davon ist für Intel/AMD.")),
    (r"(?:Illegal instruction|signal: illegal instruction)", _say("Das Programm nutzt Befehle, die dein Prozessor nicht kennt", "Eine ältere Version des Programms kann helfen.")),
    (r"(?:connection refused|could not connect|ECONNREFUSED|connect: ).{0,80}?\b(5432|3306|6379|27017|9200|5672)\b", _database),
    (r"\b(5432|3306|6379|27017|9200|5672)\b.{0,80}?(?:connection refused|ECONNREFUSED|failed)", _database),
    (r"(?:address already in use|EADDRINUSE|port \d+ is (?:already )?in use)", _say("Der Anschluss ist schon belegt", "Vielleicht läuft das Programm schon. Sieh unter „Laufende Programme“ nach. Sonst kann man meist einen anderen Port einstellen, oft mit „--port“.")),
    (r"(?:bind|listen).{0,60}(?:permission denied|EACCES)", _say("Diesen Anschluss gibt Android nicht frei", "Ports unter 1024 gehen ohne Root nicht. Stelle im Programm einen höheren Port ein, zum Beispiel 8080.")),
    (r"(?:no display name and no \$DISPLAY|Unable to open X display|Can't open display|No available video device|Failed to open display|cannot connect to X server|Missing X server or \$DISPLAY|neither WAYLAND_DISPLAY nor WAYLAND_SOCKET nor DISPLAY|cannot open display|could not connect to display|Missing X server|couldn't connect to display)", lambda match: {"title": "Das Programm will ein eigenes Fenster öffnen", "text": "Dafür gibt es den Linux-Desktop.", "fix": {"kind": "gui", "name": "Mit eigenem Fenster starten"}}),
    (r"(?:CUDA|NVIDIA|nvidia-smi).{0,60}(?:not available|not found|not compiled|no .*gpu|failed)", _say("Das Programm braucht eine NVIDIA-Grafikkarte", "Die hat dein Tablet nicht. Gibt es eine Option wie „--device cpu“, geht es damit, aber langsam.")),
    (r"(?:JavaScript heap out of memory|MemoryError|Cannot allocate memory|std::bad_alloc|out of memory)", _say("Der Arbeitsspeicher reicht nicht", "Schließe andere Apps und Programme und versuche es noch einmal.")),
    (r"(?:No space left on device|ENOSPC)", _say("Der Speicher des Tablets ist voll", "Lösche große Dateien oder leere den Papierkorb.")),
    (r"Cannot connect to the Docker daemon|docker(?:-compose)?: (?:command )?not found", _say("Das Programm braucht Docker", "Docker geht auf Android ohne Root nicht. Dieses Programm läuft auf dem Tablet leider nicht.")),
    (r"System has not been booted with systemd|Failed to connect to bus", _say("Das Programm will einen Systemdienst einrichten", "Dienste (systemd) gibt es in proot nicht. Suche in der Anleitung nach einem direkten Startbefehl.")),
    (r"(?:must not|cannot|refus\w+ to|do not|don't) (?:be )?run (?:\w+ ){0,2}as (?:the )?['\"]?root|\"root\" execution", _say("Das Programm weigert sich, als Root zu laufen", "In proot sieht alles wie Root aus. Manche Programme haben dafür eine Option, sie steht dann in der Anleitung.")),
    (rf"(?:{UNSET}).{{0,60}}?\b{KEY}\b|\b{KEY}\b.{{0,60}}?(?:{UNSET})", lambda m: {
        "title": f"Dem Programm fehlt eine Angabe: {m[1] or m[2]}", "text": "Das ist meist ein Zugangsschlüssel, den du beim jeweiligen Dienst bekommst. Trage ihn im Formular ein. Fehlt das Feld, lege es unter „Anpassen“ an und schreibe diesen Namen bei „Option“ hinein."}),
    (r"(?:FileNotFoundError: .*No such file or directory: ['\"]([\w.+-]+)['\"]|(?:^|[\s:])([A-Za-z_][\w.+/-]*): command not found\b|sh: (?:\d+: )?([A-Za-z_][\w.+/-]*): not found\b|exec: \"([\w.+-]+)\": executable file not found|spawn ([\w.+-]+) ENOENT)", _command),
    (r"pattern (\S+): no matching files found|cannot embed", _say("Dem Quelltext fehlen fertig gebaute Teile", "Meist ist das die Weboberfläche, die das Projekt erst beim Veröffentlichen erzeugt. Benutze ein Projekt, das fertige Dateien (Releases) für Linux ARM64 anbietet.")),
    (r"(?:gyp ERR!|error: command '?(?:\S*/)?(?:gcc|cc|g\+\+|\S+-gcc)'? failed|Unable to find a compiler|linker `cc` not found|(?:gcc|cc|make): not found)", _say("Zum Bauen fehlt der Compiler", "Installiere noch einmal und kreuze dabei unter „Debian-Pakete“ das Paket „build-essential“ an.")),
    (r"(?:Temporary failure in name resolution|Could not resolve host|getaddrinfo|ENOTFOUND|no such host|Network is unreachable)", _say("Keine Verbindung ins Internet", "Prüfe WLAN oder mobile Daten und versuche es noch einmal.")),
    (r"unrecognized arguments|the following arguments are required|unknown (?:flag|option)|Missing (?:argument|option)|unexpected argument", _say("Das Programm versteht die Angaben nicht", "Prüfe das Formular. Unter „Anpassen“ hilft oft „Aus Hilfetext erkennen“.")),
]
_COMPILED = [(re.compile(pattern, re.I | re.M), build) for pattern, build in RULES]


def explain(output: bytes, code: int | None = None) -> dict | None:
    text = strip_ansi(output[-20_000:]).decode("utf-8", "replace").replace("\r", "\n")
    if code in (137, -9):
        return {"title": "Android hat das Programm beendet", "text": "Meist fehlt die Einstellung für „Untergeordnete Prozesse“ (Anleitung, Schritt 2), oder das Programm braucht zu viel Arbeitsspeicher."}
    for pattern, build in _COMPILED:
        for match in reversed(list(pattern.finditer(text))):
            if "API_KEY" in pattern.pattern and not (match[1] or match[2]).isupper():
                continue
            return build(match)
    return None
