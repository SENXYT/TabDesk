"""Testumgebung ohne Debian: Befehle laufen direkt auf dem Rechner."""

import os
import sys
from pathlib import Path

from tabdesk.platforms import LinuxPlatform


class DirectPlatform(LinuxPlatform):
    def __init__(self, base: Path):
        self.base = base
        self.guest_programs = str(base / "programme")
        self.guest_files = str(self.files_root())

    def container_rootfs(self):
        return None

    def programs_dir(self):
        return self.base / "programme"

    def guest_python(self):
        return f"3.{sys.version_info[1]}"

    def debian_command(self, argv, cwd="", env=None):
        keep = [f"{k}={v}" for k, v in os.environ.items() if k in ("PATH", "HOME", "HTTPS_PROXY", "SSL_CERT_FILE")]
        return ["env", "-i", f"--chdir={cwd or self.guest_files}", *keep, "TERM=xterm-256color", *(f"{k}={v}" for k, v in (env or {}).items()), *argv]
