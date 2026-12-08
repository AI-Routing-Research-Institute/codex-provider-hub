"""Give an independently relaunched frozen application its own bootloader state."""
from __future__ import annotations

import os
import sys


def independent_process_environment() -> dict[str, str]:
    environment = os.environ.copy()
    if getattr(sys, "frozen", False):
        # PyInstaller otherwise treats the same executable as a worker sharing
        # our _MEI directory. That directory belongs to the exiting bootloader.
        environment["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return environment


def restart_owner_pid() -> int:
    if (sys.platform == "win32" and getattr(sys, "frozen", False)
            and os.environ.get("_PYI_PARENT_PROCESS_LEVEL") == "1"):
        return os.getppid()  # onefile supervisor owns temporary-directory cleanup
    return os.getpid()
