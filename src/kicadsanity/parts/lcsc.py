"""Source: LCSC / EasyEDA, by LCSC part number ("C5159510").

EasyEDA's component API gives the symbol and footprint as EasyEDA documents, the part's
manufacturer data, and the id of its 3D model (``modelfetch`` downloads that as STEP). The
documents are written into a folder as they came; **KiCad's own EasyEDA importer** converts
them (``kicad-cli sym upgrade`` / ``fp upgrade`` read EasyEDA JSON - spike S2), in the intake
like any other download. No third-party converter is involved.

The API is unofficial: it can change or go away. Then this source reports that it is
unavailable; nothing else depends on it.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from pathlib import Path

from .. import modelfetch

API = "https://easyeda.com/api/products/{lcsc}/components?version=6.4.19.5"
PART_NUMBER = re.compile(r"C\d{2,}", re.IGNORECASE)
SOURCE_FILE = "kcs-source.json"  # read by intake.unpack: who this folder came from
AGENT = "KiCadSanity (https://www.kicad.org companion tool; one request per part asked for)"


class SourceError(RuntimeError):
    pass


def is_part_number(text: str) -> bool:
    return bool(PART_NUMBER.fullmatch(text.strip()))


def _get(url: str, timeout: int) -> dict:
    request = urllib.request.Request(
        url, headers={"User-Agent": AGENT, "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise SourceError(f"LCSC / EasyEDA could not be reached: {e}") from e


def _document(value) -> dict:
    return json.loads(value) if isinstance(value, str) else (value or {})


def fetch(lcsc: str, timeout: int = 60, get=_get, fetch_step=modelfetch.fetch_step) -> Path:
    """Download part ``lcsc`` into a fresh cache folder and return it (for ``intake.look``)."""
    lcsc = lcsc.strip().upper()
    if not is_part_number(lcsc):
        raise SourceError(f"'{lcsc}' is not an LCSC part number (C followed by digits)")
    data = get(API.format(lcsc=lcsc), timeout)
    result = data.get("result") or {}
    symbol = _document(result.get("dataStr"))
    footprint = _document((result.get("packageDetail") or {}).get("dataStr"))
    if not data.get("success") or not symbol.get("shape"):
        raise SourceError(f"LCSC / EasyEDA has no CAD data for {lcsc}")

    para = (symbol.get("head") or {}).get("c_para") or {}
    name = para.get("Manufacturer Part") or para.get("name") or result.get("title") or lcsc
    folder = modelfetch.cache_dir().parent / "sources" / "lcsc" / lcsc
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():
        if old.is_file():
            old.unlink()
    safe = re.sub(r"[^\w.\-+]", "_", name)
    (folder / f"{safe}.easyeda-symbol.json").write_text(json.dumps(symbol), encoding="utf-8")
    notes = []
    if footprint.get("shape"):
        package = re.sub(r"[^\w.\-+]", "_", para.get("package") or safe)
        (folder / f"{package}.easyeda-footprint.json").write_text(
            json.dumps(footprint), encoding="utf-8"
        )
        for shape in footprint["shape"]:
            if isinstance(shape, str) and shape.startswith("SVGNODE~"):
                try:
                    attrs = json.loads(shape.split("~", 1)[1]).get("attrs", {})
                    model_id = attrs.get("uuid", "")
                    if model_id:
                        (folder / f"{package}.step").write_bytes(fetch_step(model_id))
                except (ValueError, modelfetch.FetchError) as e:
                    notes.append(f"3D model not downloaded: {e}")
                break
    else:
        notes.append("the part has no footprint at LCSC / EasyEDA")
    link = (footprint.get("head") or {}).get("c_para", {}).get("link", "")
    (folder / SOURCE_FILE).write_text(
        json.dumps(
            {
                "vendor": "LCSC / EasyEDA",
                "origin": f"https://www.lcsc.com/product-detail/{lcsc}.html",
                "licence": "EasyEDA / LCSC library content; see their terms of use",
                "meta": {
                    "PartNumber": para.get("Manufacturer Part", ""),
                    "Manufacturer": para.get("Manufacturer", ""),
                    "LCSC": lcsc,
                    "Datasheet": link.split("?")[0] if link.startswith("http") else "",
                },
                "notes": notes,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return folder
