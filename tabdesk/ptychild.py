"""Startet ein Programm mit eigenem Terminal.

Eigener kleiner Prozess, weil Code zwischen fork und exec in einem Server mit
vielen Threads hängen bleiben kann. Die neue Sitzung legt schon Popen an.
"""

import fcntl
import os
import sys
import termios

if __name__ == "__main__":
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    os.umask(0o022)
    try:
        os.execvp(sys.argv[1], sys.argv[1:])
    except OSError as exc:
        print(f"Das Programm konnte nicht gestartet werden: {exc.strerror}", flush=True)
        os._exit(127)
