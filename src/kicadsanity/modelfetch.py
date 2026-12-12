"""Download 3D models by their EasyEDA/JLC model id, with a local cache.

EasyEDA imports keep each part's model id in a ``JLC_3DModel`` footprint property even though
the model file itself is not part of the import. The endpoint is the one the open-source
easyeda2kicad tool uses; it is unofficial, so: only on user request, cached, failures are
ordinary errors (PLAN 3.6).
"""

from __future__ import annotations

import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

STEP_URL = "https://modules.easyeda.com/qAxj6KHrDKw4blvCG8QJPs7Y/{model_id}"
_MODEL_ID = re.compile(r"^[0-9a-fA-F]{32}$")
_STEP_MAGIC = b"ISO-10303-21"


class FetchError(RuntimeError):
    pass


def cache_dir() -> Path:
    override = os.environ.get("KCS_CACHE_HOME")
    if override:
        return Path(override) / "models"
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return base / "KiCadSanity" / "cache" / "models"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "kicadsanity/models"


def fetch_step(model_id: str, timeout: int = 60) -> bytes:
    """The STEP file for a JLC model id (from cache when available)."""
    if not _MODEL_ID.match(model_id or ""):
        raise FetchError(f"not a JLC 3D model id: {model_id!r}")
    cached = cache_dir() / f"{model_id.lower()}.step"
    if cached.is_file():
        return cached.read_bytes()
    request = urllib.request.Request(
        STEP_URL.format(model_id=model_id), headers={"User-Agent": "kicadsanity"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - https
            data = response.read()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise FetchError(f"download failed for model {model_id}: {e}") from e
    if not data.lstrip().startswith(_STEP_MAGIC):
        raise FetchError(f"model {model_id}: the server did not return a STEP file")
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(data)
    return data
