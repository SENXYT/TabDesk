"""Läuft in Debian, wenn der Linux-Desktop nicht startet: Welche Schicht hängt?

Baut dieselben Verbindungen auf wie jedes Fensterprogramm, eine nach der anderen. Bleibt es stehen,
nennt die letzte Zeile den Schuldigen. Braucht nur Python und wird als Text übergeben.
"""

import ctypes
import os
import signal
import sys
import time

begin = time.monotonic()


def where(number, libc=ctypes.CDLL(None)):
    """Hängt ein Schritt, zeigt das die Stelle im fremden Programmcode."""
    stack = (ctypes.c_void_p * 60)()
    os.write(1, "Prüfung: hängt hier:\n".encode())
    libc.backtrace_symbols_fd(stack, libc.backtrace(stack, 60), 1)


# Läuft auch, während das Programm in einer fremden Bibliothek feststeckt. Ein Python-Signal käme dort nie an.
handler = ctypes.CFUNCTYPE(None, ctypes.c_int)(where)
ctypes.CDLL(None).signal(signal.SIGALRM, handler)


def step(name, action):
    print(f"Prüfung: {name} …", flush=True)
    signal.alarm(12)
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


def graphics():
    """Lädt den 3D-Treiber und fragt ihn nach seinem Namen, wie GTK es beim Start tut."""
    x, gl = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libGL.so.1")
    x.XOpenDisplay.restype = gl.glXQueryServerString.restype = ctypes.c_void_p
    display = ctypes.c_void_p(x.XOpenDisplay(None))
    if not gl.glXQueryExtension(display, None, None):
        return "nicht verfügbar"
    count = ctypes.c_int()
    gl.glXGetFBConfigs.restype = ctypes.c_void_p
    return "ok" if gl.glXGetFBConfigs(display, 0, ctypes.byref(count)) and count.value else "nicht verfügbar"


def gtk():
    return "ok" if ctypes.CDLL("libgtk-3.so.0").gtk_init_check(None, None) else "abgelehnt"


STEPS = {"anzeige": ("Verbindung zur Anzeige", x11), "speicher": ("Gemeinsamer Speicher", shared_memory), "dbus": ("D-Bus", dbus), "gtk": ("GTK", gtk), "3d": ("3D-Grafik", graphics)}
for wanted in sys.argv[1:] or STEPS:
    step(*STEPS[wanted])
