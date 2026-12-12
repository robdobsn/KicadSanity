"""Open things in KiCad or the file manager. Processes are started detached and not waited on."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from .kicadenv import KiCadEnv


def _spawn(cmd: list[str]) -> None:
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                    "stderr": subprocess.DEVNULL, "close_fds": True}  # fmt: skip
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)  # noqa: S603 - fixed executables from the KiCad install


def command_for(env: KiCadEnv, target: Path) -> list[str]:
    """The KiCad program that opens ``target``: project manager, schematic or board editor."""
    suffix = target.suffix.lower()
    exe = {".kicad_pro": "kicad", ".kicad_sch": "eeschema", ".kicad_pcb": "pcbnew"}.get(suffix)
    if exe is None:
        raise ValueError(f"no KiCad program is associated with {target.name}")
    return [str(env.install.exe(exe)), str(target)]


def open_in_kicad(env: KiCadEnv, target: Path) -> None:
    if not target.is_file():
        raise FileNotFoundError(target)
    _spawn(command_for(env, target))


def open_kicad(env: KiCadEnv) -> None:
    """The KiCad project manager, from which the symbol and footprint editors are one click away."""
    _spawn([str(env.install.exe("kicad"))])


def reveal(path: Path) -> None:
    """Show a file or folder in the system file manager."""
    if not path.exists():
        raise FileNotFoundError(path)
    if sys.platform == "win32":
        if path.is_dir():
            os.startfile(path)  # noqa: S606
        else:  # Explorer wants /select and the path as ONE argument, quoted as a unit;
            # a list makes Popen quote it differently and Explorer opens nothing
            subprocess.Popen(f'explorer /select,"{path}"', close_fds=True)  # noqa: S602
    elif sys.platform == "darwin":
        _spawn(["open", "-R", str(path)] if path.is_file() else ["open", str(path)])
    else:
        _spawn(["xdg-open", str(path if path.is_dir() else path.parent)])
