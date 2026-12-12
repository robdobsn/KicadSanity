"""What a part is, where it came from, and what was checked - shared by every kind of intake
(a STEP file today; symbols, footprints and whole parts from online sources next).

Provenance is kept beside the library in ``parts-provenance.toml`` (not in symbol fields: it is
about the library's content, not something for a BOM). One table per artifact:

    ["footprint:XIAO-RP2350-SMD-SIMPLE/model"]
    source = "file"
    origin = "xiao-rp2350-v3.step"
    retrieved = "2026-09-19"
    licence = ""
    sha256 = "..."
    checks = ["M-SIZE pass", "M-FIT pass (0.97)"]
"""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

PROVENANCE_FILE = "parts-provenance.toml"
SYMBOL, FOOTPRINT, MODEL = "symbol", "footprint", "model"
PASS, WARN, FAIL = "pass", "warn", "fail"


@dataclass
class Check:
    """One thing that was looked at. ``fail`` blocks adding; ``warn`` is shown and accepted."""

    id: str
    status: str
    text: str

    def __str__(self) -> str:
        return f"{self.id} {self.status}: {self.text}"


@dataclass
class Provenance:
    source: str  # "file", "lcsc", "git:<url>", "kicad-stock", ...
    origin: str  # the path or URL it was taken from
    retrieved: str = field(default_factory=lambda: date.today().isoformat())
    licence: str = ""
    sha256: str = ""

    @classmethod
    def of_file(cls, path: Path, source: str = "file", licence: str = "") -> Provenance:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        # the NAME only: this is written into a library other people share, and a path says
        # who downloaded it and where they keep things. The checksum identifies the file.
        return cls(source, path.name, licence=licence, sha256=digest)


@dataclass
class Artifact:
    kind: str  # SYMBOL | FOOTPRINT | MODEL
    name: str
    path: Path  # where the fetched/converted file is (cache or the user's own file)
    provenance: Provenance


@dataclass
class PartRecord:
    """A part on its way into a library: up to one artifact of each kind, and the verdicts."""

    name: str
    artifacts: list[Artifact] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return any(c.status == FAIL for c in self.checks)

    def of_kind(self, kind: str) -> Artifact | None:
        return next((a for a in self.artifacts if a.kind == kind), None)


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def provenance_text(existing: str, key: str, prov: Provenance, checks: list[Check]) -> str:
    """``existing`` file text with the table ``key`` added or replaced (other tables untouched
    and kept in order - the file is meant to be read in a diff)."""
    tables = tomllib.loads(existing) if existing.strip() else {}
    tables[key] = {
        "source": prov.source,
        "origin": prov.origin,
        "retrieved": prov.retrieved,
        "licence": prov.licence,
        "sha256": prov.sha256,
        "checks": [
            f"{c.id} {c.status}" + (f" ({c.text})" if c.status != PASS else "") for c in checks
        ],  # fmt: skip
    }
    out = ["# Where the parts in this library came from. Written by KiCadSanity.", ""]
    for name in sorted(tables):
        out.append(f"[{_quote(name)}]")
        for k, v in tables[name].items():
            if isinstance(v, list):
                out.append(f"{k} = [" + ", ".join(_quote(str(i)) for i in v) + "]")
            else:
                out.append(f"{k} = {_quote(str(v))}")
        out.append("")
    return "\n".join(out)
