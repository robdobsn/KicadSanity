"""Which symbol field holds what: the part numbers and the maker's name.

Every design tool and every importer calls them something else ("LCSC #", "LCSC Part No",
"JLCPCB Part #", "MFP", "Mfr Part #", ...). Names are compared without case, spaces or
punctuation, so a new spelling of a known name needs nothing; a new name goes in the lists.
Seen on the user's boards, 2026-09-29: 441 of 756 parts looked as if they had no number, because
theirs were in fields the scan did not know.
"""

from __future__ import annotations

import re

LCSC_NAMES = (
    "lcsc", "lcscpart", "lcscpartno", "lcscpartnumber", "lcscpn", "lcscno", "lcscnumber",
    "supplierpart", "jlcpcbpart", "jlcpcbpartno", "jlcpcbpartnumber", "jlcpcb", "jlcpart",
    "jlcpartno", "jlc", "jlcpcbpn",
)  # fmt: skip
MOUSER_NAMES = (
    "mouser", "mouserpart", "mouserpartno", "mouserpartnumber", "mouserpn", "mouserno",
    "mousernumber",
)  # fmt: skip
FARNELL_NAMES = (
    "farnell", "farnellpart", "farnellpartno", "farnellpartnumber", "farnellpn", "farnellno",
    "farnellnumber", "element14", "element14part", "element14partno", "newark", "newarkpart",
    "newarkpartno",
)  # fmt: skip
MPN_NAMES = (
    "mpn", "manufacturerpart", "manufacturerpartnumber", "manufacturerpartno", "mfrpart",
    "mfrpartno", "mfrpartnumber", "mfrpn", "mfp", "mfgpart", "mfgpartno", "mfgpartnumber",
    "mfgpn", "partnumber", "partno", "manfpart", "manfpartno", "manufacturerpn",
)  # fmt: skip
MANUFACTURER_NAMES = (
    "manufacturer", "manufacturername", "mfr", "mfrname", "mfn", "mfg", "mfgname", "manf",
    "jlcpcbmfr", "brand", "maker",
)  # fmt: skip
_LCSC_NUMBER = re.compile(r"^C\d{2,}$")
_EMPTY = {"", "~", "-", "n/a", "na", "none", "dnp", "?"}


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", name.lower())


def _pick(fields: dict[str, str], names: tuple[str, ...]) -> str:
    # 'LCSC Part #' and 'LCSC' read alike: an empty one must not hide the other's number
    # (photogate D11, 2026-10-19: 'LCSC Part #' C5378737 and an empty 'LCSC' -> no number)
    by_norm: dict[str, str] = {}
    for k, v in fields.items():
        key = _norm(k)
        if (by_norm.get(key) or "").strip().lower() in _EMPTY:
            by_norm[key] = v
    for n in names:  # the order of ``names`` is the order of preference
        value = (by_norm.get(n) or "").strip()
        if value.lower() not in _EMPTY:
            return value
    return ""


def is_lcsc_number(text: str) -> bool:
    return bool(_LCSC_NUMBER.match(text.strip().upper()))


def lcsc(fields: dict[str, str]) -> str:
    """The LCSC / JLCPCB part number (C12345), from whichever field carries it."""
    value = _pick(fields, LCSC_NAMES).upper()
    return value if is_lcsc_number(value) else ""


def _of_supplier(fields: dict[str, str], who: tuple[str, ...]) -> str:
    """EasyEDA's pair: "Supplier Part" holds the number, "Supplier" says whose it is."""
    by_norm = {_norm(k): (v or "").strip() for k, v in fields.items()}
    supplier = _norm(by_norm.get("supplier") or by_norm.get("distributor") or "")
    number = by_norm.get("supplierpart") or by_norm.get("supplierpartnumber") or ""
    return number if supplier in who and number.lower() not in _EMPTY else ""


def mouser(fields: dict[str, str]) -> str:
    return _pick(fields, MOUSER_NAMES) or _of_supplier(fields, ("mouser", "mouserelectronics"))


def farnell(fields: dict[str, str]) -> str:
    return _pick(fields, FARNELL_NAMES) or _of_supplier(fields, ("farnell", "element14", "newark"))


def mpn(fields: dict[str, str]) -> str:
    """The manufacturer's part number."""
    return _pick(fields, MPN_NAMES)


def manufacturer(fields: dict[str, str]) -> str:
    return _pick(fields, MANUFACTURER_NAMES)
