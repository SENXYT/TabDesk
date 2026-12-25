"""Alles Geräteabhängige liegt hier. Der Rest von TabDesk kennt nur `Platform`."""

from __future__ import annotations

import os

from .base import Platform
from .linux import LinuxPlatform
from .termux import TermuxPlatform


def detect() -> Platform:
    if os.environ.get("TABDESK_PLATFORM") == "linux":
        return LinuxPlatform()
    if TermuxPlatform.is_current():
        return TermuxPlatform()
    return LinuxPlatform()


__all__ = ["Platform", "LinuxPlatform", "TermuxPlatform", "detect"]
