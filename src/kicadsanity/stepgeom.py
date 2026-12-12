"""Just enough STEP reading to find a model's bounding box (no CAD kernel needed).

Uses the coordinates of VERTEX_POINT entities - real corners of the solid - rather than every
CARTESIAN_POINT, because the latter also includes axis origins and spline control points that
are not on the part. Curved faces can bulge slightly past their vertices; for locating the
centre of a component body that is well within tolerance.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

_POINT = re.compile(
    rb"#(\d+)\s*=\s*CARTESIAN_POINT\s*\(\s*'[^']*'\s*,\s*\(\s*([^()]*?)\s*\)\s*\)", re.DOTALL
)
_VERTEX = re.compile(rb"VERTEX_POINT\s*\(\s*'[^']*'\s*,\s*#(\d+)\s*\)")
_UNIT_PREFIX = re.compile(rb"SI_UNIT\s*\(\s*\.(\w+)\.\s*,\s*\.METRE\.\s*\)")
_INCH = re.compile(rb"CONVERSION_BASED_UNIT\s*\(\s*'INCH'", re.IGNORECASE)
_TO_MM = {b"MILLI": 1.0, b"CENTI": 10.0, b"DECI": 100.0, b"MICRO": 0.001}


@dataclass(frozen=True)
class BBox:
    min: tuple[float, float, float]
    max: tuple[float, float, float]

    @property
    def centre(self) -> tuple[float, float, float]:
        return tuple((a + b) / 2 for a, b in zip(self.min, self.max, strict=True))

    @property
    def size(self) -> tuple[float, float, float]:
        return tuple(b - a for a, b in zip(self.min, self.max, strict=True))

    def corners(self) -> list[tuple[float, float, float]]:
        xs, ys, zs = zip(self.min, self.max, strict=True)
        return [(x, y, z) for x in xs for y in ys for z in zs]


def _scale_to_mm(data: bytes) -> float:
    if _INCH.search(data):
        return 25.4
    m = _UNIT_PREFIX.search(data)
    if m:
        return _TO_MM.get(m.group(1).upper(), 1.0)
    return 1000.0 if re.search(rb"SI_UNIT\s*\(\s*\$\s*,\s*\.METRE\.\s*\)", data) else 1.0


@lru_cache(maxsize=8)
def vertices(data: bytes) -> tuple[tuple[float, float, float], ...]:
    """The corners of the solid(s), in millimetres (the same points the bounding box uses)."""
    points: dict[bytes, tuple[float, ...]] = {}
    for m in _POINT.finditer(data):
        try:
            coords = tuple(float(v) for v in m.group(2).split(b","))
        except ValueError:
            continue
        if len(coords) == 3:
            points[m.group(1)] = coords
    used = [points[v] for v in _VERTEX.findall(data) if v in points] or list(points.values())
    scale = _scale_to_mm(data)
    return tuple((p[0] * scale, p[1] * scale, p[2] * scale) for p in used)


@lru_cache(maxsize=32)
def bounding_box(data: bytes) -> BBox | None:
    """Bounding box of a STEP model in millimetres, or None if no geometry was found."""
    points: dict[bytes, tuple[float, ...]] = {}
    for m in _POINT.finditer(data):
        try:
            coords = tuple(float(v) for v in m.group(2).split(b","))
        except ValueError:
            continue
        if len(coords) == 3:
            points[m.group(1)] = coords
    used = [points[v] for v in _VERTEX.findall(data) if v in points] or list(points.values())
    if not used:
        return None
    scale = _scale_to_mm(data)
    lo = tuple(min(p[i] for p in used) * scale for i in range(3))
    hi = tuple(max(p[i] for p in used) * scale for i in range(3))
    return BBox(lo, hi)
