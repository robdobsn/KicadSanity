"""Small machine-local memory that is not configuration (things KiCadSanity has learned).

Currently: footprint swaps KiCad refused, per project, so plans do not re-try them every time
(each try runs KiCad several times). Lives beside the local configuration; safe to delete.
"""

from __future__ import annotations

import json
from pathlib import Path

from .config import config_dir

STATE_FILE = "state.json"


def _path() -> Path:
    return config_dir() / STATE_FILE


def _load() -> dict:
    try:
        return json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _still_true(why: str) -> bool:
    """Pads that do not line up stay that way whatever happens to the board. A refusal by
    KiCad's design-rule check is about the board as it WAS."""
    return "do not line up" in why


def refused_swaps(project_file: Path, layout_stamp: str = "") -> dict[str, str]:
    """Swaps refused before. With ``layout_stamp`` (``Board.layout_stamp``): only the ones that
    still hold - a design-rule refusal learned on a differently laid-out board is left out, so
    that a plan tries it again. Seen for real: 'CN5 refused: courtyards overlap C2' kept being
    repeated after C2 had been moved away."""
    found = dict(_load().get("refused_swaps", {}).get(str(project_file.resolve()), {}))
    if not layout_stamp:
        return found
    stale = out_of_date_refusals(project_file, layout_stamp)
    return {k: why for k, why in found.items() if k not in stale}


def out_of_date_refusals(project_file: Path, layout_stamp: str) -> set[str]:
    """Keys of refusals learned when the board was laid out differently from now."""
    key = str(project_file.resolve())
    data = _load()
    learned_on = data.get("refused_layout", {}).get(key, {})
    return {
        k
        for k, why in data.get("refused_swaps", {}).get(key, {}).items()
        if not _still_true(why) and learned_on.get(k, "") != layout_stamp
    }


def remember_refused_swaps(
    project_file: Path,
    refusals: dict[str, str],
    layout_stamp: str = "",
    fitted: set[str] | frozenset[str] = frozenset(),
) -> None:
    """``fitted``: swaps whose pads did line up when tried again - a refusal for 'do not line
    up' kept for one of them was wrong (U1 on sound-main, 2026-11-13) and is dropped."""
    key = str(project_file.resolve())
    data = _load()
    known = data.get("refused_swaps", {}).get(key, {})
    wrong = [k for k in fitted if _still_true(known.get(k, ""))]
    if not refusals and not wrong:
        return
    for k in wrong:
        del known[k]
    data.setdefault("refused_swaps", {}).setdefault(key, {}).update(refusals)
    if layout_stamp:
        data.setdefault("refused_layout", {}).setdefault(key, {}).update(
            dict.fromkeys(refusals, layout_stamp)
        )
    _save(data)


def _save(data: dict) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def accepted_decisions(project_file: Path) -> dict[str, str]:
    """Findings a person chose to live with: decision key -> the note they left."""
    return dict(_load().get("accepted", {}).get(str(project_file.resolve()), {}))


def accept_decision(project_file: Path, key: str, note: str = "") -> None:
    data = _load()
    data.setdefault("accepted", {}).setdefault(str(project_file.resolve()), {})[key] = note
    _save(data)


def reopen_decision(project_file: Path, key: str) -> None:
    data = _load()
    if data.get("accepted", {}).get(str(project_file.resolve()), {}).pop(key, None) is not None:
        _save(data)


def forget_refused_swaps(project_file: Path) -> None:
    data = _load()
    if data.get("refused_swaps", {}).pop(str(project_file.resolve()), None) is not None:
        _path().write_text(json.dumps(data, indent=2), encoding="utf-8")
