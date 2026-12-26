"""Läuft in Debian, wenn der Linux-Desktop nicht startet: Welche Schicht hängt?

Baut dieselben Verbindungen auf wie jedes Fensterprogramm, eine nach der anderen. Bleibt es stehen,
nennt die letzte Zeile den Schuldigen. Braucht nur Python und wird als Text übergeben.
"""

import ctypes
import os
import time

begin = time.monotonic()


def step(name, action):
    print(f"Prüfung: {name} …", flush=True)
    try:
        result = action()
    except Exception as exc:
        result = f"Fehler: {exc}"
    print(f"Prüfung: {name}: {result} ({time.monotonic() - begin:.1f} s)", flush=True)


def x11():
    lib = ctypes.CDLL("libX11.so.6")
    lib.XOpenDisplay.restype = ctypes.c_void_p
    return "ok" if lib.XOpenDisplay(None) else "abgelehnt"


def shared_memory():
    lib = ctypes.CDLL(None, use_errno=True)
    lib.shmat.restype = ctypes.c_void_p
    number = lib.shmget(0, 65536, 0o1600)
    if number < 0:
        return f"nicht verfügbar ({os.strerror(ctypes.get_errno())})"
    address = lib.shmat(number, None, 0)
    lib.shmctl(number, 0, None)
    return "ok" if address not in (None, ctypes.c_void_p(-1).value) else "nicht verfügbar"


def dbus():
    lib = ctypes.CDLL("libgio-2.0.so.0")
    lib.g_bus_get_sync.restype = ctypes.c_void_p
    return "ok" if lib.g_bus_get_sync(2, None, None) else "abgelehnt"


def gtk():
    return "ok" if ctypes.CDLL("libgtk-3.so.0").gtk_init_check(None, None) else "abgelehnt"


step("Verbindung zur Anzeige", x11)
step("Gemeinsamer Speicher", shared_memory)
step("D-Bus", dbus)
step("GTK", gtk)
