"""Find a part by MPN or keyword - in what is already here first, then online.

Tiers, in the order a person should consider them (PLAN-PARTS section 4):

1. **your libraries** - it may be there already;
2. **KiCad's own libraries** - installed, standard, with footprint and 3D model;
3. **LCSC / JLCPCB** - a part search that answers with LCSC part numbers, which
   ``lcsc.fetch`` turns into symbol + footprint + 3D model. (JLCPCB's search is the better one:
   relevant ranking, package, stock, basic / extended. EasyEDA's own search is the fallback.)

Local libraries are indexed by scanning the ``.kicad_sym`` text (no full parse: KiCad's
libraries are a hundred megabytes) and the index is cached per file, by size and time.
Online endpoints are unofficial: a source that fails reports it, and the others still answer.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

from ..modelfetch import cache_dir
from . import repos
from .lcsc import AGENT

YOURS, STOCK, LCSC = "your libraries", "KiCad's libraries", "LCSC / JLCPCB"
REPOS = repos.TIER  # part repositories the user added (cloned in the cache)
JLC_SEARCH = ("https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/"
              "selectSmtComponentList")  # fmt: skip
EASYEDA_SEARCH = "https://easyeda.com/api/components/search"
# one level in = a symbol of the library; KiCad indents with a tab, some vendors with two spaces
_SYMBOL = re.compile(r'^(?:\t|  )\(symbol "((?:[^"\\]|\\.)*)"', re.MULTILINE)
_PROPERTY = re.compile(
    r'^(?:\t\t|    )\(property "(Description|ki_description|ki_keywords|Footprint|Value|MPN|LCSC|'
    r'Datasheet)" "((?:[^"\\]|\\.)*)"', re.MULTILINE,
)  # fmt: skip
_EXTENDS = re.compile(r'^(?:\t\t|    )\(extends "((?:[^"\\]|\\.)*)"', re.MULTILINE)


@dataclass
class Hit:
    tier: str
    name: str  # the symbol, or the manufacturer's part number
    detail: str = ""  # description
    library: str = ""  # local: "Nickname" (use as Nickname:name)
    footprint: str = ""
    manufacturer: str = ""
    package: str = ""
    lcsc: str = ""
    stock: int | None = None
    basic: bool | None = None  # JLCPCB basic part (no extended-part fee)
    datasheet: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


# -- local ---------------------------------------------------------------------------------


def _index_file(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8", errors="replace")
    starts = [(m.start(), m.group(1)) for m in _SYMBOL.finditer(text)]
    rows = []
    for index, (start, name) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(text)
        chunk = text[start:end]
        props = {k: v for k, v in _PROPERTY.findall(chunk)}
        if "ki_description" in props:  # the older spelling
            props.setdefault("Description", props.pop("ki_description"))
        parent = _EXTENDS.search(chunk)
        rows.append({"name": name, "extends": parent.group(1) if parent else "", **props})
    by_name = {r["name"]: r for r in rows}
    for row in rows:  # a derived symbol shows its parent's footprint when it has none itself
        parent = by_name.get(row["extends"])
        if parent and not row.get("Footprint"):
            row["Footprint"] = parent.get("Footprint", "")
    return rows


def _indexed(path: Path) -> list[dict]:
    info = path.stat()
    key = re.sub(r"\W+", "_", str(path.resolve()))[-120:]
    cached = cache_dir().parent / "index" / f"{key}.json"
    try:
        data = json.loads(cached.read_text(encoding="utf-8"))
        if data["size"] == info.st_size and data["mtime"] == info.st_mtime_ns:
            return data["rows"]
    except (OSError, ValueError, KeyError):
        pass
    rows = _index_file(path)
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_text(
        json.dumps({"size": info.st_size, "mtime": info.st_mtime_ns, "rows": rows}),
        encoding="utf-8",
    )
    return rows


def _score(tokens: list[str], row: dict) -> int:
    """0 = no match. Every word must be found; a hit in the NAME counts most."""
    name = row["name"].lower()
    hay = " ".join(str(row.get(k, "")) for k in ("Description", "ki_keywords", "Value", "MPN",
                                                 "LCSC")).lower()  # fmt: skip
    if not all(t in name or t in hay for t in tokens):
        return 0
    whole = " ".join(tokens)
    if name == whole:
        return 100
    score = 10 + sum(30 for t in tokens if t in name)
    return score + (20 if name.startswith(tokens[0]) else 0)


def search_local(query: str, files: dict[Path, tuple[str, str]], limit: int = 15) -> list[Hit]:
    """``files``: symbol library file -> (tier, nickname)."""
    tokens = [t for t in re.split(r"\s+", query.lower().strip()) if t]
    if not tokens:
        return []
    found = []
    for path, (tier, nickname) in files.items():
        try:
            rows = _indexed(path)
        except OSError:
            continue
        for row in rows:
            score = _score(tokens, row)
            if score:
                found.append((score, Hit(tier, row["name"], row.get("Description", ""),
                                         nickname, row.get("Footprint", ""),
                                         lcsc=row.get("LCSC", ""),
                                         datasheet=row.get("Datasheet", ""))))  # fmt: skip
    found.sort(key=lambda f: (-f[0], len(f[1].name), f[1].name))
    hits: list[Hit] = []
    for tier in (YOURS, STOCK, REPOS):
        hits += [h for _, h in found if h.tier == tier][:limit]
    return hits


def local_files(env, libraries: list[Path]) -> dict[Path, tuple[str, str]]:
    files: dict[Path, tuple[str, str]] = {}
    for root in libraries:
        for path in sorted(root.rglob("*.kicad_sym")):
            if ".git" not in path.parts and ".history" not in path.parts:
                files[path] = (YOURS, path.stem)
    for row in env.global_tables().symbols.values():
        if row.path is not None and row.path.is_file() and row.path not in files:
            files[row.path] = (STOCK if row.is_stock else YOURS, row.nickname)
    return files


# -- online --------------------------------------------------------------------------------


class SearchError(RuntimeError):
    pass


def _post(url: str, body: bytes, content_type: str, timeout: int) -> dict:
    request = urllib.request.Request(
        url, data=body,
        headers={"User-Agent": AGENT, "Accept": "application/json", "Content-Type": content_type},
    )  # fmt: skip
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise SearchError(str(e)) from e


def search_lcsc(query: str, limit: int = 12, timeout: int = 30, post=_post) -> list[Hit]:
    try:
        body = json.dumps({"keyword": query, "currentPage": 1, "pageSize": limit}).encode()
        data = post(JLC_SEARCH, body, "application/json", timeout)
        items = ((data.get("data") or {}).get("componentPageInfo") or {}).get("list") or []
        hits = [
            Hit(
                LCSC,
                it.get("componentModelEn") or "",
                it.get("describe") or "",
                manufacturer=it.get("componentBrandEn") or "",
                package=it.get("componentSpecificationEn") or "",
                lcsc=it.get("componentCode") or "",
                stock=it.get("stockCount"),
                basic=(it.get("componentLibraryType") == "base"),
                datasheet=it.get("dataManualUrl") or "",
            )
            for it in items
            if it.get("componentCode")
        ]
        if hits:
            return hits[:limit]
    except SearchError:
        pass  # fall through to the other endpoint; only both failing is an error
    form = urllib.parse.urlencode({"type": "3", "doctype[]": "2", "wd": query,
                                   "returnListStyle": "classifyarr"}).encode()  # fmt: skip
    data = post(EASYEDA_SEARCH, form, "application/x-www-form-urlencoded", timeout)
    lists = (data.get("result") or {}).get("lists") or {}
    items = lists.get("lcsc") or [] if isinstance(lists, dict) else []
    words = [t for t in query.lower().split() if t]
    hits = []
    for it in items:
        number = (it.get("lcsc") or it.get("szlcsc") or {}).get("number") or ""
        title = it.get("title") or ""
        if number and all(w in (title + " " + str(it.get("description", ""))).lower()
                          for w in words):  # fmt: skip
            hits.append(Hit(LCSC, title, it.get("description") or "", lcsc=number))
    return hits[:limit]


def search(query: str, env, libraries: list[Path], online: bool = True,
           post=_post) -> tuple[list[Hit], list[str]]:  # fmt: skip
    """(hits, problems) - local tiers first. A source that fails is a problem, not a crash."""
    problems: list[str] = []
    hits = search_local(query, local_files(env, libraries) | repos.files())
    if online and query.strip():
        try:
            hits += search_lcsc(query, post=post)
        except SearchError as e:
            problems.append(f"LCSC / JLCPCB could not be searched: {e}")
    return hits, problems
