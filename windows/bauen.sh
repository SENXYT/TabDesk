#!/usr/bin/env bash
# Baut die kleinen Windows-Hilfsprogramme von TabDesk neu. Nötig sind mingw-w64, mono-mcs und zig (pip install ziglang).
set -eu
cd "$(dirname "$0")"
zig=${ZIG:-python3 -m ziglang}
$zig cc -target aarch64-windows-gnu -Os -s -Wl,--subsystem,windows leiste.c -o leiste.exe -lgdi32 -lshell32 -luser32
x86_64-w64-mingw32-gcc -Os -s -static pruefung.c -o pruefung64.exe
i686-w64-mingw32-gcc -Os -s -static pruefung.c -o pruefung32.exe
mcs -platform:x86 -optimize -out:net32.exe net32.cs
rm -f ./*.pdb
$zig cc -target aarch64-linux-musl -Os -s -shared -fPIC -nostdlib -Wl,-z,max-page-size=16384 -Wl,-soname,sprache.so -o sprache.so sprache.c
