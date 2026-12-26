"""Testumgebung ohne Debian: Befehle laufen direkt auf dem Rechner."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from tabdesk.platforms import LinuxPlatform


class DirectPlatform(LinuxPlatform):
    def __init__(self, base: Path):
        self.base = base
        self.guest_programs = str(base / "programme")
        self.guest_files = str(self.files_root())
        self.guest_home = str(base / "home")
        (base / "home").mkdir(exist_ok=True)
        # Tests laufen gleichzeitig, jeder braucht seinen eigenen Bildschirm.
        self.display = 100 + os.getpid() % 800

    def container_rootfs(self):
        return None

    def programs_dir(self):
        return self.base / "programme"

    def debian_home(self):
        return self.base / "home"

    def debian_has(self, *programs):
        return all(shutil.which(p) for p in programs)

    def debian_german(self):
        return "de_DE.utf8" in subprocess.run(["locale", "-a"], capture_output=True, text=True).stdout

    def guest_python(self):
        return f"3.{sys.version_info[1]}"

    def debian_command(self, argv, cwd="", env=None, mode=""):
        keep = [f"{k}={v}" for k, v in os.environ.items() if k in ("PATH", "HTTPS_PROXY", "SSL_CERT_FILE")]
        keep.append(f"HOME={self.guest_home}")
        return ["env", "-i", f"--chdir={cwd or self.guest_files}", *keep, "TERM=xterm-256color", *(f"{k}={v}" for k, v in (env or {}).items()), *argv]
