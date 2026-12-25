"""Startet einen Testserver mit Beispieldateien und gibt die Startadresse aus."""

import os
import sys
import tempfile
import wave
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from PIL import Image  # noqa: E402

base = Path(tempfile.mkdtemp(prefix="tabdesk-e2e-"))
port = sys.argv[1]
os.environ.update(TABDESK_FILES=str(base / "TabDesk"), TABDESK_STATE=str(base / "state"), TABDESK_PORT=port, TABDESK_PLATFORM="linux")

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import functools  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402

from direct import DirectPlatform  # noqa: E402
from tabdesk import catalog  # noqa: E402
from tabdesk import api, cli, config  # noqa: E402
from tabdesk.security import Auth  # noqa: E402

# Die Paketliste nicht wirklich aus dem Netz laden.
tools = base / "bin"
tools.mkdir()
real = shutil.which("apt-get")
(tools / "apt-get").write_text(f'#!/bin/sh\ncase "$*" in update*|*" update") exit 0;; *upgrade*) exit 0;; esac\nexec {real or "false"} "$@"\n')
(tools / "apt-get").chmod(0o755)
os.environ["PATH"] = f"{tools}:{os.environ['PATH']}"


def lines(self, argv, env, job):
    if "search" in argv:
        yield from (f"{p} - {text}\n" for p, (_, text) in catalog.KNOWN.items())
    else:
        for p in catalog.KNOWN:
            yield from (f"Package: {p}\n", "Version: 1\n", f"Size: {len(p) * 900000}\n", "Installed-Size: 9000\n", "Section: misc\n", f"Depends: {'libc6' if p in ('mc', 'ncdu', 'ffmpeg', 'yt-dlp') else 'libgtk-3-0'}\n", "\n")


catalog.Catalog._lines = lines
platform = DirectPlatform(base)
root, state = config.prepare(platform)
for i, color in enumerate(["#c2553d", "#3d7ec2", "#4a9a5f"], 1):
    Image.new("RGB", (1200, 800), color).save(root / f"Bilder/Foto {i}.jpg")
# PDF ohne eingebettete Schrift: prüft, dass pdf.js seine Schriften lokal findet.
text = b"BT /F 60 Tf 60 700 Td (Hallo TabDesk) Tj ET"
page = b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 5 0 R/Resources<</Font<</F<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>>>"
objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Count 2/Kids[3 0 R 4 0 R]>>", page, page,
           b"<</Length %d>>stream\n%s\nendstream" % (len(text), text)]
pdf = b"%PDF-1.4\n"
offsets = []
for n, content in enumerate(objects, 1):
    offsets.append(len(pdf))
    pdf += b"%d 0 obj\n%s\nendobj\n" % (n, content)
xref = len(pdf)
pdf += b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % o for o in offsets)
pdf += b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % xref
(root / "Dokumente/Anleitung.pdf").write_bytes(pdf)
(root / "Dokumente/Notizen.txt").write_text("Grüße aus TabDesk\n" * 20, "utf-8")
(root / "Dokumente/Tabelle.xlsx").write_bytes(b"PK\0\1")
with wave.open(str(root / "Musik/Ton.wav"), "wb") as w:
    w.setparams((1, 2, 8000, 8000, "NONE", ""))
    w.writeframes(b"\0\0" * 8000)
with zipfile.ZipFile(root / "Downloads/paket.zip", "w") as z:
    z.writestr("lies mich.txt", "Hallo")
(root / "Ergebnisse/Viele").mkdir()
for i in range(450):
    (root / f"Ergebnisse/Viele/Datei {i}.txt").write_text("x")
# Nachgebautes GitHub mit einem kleinen Programm.
api.Programs = functools.partial(api.Programs, github=str(base / "github"), fetch=lambda url: None)
demo = base / "github/ich/bild-info"
demo.mkdir(parents=True)
(demo / "main.py").write_text('''"""Zeigt Angaben zu einem Bild."""
import argparse, os, time
p = argparse.ArgumentParser()
p.add_argument("bild", help="Path to the image")
p.add_argument("--art", choices=["kurz", "lang"], default="kurz", help="Wie ausführlich")
p.add_argument("--warten", action="store_true", help="Wartet am Ende")
if __name__ == "__main__":
    a = p.parse_args()
    print("Bild:", a.bild, os.path.getsize(a.bild) > 0, a.art)
    open("bericht.txt", "w").write("ok")
    if a.warten:
        print("Name?", end=" ", flush=True)
        print("Hallo", input())
        time.sleep(600)
''')
broken = demo.parent / "abbruch"
broken.mkdir()
(broken / "main.py").write_text("import sys\nprint(\"ModuleNotFoundError: No module named 'yaml'\")\nsys.exit(1)\n")
(broken / ".env.example").write_text("# Zugang zum Dienst\nMEIN_API_KEY=your-key\nPORT=3000\n")
for folder in (demo, broken):
    git = ["git", "-C", str(folder), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "x"], check=True)
print(root, flush=True)
print(f"http://127.0.0.1:{port}/#start={Auth(state).new_code()}", flush=True)
cli.serve(platform)
