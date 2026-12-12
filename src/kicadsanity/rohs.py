"""Are the parts on a board listed as RoHS - and if one is not, what could replace it?

What the tool can and cannot know: it asks a distributor (LCSC, no account needed) what it
lists for each part number. "Listed as RoHS, certificate on file" is evidence, not proof:
compliance is the maker's declaration, and the tool never says a board *is* compliant - it
says what is listed for every part, and which parts it could not check and why.

Every answer is kept on disk with the day it was asked (30 days), so a board is asked about
once, not on every look; ``refresh`` asks again.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from pathlib import Path

from . import partfields
from .modelfetch import cache_dir
from .parts import lcsc as lcsc_source
from .parts import mouser as mouser_source
from .parts import search as part_search

DETAIL = "https://wmsc.lcsc.com/ftps/wm/product/detail?productCode={code}"
PAGE = "https://www.lcsc.com/product-detail/{code}.html"
JLC_PAGE = "https://jlcpcb.com/partdetail/{code}"
LCSC, JLCPCB, MOUSER = "LCSC", "JLCPCB", "Mouser"
TTL_DAYS = 30

CERTIFIED, LISTED, NOT_ROHS = "certified", "listed", "not_rohs"
NOT_FOUND, NO_NUMBER, UNREACHABLE = "not_found", "no_number", "unreachable"
UNSTATED = "unstated"  # the distributor knows the part and says nothing about RoHS
UNCHECKED = (NOT_FOUND, NO_NUMBER, UNSTATED, UNREACHABLE)
ORDER = (NOT_ROHS, NOT_FOUND, NO_NUMBER, UNSTATED, UNREACHABLE, LISTED, CERTIFIED)  # worst first
WORDS = {
    CERTIFIED: "listed as RoHS, certificate on file",
    LISTED: "listed as RoHS, no certificate on file",
    NOT_ROHS: "NOT listed as RoHS",
    NOT_FOUND: "no distributor that was asked knows this number",
    UNSTATED: "the distributor knows the part but states nothing about RoHS",
    NO_NUMBER: "no part number on the symbol - cannot be checked",
    UNREACHABLE: "the distributor could not be reached",
}


# Things drawn as parts that nobody buys: they are left out, and the report says which.
NOT_BOUGHT = ("testpoint", "test_point", "mountinghole", "mounting_hole", "fiducial",
              "solderjumper", "solder_jumper", "solderwirepad", "nettie", "net_tie", "logo",
              "pad_gge")  # fmt: skip


def not_bought(part: dict) -> bool:
    """A test point, a bare solder pad, a mounting hole, a fiducial, a jumper made of copper,
    a logo - or anything kept out of the BOM, or on the board without a symbol."""
    if not part.get("symbol") or part.get("in_bom") is False or part.get("dnp"):
        return True  # (flagged do-not-populate: it is not on the assembled board)
    names = f"{part.get('symbol', '')} {part.get('footprint', '')} {part.get('sym_footprint', '')}"
    names = names.lower().replace("-", "_")
    return any(word in names for word in NOT_BOUGHT)


def cache_home() -> Path:
    return cache_dir().parent / "rohs"


@dataclass
class PartInfo:
    code: str
    mpn: str = ""
    manufacturer: str = ""
    category: str = ""
    category_id: int = 0
    package: str = ""
    rohs: bool | None = None
    certified: bool = False
    certificates: list[str] = field(default_factory=list)
    stock: int | None = None
    params: dict[str, str] = field(default_factory=dict)
    datasheet: str = ""
    fetched: str = ""
    source: str = LCSC  # who listed it: LCSC's shop, JLCPCB's parts list, or Mouser
    page: str = ""  # the distributor's own page for it, where it gave one
    stated: str = ""  # the distributor's own words ("RoHS Compliant By Exemption")
    intro: str = ""  # its one line about the part ("10kΩ ±1% 100mW 0603 Thick Film Resistor")

    @property
    def url(self) -> str:
        if self.page:
            return self.page
        return (JLC_PAGE if self.source == JLCPCB else PAGE).format(code=self.code)

    @property
    def status(self) -> str:
        if self.rohs is None:
            return UNSTATED
        if not self.rohs:
            return NOT_ROHS
        return CERTIFIED if self.certified else LISTED


def _info(code: str, r: dict, fetched: str) -> PartInfo:
    params = {}
    for p in r.get("paramVOList") or []:
        name = p.get("paramNameEn") or p.get("paramName") or ""
        value = p.get("paramValueEn") or p.get("paramValue") or ""
        if name and value and value != "-":
            params[name] = value
    return PartInfo(
        code=code,
        mpn=r.get("productModel") or "",
        manufacturer=r.get("brandNameEn") or "",
        category=r.get("catalogName") or "",
        category_id=int(r.get("catalogId") or 0),
        package=r.get("encapStandard") or "",
        rohs=bool(r.get("isEnvironment")) if r.get("isEnvironment") is not None else None,
        certified=bool(r.get("isRohsCert")),
        certificates=[c.get("fileName") or "" for c in r.get("rohsCertList") or []],
        stock=r.get("stockNumber"),
        params=params,
        datasheet=r.get("pdfUrl") or "",
        fetched=fetched,
        source=r.get("source") or LCSC,
        page=r.get("page") or "",
        stated=r.get("words") or "",
        intro=r.get("productIntroEn") or "",
    )


def lookup_mouser(number: str, key: str, refresh: bool = False, today: date | None = None,
                  search=mouser_source.search) -> PartInfo | None:  # fmt: skip
    """What Mouser states for a Mouser or maker's number (an exact match); None when it has
    no such part. Kept on disk like the others - without the key."""
    today = today or date.today()
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", number.strip())
    file = cache_home() / f"mouser-{safe}.json"
    if file.is_file() and not refresh:
        try:
            kept = json.loads(file.read_text(encoding="utf-8"))
            age = (today - date.fromisoformat(kept["fetched"])).days
            if 0 <= age < TTL_DAYS:
                r = kept["result"]
                return _info(r["productCode"], r, kept["fetched"]) if r else None
        except (ValueError, KeyError, OSError):
            pass
    part = mouser_source.exact(number, search(number, key))
    keep = None
    if part is not None:
        listed, words = mouser_source.rohs_state(part)
        stock = str(part.get("AvailabilityInStock") or "")
        keep = {
            "source": MOUSER,
            "productCode": part.get("MouserPartNumber") or number,
            "productModel": part.get("ManufacturerPartNumber") or "",
            "brandNameEn": part.get("Manufacturer") or "",
            "catalogName": part.get("Category") or "",
            "catalogId": 0,
            "encapStandard": "",
            "isEnvironment": listed,
            "words": words,
            "isRohsCert": False,  # the API says nothing of certificates
            "rohsCertList": [],
            "stockNumber": int(stock) if stock.isdigit() else None,
            "paramVOList": [],
            "pdfUrl": part.get("DataSheetUrl") or "",
            "page": part.get("ProductDetailUrl") or "",
            "productIntroEn": part.get("Description") or "",
        }
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(
        json.dumps({"fetched": today.isoformat(), "result": keep}, indent=1), encoding="utf-8"
    )
    return _info(keep["productCode"], keep, today.isoformat()) if keep else None


def _from_jlcpcb(code: str, post) -> dict | None:
    """The same part number in JLCPCB's assembly parts list - it holds parts LCSC's shop does
    not sell (seen: a Knowles microphone, a Seeed module) and has its own RoHS flag."""
    body = json.dumps({"keyword": code, "currentPage": 1, "pageSize": 5}).encode()
    try:
        data = post(part_search.JLC_SEARCH, body, "application/json", 30)
    except part_search.SearchError as e:
        raise lcsc_source.SourceError(f"JLCPCB could not be reached: {e}") from e
    items = ((data.get("data") or {}).get("componentPageInfo") or {}).get("list") or []
    it = next((i for i in items if (i.get("componentCode") or "").upper() == code), None)
    if it is None:
        return None
    flag = it.get("rohsFlag")
    return {
        "source": JLCPCB,
        "productCode": code,
        "productModel": it.get("componentModelEn") or "",
        "brandNameEn": it.get("componentBrandEn") or "",
        "catalogName": it.get("componentTypeEn") or "",
        "catalogId": 0,
        "encapStandard": it.get("componentSpecificationEn") or "",
        "isEnvironment": None if flag is None else flag == 1,
        "isRohsCert": bool(it.get("rohsUrl") or it.get("rohsFileId")),
        "rohsCertList": [],
        "stockNumber": it.get("stockCount"),
        "paramVOList": [],
        "pdfUrl": it.get("dataManualUrl") or "",
        "productIntroEn": it.get("describe") or "",
    }


def lookup(code: str, refresh: bool = False, get=lcsc_source._get,
           today: date | None = None, post=part_search._post) -> PartInfo | None:  # fmt: skip
    """What is listed for a part number: by LCSC's shop, else by JLCPCB's parts list; None
    when neither knows the number. Raises ``lcsc.SourceError`` when they cannot be reached
    (and nothing recent is on disk)."""
    code = code.strip().upper()
    today = today or date.today()
    file = cache_home() / f"{code}.json"
    if file.is_file() and not refresh:
        try:
            kept = json.loads(file.read_text(encoding="utf-8"))
            age = (today - date.fromisoformat(kept["fetched"])).days
            if 0 <= age < TTL_DAYS:
                return _info(code, kept["result"], kept["fetched"]) if kept["result"] else None
        except (ValueError, KeyError, OSError):
            pass
    data = get(DETAIL.format(code=code), 30)
    result = data.get("result") if isinstance(data, dict) else None
    if not isinstance(result, dict) or not result.get("productCode"):
        result = None
    keep = None
    if result is not None:  # only what is used: the answer is 35 kB, most of it prices
        wanted = ("productCode", "productModel", "brandNameEn", "catalogName", "catalogId",
                  "encapStandard", "isEnvironment", "isRohsCert", "rohsCertList",
                  "stockNumber", "paramVOList", "pdfUrl", "productIntroEn")  # fmt: skip
        keep = {k: result.get(k) for k in wanted}
    else:
        keep = _from_jlcpcb(code, post)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(
        json.dumps({"fetched": today.isoformat(), "result": keep}, indent=1), encoding="utf-8"
    )
    return _info(code, keep, today.isoformat()) if keep else None


def find_by_mpn(mpn: str, search=part_search.search_lcsc) -> str:
    """The LCSC number of a manufacturer part number: an exact match only, else ''."""
    wanted = re.sub(r"\s+", "", mpn).lower()
    try:
        hits = search(mpn, limit=8)
    except part_search.SearchError:
        return ""
    for h in hits:
        if re.sub(r"\s+", "", h.name).lower() == wanted and h.lcsc:
            return h.lcsc
    return ""


@dataclass
class Alternative:
    code: str
    mpn: str
    manufacturer: str
    package: str
    status: str
    stock: int | None
    url: str
    same: list[str] = field(default_factory=list)  # the parameters that match
    differs: list[str] = field(default_factory=list)  # "Tolerance: ±5% (was ±1%)"
    datasheet: str = ""


# A replacement must be the same in whatever decides that it fits and does the same job: how
# many pins, rows and positions, the pitch, and the value itself. (Seen for real: a 4-pin
# connector was offered its 3-pin and 5-pin sisters.) Materials and platings may differ.
MUST_MATCH = ("pin", "row", "pitch", "position", "contact", "circuit", "number of", "channel",
              "resistance", "capacitance", "inductance", "frequency")  # fmt: skip
MAY_DIFFER = ("material", "plating", "color", "colour")


def defining(name: str) -> bool:
    n = name.lower()
    return any(w in n for w in MUST_MATCH) and not any(w in n for w in MAY_DIFFER)


def alternatives(info: PartInfo, limit: int = 5, search=part_search.search_lcsc,
                 look=None, certified_only: bool = False) -> list[Alternative]:  # fmt: skip
    """Parts of the same kind and package that ARE listed as RoHS and in stock - candidates
    for a person to check against the datasheet, never a drop-in promise. With
    ``certified_only``, only those the distributor holds a certificate for."""
    look = look or lookup
    words = [info.package, *list(info.params.values())[:3]]
    query = " ".join(w for w in words if w)
    if not query:
        return []
    try:
        hits = search(query, limit=12)
    except part_search.SearchError:
        return []
    found: list[Alternative] = []
    for h in hits:
        if not h.lcsc or h.lcsc.upper() == info.code:
            continue
        try:
            other = look(h.lcsc)
        except lcsc_source.SourceError:
            continue
        if other is None or not other.rohs or not (other.stock or 0) > 0:
            continue
        if certified_only and not other.certified:
            continue
        if info.category_id and other.category_id != info.category_id:
            continue
        if info.package and other.package and other.package != info.package:
            continue
        if any(defining(k) and k in other.params and other.params[k] != v
               for k, v in info.params.items()):  # fmt: skip
            continue
        same = [k for k, v in info.params.items() if other.params.get(k) == v]
        differs = [
            f"{k}: {other.params[k]} (was {v})"
            for k, v in info.params.items()
            if k in other.params and other.params[k] != v
        ]
        found.append(
            Alternative(
                other.code,
                other.mpn,
                other.manufacturer,
                other.package,
                other.status,
                other.stock,
                other.url,
                same,
                differs,
                other.datasheet,
            )
        )
    found.sort(key=lambda a: (len(a.differs), a.status != CERTIFIED, -(a.stock or 0)))
    return found[:limit]


@dataclass
class Row:
    refs: list[str]
    value: str
    footprint: str
    number: str  # the LCSC number used for the check ("" if none)
    mpn: str
    manufacturer: str
    status: str
    detail: str
    url: str = ""
    found_by: str = ""  # "the LCSC number on the symbol" / "its manufacturer part number"
    dnp: bool = False
    source: str = ""  # who answered: LCSC / JLCPCB / Mouser
    alternatives: list[Alternative] = field(default_factory=list)


@dataclass
class Report:
    project: str
    checked_at: str
    source: str = "LCSC, JLCPCB and Mouser"
    rows: list[Row] = field(default_factory=list)
    left_out: int = 0  # not bought parts: mounting holes, test points, logos, fiducials
    left_out_refs: list[str] = field(default_factory=list)
    certificate_required: bool = True
    parts_key: str = ""  # the parts as they were when asked: a changed board is out of date

    @property
    def counts(self) -> dict[str, int]:
        return dict(Counter(r.status for r in self.rows))

    @property
    def parts(self) -> int:
        return sum(len(r.refs) for r in self.rows)

    def of(self, *statuses: str) -> list[Row]:
        return [r for r in self.rows if r.status in statuses]

    @property
    def summary(self) -> str:
        c = self.counts
        listed = c.get(CERTIFIED, 0) + c.get(LISTED, 0)
        bits = [f"{len(self.rows)} different parts ({self.parts} placed)",
                f"{listed} listed as RoHS"]  # fmt: skip
        if c.get(LISTED) and self.certificate_required:
            bits.append(f"{c[LISTED]} of them without a certificate")
        if c.get(NOT_ROHS):
            bits.append(f"{c[NOT_ROHS]} NOT listed as RoHS")
        unknown = sum(c.get(status, 0) for status in UNCHECKED)
        if unknown:
            bits.append(f"{unknown} could not be checked")
        return ", ".join(bits)

    @property
    def verdict(self) -> str:
        c = self.counts
        if c.get(NOT_ROHS):
            return "not_rohs"
        if any(c.get(status) for status in UNCHECKED):
            return "incomplete"
        if c.get(LISTED) and self.certificate_required:
            return "no_certificate"
        return "listed"

    @property
    def lamp(self) -> str:
        return {"not_rohs": "red", "incomplete": "amber", "no_certificate": "amber",
                "listed": "green"}[self.verdict]  # fmt: skip

    @property
    def label(self) -> str:
        """The check in a few words, for a column."""
        c = self.counts
        bits = []
        if c.get(NOT_ROHS):
            bits.append(f"{c[NOT_ROHS]} not RoHS")
        if c.get(LISTED) and self.certificate_required:
            bits.append(f"{c[LISTED]} no certificate")
        unknown = sum(c.get(status, 0) for status in UNCHECKED)
        if unknown:
            bits.append(f"{unknown} unchecked")
        if not bits:
            return "all certified" if self.certificate_required else "all listed"
        return ", ".join(bits)

    def to_dict(self) -> dict:
        return {"project": self.project, "checked_at": self.checked_at, "source": self.source,
                "summary": self.summary, "verdict": self.verdict, "left_out": self.left_out,
                "left_out_refs": self.left_out_refs,
                "certificate_required": self.certificate_required,
                "parts_key": self.parts_key,
                "rows": [asdict(r) for r in self.rows]}  # fmt: skip

    @classmethod
    def from_dict(cls, d: dict) -> Report:
        rows = []
        for r in d.get("rows", []):
            alts = [Alternative(**a) for a in r.pop("alternatives", [])]
            rows.append(Row(**r, alternatives=alts))
        return cls(d["project"], d["checked_at"], d.get("source", "LCSC and JLCPCB"), rows,
                   d.get("left_out", 0), d.get("left_out_refs", []),
                   d.get("certificate_required", True), d.get("parts_key", ""))  # fmt: skip

    def markdown(self) -> str:
        lines = [f"# RoHS: {self.project}", "",
                 f"Asked {self.source} on {self.checked_at}. {self.summary}.", ""]  # fmt: skip
        if self.left_out_refs:
            lines += [f"Left out, not bought parts ({self.left_out}): "
                      + ", ".join(self.left_out_refs), ""]  # fmt: skip
        for status in ORDER:
            rows = self.of(status)
            if not rows:
                continue
            lines.append(f"## {WORDS[status]} ({len(rows)})")
            for r in rows:
                what = r.number or r.mpn or "no number"
                lines.append(f"- {', '.join(r.refs)}  {r.value}  {what}  {r.mpn}"
                             + (f"  ({r.detail})" if r.source == HELD else ""))  # fmt: skip
                for a in r.alternatives:
                    diff = "; ".join(a.differs) or "same listed values"
                    lines.append(f"    could be {a.code} {a.mpn} ({a.manufacturer}) - {diff}")
            lines.append("")
        return "\n".join(lines)


def _ref_key(ref: str) -> tuple[str, int]:
    m = re.match(r"^(\D*)(\d*)", ref)
    return (m.group(1), int(m.group(2) or 0)) if m else (ref, 0)


def parts_key(parts: list[dict]) -> str:
    """The bought parts and their numbers, as one short word: it changes when a part is
    added, removed or given another number."""
    rows = sorted(
        f"{p['ref']}={p.get('lcsc') or p.get('mouser') or p.get('mpn') or ''}"
        for p in parts
        if not not_bought(p)
    )
    return hashlib.sha1("\n".join(rows).encode()).hexdigest()[:16]


# -- certificates held by the library's owners ------------------------------------------------
#
# A part nobody's distributor knows (a connector bought from its maker) can still have a RoHS
# certificate: the maker's own, held by the people who buy it. A library records it in
# rohs-certificates.toml beside its other policy files, with the document in the library's
# repository, so every board that uses the part reads it as certified (2026-10-18: the
# MG0422F-RA magnetic connectors on thermocouple).

HELD_FILE = "rohs-certificates.toml"
HELD_FOLDER = "rohs-certificates"
HELD = "own certificate"  # Row.source for a part certified by a held document


@dataclass
class Held:
    mpn: str
    library: str  # the library's folder name
    document: str  # the document, relative to the library
    path: Path | None  # where it is on this computer; None when it is not there
    manufacturer: str = ""
    issued: str = ""
    note: str = ""


def _mpn_key(mpn: str) -> str:
    return re.sub(r"[^0-9a-z]", "", (mpn or "").lower())


def read_held(roots: list[Path]) -> dict[str, Held]:
    """Every library's held certificates, by maker's number (punctuation and case aside)."""
    import tomllib

    out: dict[str, Held] = {}
    for root in roots:
        file = Path(root) / HELD_FILE
        try:
            data = tomllib.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for e in data.get("certificate", []):
            mpn, doc = str(e.get("mpn", "")), str(e.get("document", ""))
            if not mpn or not doc:
                continue
            path = Path(root) / doc
            out.setdefault(_mpn_key(mpn), Held(
                mpn, Path(root).name, doc, path if path.is_file() else None,
                str(e.get("manufacturer", "")), str(e.get("issued", "")), str(e.get("note", ""))))  # fmt: skip  # noqa: E501
    return out


def held_text(existing: str, entry: dict) -> str:
    """The register with ``entry`` added (or replacing one for the same part number)."""
    import tomllib

    entries = tomllib.loads(existing).get("certificate", []) if existing.strip() else []
    entries = [e for e in entries if _mpn_key(str(e.get("mpn", ""))) != _mpn_key(entry["mpn"])]
    entries.append(entry)
    out = ["# RoHS certificates held for parts in this library: the maker's own document, kept",
           "# here, for parts no distributor lists. Read by KiCadSanity (rohs.read_held).", ""]  # fmt: skip  # noqa: E501
    for e in sorted(entries, key=lambda e: _mpn_key(str(e.get("mpn", "")))):
        out.append("[[certificate]]")
        for k in ("mpn", "manufacturer", "document", "issued", "note", "added"):
            if e.get(k):
                out.append(f"{k} = {json.dumps(str(e[k]))}")
        out.append("")
    return "\n".join(out)


def check_parts(
    project: str,
    parts: list[dict],
    refresh: bool = False,
    look: Callable | None = None,
    find: Callable | None = None,
    suggest: Callable | None = None,
    progress: Callable[[int, int], None] | None = None,
    certificate_required: bool = True,
    mouser: Callable | None = None,
    held: dict[str, Held] | None = None,
) -> Report:
    """``parts`` are the scan's part rows. One question per different part number. A part
    that is not listed as RoHS - or, where a certificate is required, has none on file - gets
    candidates that could replace it.

    Who is asked, in this order, until one knows the part: LCSC / JLCPCB by the LCSC number;
    Mouser by the Mouser number; LCSC by the maker's number; Mouser by the maker's number.
    ``mouser`` (number -> PartInfo or None) is only there when a Mouser API key is set."""
    look = look or (lambda code: lookup(code, refresh=refresh))
    find = find or find_by_mpn
    suggest = suggest or _suggest
    report = Report(project, datetime.now().strftime("%Y-%m-%d %H:%M"))
    report.certificate_required = certificate_required
    report.parts_key = parts_key(parts)
    report.source = "LCSC, JLCPCB and Mouser" if mouser else "LCSC and JLCPCB"
    groups: dict[tuple, list[dict]] = {}
    for p in parts:
        if not_bought(p):
            report.left_out += 1
            report.left_out_refs.append(p["ref"])
            continue
        number = p.get("lcsc") or ""
        number = number.upper() if partfields.is_lcsc_number(number) else ""
        if number:
            key = ("lcsc", number)
        elif p.get("mouser"):
            key = ("mouser", p["mouser"])
        elif p.get("mpn"):
            key = ("mpn", p["mpn"])
        else:
            key = ("none", p.get("value", ""), p.get("footprint", ""))
        groups.setdefault(key, []).append(p)
    total = len(groups)
    for done, (key, members) in enumerate(groups.items(), start=1):
        first = members[0]
        lcsc_no = key[1] if key[0] == "lcsc" else ""
        mouser_no, maker_no = first.get("mouser") or "", first.get("mpn") or ""
        row = Row(
            refs=sorted((m["ref"] for m in members), key=_ref_key),
            value=first.get("value", ""),
            footprint=(first.get("footprint") or first.get("sym_footprint") or "").split(":")[-1],
            number=lcsc_no or mouser_no,
            mpn=maker_no,
            manufacturer=first.get("manufacturer", ""),
            status=NO_NUMBER,
            detail=WORDS[NO_NUMBER],
            dnp=all(m.get("dnp") for m in members),
        )
        own = (held or {}).get(_mpn_key(maker_no)) if maker_no else None
        if own is not None and own.path is not None:  # the maker's certificate, held
            row.status, row.source, row.found_by = CERTIFIED, HELD, "its manufacturer part number"
            row.detail = (f"RoHS certificate held in {own.library}: {own.document}"
                          + (f" ({own.manufacturer}" + (f", {own.issued})" if own.issued else ")")
                             if own.manufacturer else ""))  # fmt: skip
            row.manufacturer = row.manufacturer or own.manufacturer
            report.rows.append(row)
            if progress:
                progress(done, total)
            continue
        info, asked = None, []
        try:
            if lcsc_no:
                asked.append(f"LCSC / JLCPCB about {lcsc_no}")
                info = look(lcsc_no)
                row.found_by = "the LCSC number on the symbol"
            if info is None and mouser_no and mouser:
                asked.append(f"Mouser about {mouser_no}")
                info = mouser(mouser_no)
                row.found_by = "the Mouser number on the symbol"
            if info is None and maker_no:
                asked.append(f"LCSC about the maker's number {maker_no}")
                code = find(maker_no)
                info = look(code) if code else None
                if info is None and mouser:
                    asked.append(f"Mouser about the maker's number {maker_no}")
                    info = mouser(maker_no)
                row.found_by = "its manufacturer part number"
            if info is not None:
                row.number, row.source = info.code, info.source
                row.status, row.detail, row.url = info.status, WORDS[info.status], info.url
                if info.source == JLCPCB:
                    row.detail += " (JLCPCB's list; LCSC does not sell it)"
                elif info.source == MOUSER:
                    row.detail += f" (Mouser states: {info.stated or 'nothing'})"
                row.mpn = row.mpn or info.mpn
                row.manufacturer = row.manufacturer or info.manufacturer
                if info.status == NOT_ROHS:
                    row.alternatives = suggest(info, certificate_required)
                elif info.status == LISTED and certificate_required:
                    row.alternatives = suggest(info, True)
            elif asked:
                row.status = NOT_FOUND
                row.detail = "not known - asked " + "; ".join(asked)
            if own is not None and own.path is None:
                row.detail += (f" (a certificate is registered in {own.library}, but its document "
                               f"{own.document} is not there)")  # fmt: skip
            elif mouser_no and not mouser:
                row.status = NOT_FOUND
                row.detail = (
                    f"it has the Mouser number {mouser_no}, but no Mouser API key is set "
                    "(see Settings)"
                )
        except lcsc_source.SourceError as e:
            row.status, row.detail = UNREACHABLE, str(e)
        report.rows.append(row)
        if progress:
            progress(done, total)
    report.left_out_refs.sort(key=_ref_key)
    rank = {s: n for n, s in enumerate(ORDER)}
    report.rows.sort(key=lambda r: (rank[r.status], _ref_key(r.refs[0])))
    return report


def _suggest(info: PartInfo, certified_only: bool = False) -> list[Alternative]:
    return alternatives(info, certified_only=certified_only)


def check_project(pro: Path, env, refresh: bool = False, progress=None, **kw) -> Report:
    from . import config
    from .scan import scan_project

    result = scan_project(pro, env, False, True)
    if result.get("needs_upgrade"):
        raise RuntimeError(
            "the project is in a pre-KiCad-10 file format: upgrade it first, then check"
        )
    kw.setdefault("certificate_required", config.load().rohs_certificate_required)
    kw.setdefault("suggest", _suggest)
    kw.setdefault("held", read_held(config.load().libraries))
    key, _where = config.mouser_api_key()
    if key and "mouser" not in kw:
        kw["mouser"] = lambda number: lookup_mouser(number, key, refresh=refresh)
    report = check_parts(result["project"], result.get("parts", []), refresh,
                         progress=progress, **kw)  # fmt: skip
    save(Path(result["path"]), report)
    return report


def _report_file(pro: Path) -> Path:
    name = hashlib.sha1(str(pro.resolve()).lower().encode()).hexdigest()[:12]
    return cache_home() / "reports" / f"{pro.stem}-{name}.json"


def save(pro: Path, report: Report) -> None:
    file = _report_file(pro)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(report.to_dict(), indent=1), encoding="utf-8")


def last_report(pro: Path) -> Report | None:
    """The last check of this project, if there was one (kept across restarts)."""
    try:
        return Report.from_dict(json.loads(_report_file(pro).read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError):
        return None


def for_scan(pro: Path, parts: list[dict], certificate_required: bool) -> tuple[dict, list]:
    """What the dashboard shows of the last check, without asking anybody anything: the
    column's lamp and words, and the findings for the Issues list (as (check, severity,
    target, message) tuples). A board whose parts changed since is said to be out of date."""
    report = last_report(pro)
    if report is None:
        text = "RoHS has not been checked yet: the RoHS tab asks the distributors"
        block = {"lamp": "grey", "label": "not checked", "checked_at": ""}
        return block, [("P-ROHS-04", "info", pro.stem, text)]
    report.certificate_required = certificate_required  # today's policy, not that day's
    block = {"lamp": report.lamp, "label": report.label, "checked_at": report.checked_at}
    found: list[tuple[str, str, str, str]] = []
    if report.parts_key != parts_key(parts):
        block = {"lamp": "amber", "label": "out of date", "checked_at": report.checked_at}
        return block, [("P-ROHS-04", "info", pro.stem,
                        f"the parts changed since RoHS was checked ({report.checked_at}): "
                        "check again on the RoHS tab")]  # fmt: skip
    for row in report.rows:
        refs = ", ".join(row.refs)
        what = " ".join(x for x in (row.number, row.mpn) if x) or row.value
        could = ""
        if row.alternatives:
            could = " - could be replaced by " + ", ".join(
                f"{a.code} {a.mpn}" for a in row.alternatives[:3]
            )
        if row.status == NOT_ROHS:
            found.append(("P-ROHS-01", "error", refs, f"{what} is NOT listed as RoHS{could}"))
        elif row.status == LISTED and certificate_required:
            text = f"{what} is listed as RoHS but no certificate is on file{could}"
            found.append(("P-ROHS-02", "warning", refs, text))
        elif row.status in (NOT_FOUND, NO_NUMBER, UNSTATED):
            found.append(("P-ROHS-03", "warning", refs, f"RoHS cannot be checked: {row.detail}"))
    return block, found
