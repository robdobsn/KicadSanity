"""Run KiCad's own ERC and DRC through ``kicad-cli`` and summarise the JSON reports.

KiCad is the authority on electrical and design rules; KiCadSanity only counts and relays.
Reports are written to a temp folder - nothing is written next to the project.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .kicadenv import KiCadEnv

_MISSING_FONT = re.compile(r"Font '([^']+)' not found")


@dataclass
class RuleReport:
    tool: str  # "erc" | "drc"
    ok: bool
    by_type: dict[str, int] = field(default_factory=dict)
    by_severity: dict[str, int] = field(default_factory=dict)
    unconnected: int = 0
    parity_by_type: dict[str, int] = field(default_factory=dict)  # DRC schematic parity
    error: str = ""
    missing_fonts: list[str] = field(default_factory=list)  # KiCad substituted another font
    # DRC: uuids of footprints KiCad says differ from their library's copy
    lib_mismatch: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(self.by_type.values())

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "total": self.total,
            "by_type": self.by_type,
            "by_severity": self.by_severity,
            "unconnected": self.unconnected,
            "parity_total": sum(self.parity_by_type.values()),
            "parity_by_type": self.parity_by_type,
            "error": self.error,
            "missing_fonts": self.missing_fonts,
            "lib_mismatch": self.lib_mismatch,
        }


@contextmanager
def no_new_prl(target: Path) -> Iterator[None]:
    """Measured behaviour: kicad-cli leaves a project untouched, except that it creates a
    missing .kicad_prl (local settings). A scan must not leave anything behind, so a .kicad_prl
    that did not exist before the run is removed again; an existing one is never touched."""
    prl = target.with_suffix(".kicad_prl")
    existed = prl.exists()
    try:
        yield
    finally:
        if not existed and prl.exists():
            prl.unlink()


def _run(env: KiCadEnv, args: list[str], target: Path, timeout: int) -> dict | str:
    # Run in place so ${KIPRJMOD}-relative library paths stay valid.
    with tempfile.TemporaryDirectory(prefix="kcs-") as tmp, no_new_prl(target):
        report = Path(tmp) / "report.json"
        cmd = [str(env.install.cli), *args, "--format", "json", "-o", str(report), str(target)]
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as e:
            return str(e)
        if not report.is_file():
            return (done.stderr or done.stdout or "kicad-cli produced no report").strip()[-500:]
        try:
            data = json.loads(report.read_text(encoding="utf-8"))
        except ValueError as e:
            return f"unreadable report: {e}"
        # things KiCad mentions in passing but does not count as violations
        fonts = sorted(set(_MISSING_FONT.findall((done.stdout or "") + (done.stderr or ""))))
        data["_missing_fonts"] = fonts
        return data


def _count(violations: list[dict]) -> tuple[dict[str, int], dict[str, int]]:
    by_type = Counter(v.get("type", "?") for v in violations)
    by_severity = Counter(v.get("severity", "?") for v in violations)
    return dict(sorted(by_type.items())), dict(by_severity)


def run_erc(env: KiCadEnv, schematic: Path, timeout: int = 300) -> RuleReport:
    data = _run(env, ["sch", "erc", "--severity-all"], schematic, timeout)
    if isinstance(data, str):
        return RuleReport("erc", False, error=data)
    violations = [v for sheet in data.get("sheets", []) for v in sheet.get("violations", [])]
    by_type, by_severity = _count(violations)
    return RuleReport(
        "erc", True, by_type, by_severity, missing_fonts=data.get("_missing_fonts", [])
    )


def erc_violations(env: KiCadEnv, schematic: Path, timeout: int = 300) -> list[dict] | None:
    data = _run(env, ["sch", "erc", "--severity-all"], schematic, timeout)
    if isinstance(data, str):
        return None
    return [v for sheet in data.get("sheets", []) for v in sheet.get("violations", [])]


def netlist_nets(
    env: KiCadEnv, schematic: Path, timeout: int = 300
) -> dict[str, list[tuple[str, str, str]]] | None:
    """KiCad's own connectivity: net name -> (reference, pin, electrical type). Symbols whose
    reference starts with # (power symbols, flags) are left out by KiCad."""
    import xml.etree.ElementTree as ET

    with tempfile.TemporaryDirectory(prefix="kcs-") as tmp, no_new_prl(schematic):
        out = Path(tmp) / "net.xml"
        cmd = [str(env.install.cli), "sch", "export", "netlist", "--format", "kicadxml",
               "-o", str(out), str(schematic)]  # fmt: skip
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            tree = ET.parse(out)
        except (OSError, subprocess.TimeoutExpired, ET.ParseError):
            return None
        nets: dict[str, list[tuple[str, str, str]]] = {}
        for net in tree.getroot().iterfind("nets/net"):
            nets[net.get("name") or ""] = [
                (n.get("ref") or "", n.get("pin") or "", n.get("pintype") or "") for n in net
            ]
        return nets


def drc_violations(env: KiCadEnv, board: Path, timeout: int = 600) -> list[dict] | None:
    """Every DRC violation in full (type, severity, description, items with uuids), or None."""
    data = _run(env, ["pcb", "drc", "--severity-all"], board, timeout)
    return None if isinstance(data, str) else data.get("violations", [])


def run_drc(env: KiCadEnv, board: Path, parity: bool = True, timeout: int = 600) -> RuleReport:
    args = ["pcb", "drc", "--severity-all"] + (["--schematic-parity"] if parity else [])
    data = _run(env, args, board, timeout)
    if isinstance(data, str):
        return RuleReport("drc", False, error=data)
    by_type, by_severity = _count(data.get("violations", []))
    parity_by_type, _ = _count(data.get("schematic_parity", []))
    return RuleReport(
        "drc",
        True,
        by_type,
        by_severity,
        unconnected=len(data.get("unconnected_items", [])),
        parity_by_type=parity_by_type,
        missing_fonts=data.get("_missing_fonts", []),
        lib_mismatch=lib_mismatch_uuids(data.get("violations", [])),
    )


def lib_mismatch_uuids(violations: list[dict]) -> list[str]:
    return sorted(
        {
            item.get("uuid", "")
            for v in violations
            if v.get("type") == "lib_footprint_mismatch"
            for item in v.get("items", [])
            if item.get("uuid")
        }
    )
