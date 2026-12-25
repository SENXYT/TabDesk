import io
import os
import shutil
import subprocess
import tarfile
import zipfile

import pytest

from tabdesk.errors import UserError
from tabdesk.files import TEMP_PREFIX, clean_name, safe_name


def names(client, path, **kw):
    return sorted(e["name"] for e in client.get("/api/files", path=path, **kw).json["entries"])


BAD_PATHS = ["/../x", "/Bilder/../../x", "..", "Bilder", "", "/Bilder/\0", "/..", "/.Papierkorb", "/.papierkorb/x", "//.Papierkorb", "/./.Papierkorb"]


@pytest.mark.parametrize("bad", BAD_PATHS)
def test_paths_outside_are_refused_everywhere(client, root, bad):
    (root.parent / "x").write_text("geheim")
    (root / "ok.txt").write_text("ok")
    (root / ".Papierkorb").mkdir(exist_ok=True)
    answers = [
        client.get("/api/files", path=bad), client.get("/api/search", path=bad, q="x"), client.get("/api/details", path=bad),
        client.get("/api/text", path=bad), client.post("/api/mkdir", path=bad, name="n"), client.post("/api/rename", path=bad, name="n"),
        client.post("/api/transfer", op="copy", items=[bad], dest="/"), client.post("/api/transfer", op="move", items=["/ok.txt"], dest=bad),
        client.post("/api/delete", items=[bad]), client.post("/api/extract", path=bad), client.post("/api/pick", paths=[bad]),
        client.post("/api/open-external", path=bad),
        client.http.post("/api/upload", query_string={"dir": bad, "name": "n"}, data=b"x", headers=client.headers),
    ]
    assert [a.status_code for a in answers] == [403] * len(answers)
    assert (root.parent / "x").read_text() == "geheim"


@pytest.mark.parametrize("bad", [None, 5, [], {}])
def test_wrong_types_do_not_crash(client, bad):
    for path, key in (("/api/mkdir", "path"), ("/api/rename", "path"), ("/api/delete", "items"), ("/api/pick", "paths"), ("/api/extract", "path")):
        assert 400 <= client.post(path, **{key: bad}).status_code < 500
    assert client.post("/api/transfer", op="copy", items=[bad], dest="/").status_code == 403


def test_symlinks_out_of_the_folder_are_hidden_and_refused(client, root):
    (root.parent / "geheim").mkdir()
    (root.parent / "geheim/a.txt").write_text("x")
    os.symlink(root.parent / "geheim", root / "link")
    assert "link" not in names(client, "/")
    assert client.get("/api/files", path="/link").status_code == 403
    assert client.get("/api/text", path="/link/a.txt").status_code == 403


def test_names():
    for bad in ("", " ", ".", "..", "a/b", "a\\b", "a:b", "a?", "a\nb", "x" * 241, ".Papierkorb", ".papierkorb", None, 3, "\ud800"):
        with pytest.raises(UserError):
            clean_name(bad)
    assert clean_name("  Übung ü.txt ") == "Übung ü.txt"
    assert clean_name("$(rm -rf) ; `id` '.txt") == "$(rm -rf) ; `id` '.txt"
    assert safe_name("a:b?.txt") == "a_b_.txt"
    assert safe_name("..") == "unbenannt"
    assert len(safe_name("ä" * 300 + ".jpg").encode()) <= 200 and safe_name("ä" * 300 + ".jpg").endswith(".jpg")


def test_create_rename_and_conflicts(client, root):
    assert client.post("/api/mkdir", path="/Bilder", name="Urlaub").status_code == 200
    again = client.post("/api/mkdir", path="/Bilder", name="Urlaub")
    assert again.status_code == 409 and again.json["hint"]
    (root / "Bilder/a.txt").write_text("a")
    (root / "Bilder/b.txt").write_text("b")
    assert client.post("/api/rename", path="/Bilder/a.txt", name="b.txt").status_code == 409
    assert client.post("/api/rename", path="/Bilder/a.txt", name="A.txt").status_code == 200
    assert client.post("/api/rename", path="/Bilder/A.txt", name="../x").status_code == 400


def test_standard_folders_stay(client, root):
    for call in (client.post("/api/delete", items=["/Bilder"]), client.post("/api/rename", path="/Bilder", name="x"),
                 client.post("/api/transfer", op="move", items=["/Bilder"], dest="/Musik"), client.post("/api/delete", items=["/"])):
        assert call.status_code == 403
    assert (root / "Bilder").is_dir()


def test_copy_and_move(client, root):
    (root / "Bilder/U").mkdir()
    (root / "Bilder/U/a.jpg").write_bytes(b"x" * 3_000_000)
    os.utime(root / "Bilder/U/a.jpg", (1_000_000, 1_000_000))
    job = client.job(client.post("/api/transfer", op="copy", items=["/Bilder/U"], dest="/Musik"))
    assert job["state"] == "done" and job["total"] == job["done"] == 3_000_000
    assert (root / "Musik/U/a.jpg").stat().st_mtime == 1_000_000
    client.job(client.post("/api/transfer", op="move", items=["/Musik/U"], dest="/Videos"))
    assert not (root / "Musik/U").exists() and (root / "Videos/U/a.jpg").exists()
    # Am selben Ort kopieren ergibt ein Duplikat.
    client.job(client.post("/api/transfer", op="copy", items=["/Videos/U"], dest="/Videos"))
    assert (root / "Videos/U (2)/a.jpg").exists()
    into_self = client.post("/api/transfer", op="move", items=["/Videos/U"], dest="/Videos/U")
    assert into_self.status_code == 400


def test_transfer_conflict_choices(client, root):
    (root / "Bilder/a.txt").write_text("neu")
    (root / "Musik/a.txt").write_text("alt")
    ask = client.post("/api/transfer", op="copy", items=["/Bilder/a.txt"], dest="/Musik")
    assert ask.status_code == 409 and ask.json["code"] == "conflict" and ask.json["names"] == ["a.txt"]
    client.job(client.post("/api/transfer", op="copy", items=["/Bilder/a.txt"], dest="/Musik", conflict="skip"))
    assert (root / "Musik/a.txt").read_text() == "alt" and len(names(client, "/Musik")) == 1
    client.job(client.post("/api/transfer", op="copy", items=["/Bilder/a.txt"], dest="/Musik", conflict="keep"))
    assert (root / "Musik/a (2).txt").read_text() == "neu"
    client.job(client.post("/api/transfer", op="move", items=["/Bilder/a.txt"], dest="/Musik", conflict="replace"))
    assert (root / "Musik/a.txt").read_text() == "neu"
    # Ersetztes landet im Papierkorb, nichts geht verloren.
    trash = client.get("/api/trash").json["items"]
    assert [i["from"] for i in trash] == ["/Musik/a.txt"]


def test_replace_never_removes_a_standard_folder(client, root):
    (root / "Musik/Bilder").mkdir()
    (root / "Bilder/wichtig.txt").write_text("x")
    client.job(client.post("/api/transfer", op="move", items=["/Musik/Bilder"], dest="/", conflict="replace"))
    assert (root / "Bilder/wichtig.txt").exists() and (root / "Bilder (2)").is_dir()


def test_failed_copy_leaves_nothing_behind(client, root, monkeypatch):
    (root / "Bilder/U").mkdir()
    (root / "Bilder/U/a").write_bytes(b"x")

    def full(*a):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr("tabdesk.files.os.replace", full)
    job = client.job(client.post("/api/transfer", op="copy", items=["/Bilder/U"], dest="/Musik"))
    assert job["state"] == "error" and job["error"]["code"] == "no_space" and job["error"]["hint"]
    assert list((root / "Musik").iterdir()) == []


def test_trash_restore_and_purge(client, root):
    (root / "Bilder/U").mkdir()
    (root / "Bilder/U/a.txt").write_text("a")
    ids = client.post("/api/delete", items=["/Bilder/U/a.txt"]).json["ids"]
    client.post("/api/delete", items=["/Bilder/U"])
    assert ".Papierkorb" not in names(client, "/", hidden=1)
    assert (root / ".Papierkorb/.nomedia").exists()
    # Der alte Ordner wird bei Bedarf neu angelegt.
    assert client.post("/api/trash/restore", ids=ids).json["paths"] == ["/Bilder/U/a.txt"]
    rest = [i["id"] for i in client.get("/api/trash").json["items"]]
    assert len(rest) == 1
    for confirm in (None, False, "ja", 1):
        assert client.post("/api/trash/purge", ids=rest, confirm=confirm).status_code == 400
    assert client.post("/api/trash/purge", ids=["../../Bilder"], confirm=True).status_code == 404
    assert client.post("/api/trash/purge", ids=rest, confirm=True).json["count"] == 1
    assert client.get("/api/trash").json["items"] == []


def test_restore_does_not_overwrite(client, root):
    (root / "a.txt").write_text("alt")
    ids = client.post("/api/delete", items=["/a.txt"]).json["ids"]
    (root / "a.txt").write_text("neu")
    assert client.post("/api/trash/restore", ids=ids).json["paths"] == ["/a (2).txt"]
    assert (root / "a.txt").read_text() == "neu"


def test_restore_with_manipulated_info_stays_inside(client, root):
    (root / "a.txt").write_text("a")
    (item,) = client.post("/api/delete", items=["/a.txt"]).json["ids"]
    (root / ".Papierkorb" / item / "info.json").write_text('{"name":"a.txt","from":"/../../boese/a.txt","deleted":1}')
    assert client.post("/api/trash/restore", ids=[item]).json["paths"] == ["/a.txt"]


def test_search_and_hidden(client, root):
    (root / "Bilder/Tief/Er").mkdir(parents=True)
    (root / "Bilder/Tief/Er/Sommer Fest 2024.jpg").write_bytes(b"")
    (root / "Bilder/.versteckt").write_text("")
    found = client.get("/api/search", path="/", q="fest SOMMER").json["entries"]
    assert [e["path"] for e in found] == ["/Bilder/Tief/Er/Sommer Fest 2024.jpg"]
    assert ".versteckt" not in names(client, "/Bilder") and ".versteckt" in names(client, "/Bilder", hidden=1)


def test_text_preview(client, root):
    (root / "u.txt").write_text("Grüße", "utf-8")
    (root / "w.txt").write_bytes("Grüße".encode("cp1252"))
    (root / "b.txt").write_bytes(b"\0\1\2")
    (root / "l.txt").write_text("ä" * 700_000, "utf-8")
    assert client.get("/api/text", path="/u.txt").json.items() >= {"text": "Grüße", "truncated": False, "encoding": "utf-8", "eol": "\n"}.items()
    assert client.get("/api/text", path="/w.txt").json["text"] == "Grüße"
    assert client.get("/api/text", path="/b.txt").status_code == 415
    long = client.get("/api/text", path="/l.txt").json
    assert long["truncated"] and set(long["text"]) == {"ä"}


def test_text_editor_saves_safely(client, root):
    def save(path, **body):
        return client.http.put("/api/text", json={"path": path, **body}, headers=client.headers)

    file = client.post("/api/text", path="/Dokumente", name="Neu.txt").json["path"]
    assert file == "/Dokumente/Neu.txt" and client.post("/api/text", path="/Dokumente", name="Neu.txt").json["code"] == "exists"
    first = client.get("/api/text", path=file).json
    saved = save(file, text="Grüße\n", stamp=first["stamp"], encoding="utf-8", eol="\n").json
    assert (root / "Dokumente/Neu.txt").read_text("utf-8") == "Grüße\n"
    assert save(file, text="x", stamp=first["stamp"]).json["code"] == "changed", "zwischendurch geändert"
    assert save(file, text="y", stamp=saved["stamp"]).status_code == 200 and save(file, text="z", stamp=None).status_code == 200
    # Zeilenenden und Kodierung einer Windows-Datei bleiben, bis ein Zeichen nicht mehr passt.
    (root / "w.txt").write_bytes("Grüße\r\nEnde".encode("cp1252"))
    old = client.get("/api/text", path="/w.txt").json
    assert (old["encoding"], old["eol"]) == ("cp1252", "\r\n")
    new = save("/w.txt", text="Grüße\nNeu", stamp=old["stamp"], encoding="cp1252", eol="\r\n").json
    assert (root / "w.txt").read_bytes() == "Grüße\r\nNeu".encode("cp1252")
    assert save("/w.txt", text="日本", stamp=new["stamp"], encoding="cp1252").json["encoding"] == "utf-8"
    for bad in ("/../x", "/.Papierkorb/x", "/Bilder", "/fehlt.txt"):
        assert save(bad, text="x", stamp=None).status_code >= 400, bad
    assert not [n for n in os.listdir(root) if n.startswith(TEMP_PREFIX)]


SEVEN = shutil.which("7zz") or shutil.which("7z")


@pytest.mark.skipif(not SEVEN, reason="7-Zip fehlt")
def test_7z_and_passwords(client, root, tmp_path):
    source = tmp_path / "quelle"
    (source / "Unter").mkdir(parents=True)
    (source / "Unter/Grüße.txt").write_text("hallo")
    (source / "a:b?.txt").write_text("name")
    (source / "link").symlink_to("/etc/passwd")
    pack = lambda name, *args: subprocess.run([SEVEN, "a", "-bd", *args, str(root / name), "."], cwd=source, check=True, capture_output=True)  # noqa: E731
    pack("p.7z", "-snl")
    pack("geheim.7z", "-pabc", "-mhe=on")
    pack("aes.zip", "-pabc", "-mem=AES256")
    assert client.job(client.post("/api/extract", path="/p.7z"))["result"] == "/p"
    assert sorted(p.relative_to(root / "p").as_posix() for p in (root / "p").rglob("*") if p.is_file()) == ["Unter/Grüße.txt", "a_b_.txt"]
    assert not (root / "p/link").is_symlink()
    for name in ("geheim.7z", "aes.zip"):
        assert client.job(client.post("/api/extract", path=f"/{name}"))["error"]["code"] == "encrypted"
        wrong = client.job(client.post("/api/extract", path=f"/{name}", password="falsch"))
        assert wrong["error"]["code"] == "encrypted" and "stimmt nicht" in wrong["error"]["error"]
        done = client.job(client.post("/api/extract", path=f"/{name}", password="abc"))["result"]
        assert (root / done.strip("/") / "Unter/Grüße.txt").read_text() == "hallo"
    data = (root / "p.7z").read_bytes()
    (root / "kaputt.7z").write_bytes(data[: len(data) // 2])
    assert client.job(client.post("/api/extract", path="/kaputt.7z"))["error"]["code"] == "broken_archive"
    assert not (root / "kaputt").exists() and not list((tmp_path / "state").glob("entpacken-*"))


def test_7z_without_tool_explains(client, root, platform, monkeypatch):
    (root / "x.7z").write_bytes(b"7z\xbc\xaf\x27\x1c")
    monkeypatch.setattr(type(platform), "seven_zip", lambda self: None)
    assert client.job(client.post("/api/extract", path="/x.7z"))["error"]["code"] == "no_tool"


def upload(client, name, data, **kw):
    return client.http.post("/api/upload", query_string={"dir": "/Downloads", "name": name}, data=data, headers=client.headers, **kw)


def test_upload(client, root, parts):
    assert upload(client, "foto.jpg", b"1").json["path"] == "/Downloads/foto.jpg"
    assert upload(client, "foto.jpg", b"2").json["path"] == "/Downloads/foto (2).jpg"
    assert upload(client, "../../x:y.txt", b"3").json["path"] == "/Downloads/x_y.txt"
    assert (root / "Downloads/foto.jpg").read_bytes() == b"1"
    with pytest.raises(UserError):  # Verbindung bricht nach 3 von 10 Bytes ab
        parts["store"].save_upload("/Downloads", "halb.bin", io.BytesIO(b"abc"), 10)
    assert not [n for n in os.listdir(root / "Downloads") if "halb" in n or n.startswith(TEMP_PREFIX)]


def test_video_seeking(client, root):
    (root / "v.mp4").write_bytes(bytes(range(100)))
    link = next(e for e in client.get("/api/files", path="/").json["entries"] if e["name"] == "v.mp4")["raw"]
    part = client.http.get(link, headers={**client.headers, "Range": "bytes=10-19"})
    assert part.status_code == 206 and part.data == bytes(range(10, 20)) and part.content_type == "video/mp4"


def test_thumbnails(client, root):
    from PIL import Image

    Image.new("RGB", (2000, 1000), "red").save(root / "Bilder/a.jpg")
    (root / "Bilder/kaputt.jpg").write_bytes(b"nichts")
    entries = {e["name"]: e for e in client.get("/api/files", path="/Bilder").json["entries"]}
    ok = client.http.get(entries["a.jpg"]["thumb"], headers=client.headers)
    assert ok.status_code == 200 and Image.open(io.BytesIO(ok.data)).size == (320, 160)
    assert client.http.get(entries["kaputt.jpg"]["thumb"], headers=client.headers).status_code == 404


def test_unzip(client, root):
    with zipfile.ZipFile(root / "Downloads/paket.zip", "w") as z:
        z.writestr("innen/gut.txt", "gut")
        z.writestr("../../boese.txt", "x")
        z.writestr("/absolut.txt", "x")
        z.writestr("a:b.txt", "x")
        link = zipfile.ZipInfo("link")
        link.external_attr = 0o120777 << 16
        z.writestr(link, "/etc/passwd")
    job = client.job(client.post("/api/extract", path="/Downloads/paket.zip"))
    assert job["result"] == "/Downloads/paket"
    files = sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())
    assert files == ["Downloads/paket.zip", "Downloads/paket/a_b.txt", "Downloads/paket/absolut.txt", "Downloads/paket/innen/gut.txt"]
    assert not (root.parent / "boese.txt").exists()


def test_untar_skips_links_and_escapes(client, root):
    with tarfile.open(root / "Downloads/p.tar.gz", "w:gz") as t:
        def add(name, data=b"x", **kw):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            for k, v in kw.items():
                setattr(info, k, v)
            t.addfile(info, io.BytesIO(data))
        add("gut/a.txt")
        add("../boese.txt")
        add("sym", b"", type=tarfile.SYMTYPE, linkname="/etc")
        add("sym/x.txt")
    assert client.job(client.post("/api/extract", path="/Downloads/p.tar.gz"))["result"] == "/Downloads/p"
    assert not (root / "Downloads/p/sym").is_symlink()
    assert (root / "Downloads/p/gut/a.txt").exists() and not (root / "Downloads/boese.txt").exists()


def test_bad_archives_explain_themselves(client, root):
    with zipfile.ZipFile(root / "k.zip", "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("a", b"abc" * 9999)
    data = bytearray((root / "k.zip").read_bytes())
    data[40:60] = b"\xff" * 20
    (root / "k.zip").write_bytes(data)
    (root / "x.zip").write_bytes(b"kein zip")
    (root / "x.rar").write_bytes(b"Rar!")
    for name in ("k.zip", "x.zip", "x.rar"):
        job = client.job(client.post("/api/extract", path=f"/{name}"))
        assert job["state"] == "error" and job["error"]["hint"], name
    assert names(client, "/") == sorted(["Bilder", "Dokumente", "Downloads", "Ergebnisse", "Musik", "Videos", "k.zip", "x.rar", "x.zip"])


def test_pick_gives_debian_paths(client, root):
    (root / "Bilder/Mein Foto.jpg").write_bytes(b"")
    assert client.post("/api/pick", paths=["/Bilder/Mein Foto.jpg", "/"]).json["paths"] == ["/TabDesk/Bilder/Mein Foto.jpg", "/TabDesk"]


def test_settings_accept_only_known_values(client):
    saved = client.http.put("/api/settings", json={"theme": "dark", "view": "<x>", "neu": 1, "scale": [1]}, headers=client.headers).json
    assert saved["theme"] == "dark" and saved["view"] == "grid" and "neu" not in saved and saved["scale"] == 1
    assert client.get("/api/info").json["settings"]["theme"] == "dark"


def test_details_counts_folder_size(client, root):
    (root / "Bilder/a").write_bytes(b"x" * 10)
    (root / "Bilder/U").mkdir()
    (root / "Bilder/U/b").write_bytes(b"x" * 5)
    info = client.get("/api/details", path="/Bilder").json
    assert info["size"] == 15 and info["count"] == 2


def test_leftover_temp_files_are_cleaned(parts, root):
    (root / f"Bilder/{TEMP_PREFIX}abc").write_text("x")
    parts["store"].clean_temp()
    assert list((root / "Bilder").iterdir()) == []
