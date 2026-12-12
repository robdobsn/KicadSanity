"""KiCad embedded files: read, verify and write ``(embedded_files (file ...))`` blocks.

Format (KiCad 9+), learned from KiCad's own demo libraries and verified in Phase 0:
  data      zstd-compressed bytes, base64, wrapped at 76 characters between ``|`` bars
  checksum  MurmurHash3 x64-128 (seed 0xABBA2345) of the *uncompressed* bytes, 32 hex digits
  reference ``(model "kicad-embed://<name>")``

Checksum compatibility (measured, see devdocs/PHASE0-RESULTS.md): KiCad's hash had a bug in
its final-block handling. KiCad 10.0.1 verifies ONLY that legacy form and silently drops an
embedded file carrying the corrected hash; newer KiCad verifies the corrected form and falls
back to the legacy one. The legacy checksum is therefore the only one every KiCad accepts,
and is what KiCadSanity writes. (They are identical when the length is a multiple of 16.)

KiCad's Python API does not expose its EMBEDDED_FILES class, so this is done directly.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass

try:  # Python 3.14+
    from compression import zstd
except ImportError:  # pragma: no cover - older interpreters
    from backports import zstd  # type: ignore[no-redef]

from . import sexpr

KICAD_HASH_SEED = 0xABBA2345
_LINE = 76
_MASK = 0xFFFFFFFFFFFFFFFF


def _rotl(x: int, r: int) -> int:
    return ((x << r) | (x >> (64 - r))) & _MASK


def _fmix(k: int) -> int:
    k ^= k >> 33
    k = (k * 0xFF51AFD7ED558CCD) & _MASK
    k ^= k >> 33
    k = (k * 0xC4CEB9FE1A85EC53) & _MASK
    k ^= k >> 33
    return k


def murmur3_x64_128(data: bytes, seed: int = 0, legacy_v1: bool = False) -> tuple[int, int]:
    """MurmurHash3 x64-128. Returns (h1, h2).

    ``legacy_v1`` reproduces a bug in KiCad's streaming hash (fixed upstream, kept there as
    ``addDataV1`` so old files still verify): the final partial block was zero-padded to a
    4-byte boundary and the padding was counted in the length - always adding 1-4 bytes, so
    a 12-byte remainder became a full 16 and was then skipped entirely.
    """
    c1, c2 = 0x87C37B91114253D5, 0x4CF5AD432745937F
    h1 = h2 = seed & _MASK
    blocks = len(data) // 16
    remaining = len(data) - blocks * 16
    if legacy_v1 and remaining:
        padded = remaining + 4 - (remaining + 4) % 4
        data = bytes(data) + b"\0" * (padded - remaining)
        if padded == 16:  # length & 15 == 0: KiCad never hashed this tail
            data = data[: blocks * 16]
        length = (blocks * 16 + padded) & 0xFFFFFFFF
    else:
        length = len(data) & 0xFFFFFFFF  # KiCad keeps the length in a uint32
    view = memoryview(data)
    for i in range(blocks):
        k1 = int.from_bytes(view[i * 16 : i * 16 + 8], "little")
        k2 = int.from_bytes(view[i * 16 + 8 : i * 16 + 16], "little")
        k1 = (_rotl((k1 * c1) & _MASK, 31) * c2) & _MASK
        h1 = ((_rotl(h1 ^ k1, 27) + h2) * 5 + 0x52DCE729) & _MASK
        k2 = (_rotl((k2 * c2) & _MASK, 33) * c1) & _MASK
        h2 = ((_rotl(h2 ^ k2, 31) + h1) * 5 + 0x38495AB5) & _MASK
    tail = bytes(view[blocks * 16 :])
    if len(tail) > 8:
        k2 = int.from_bytes(tail[8:], "little")
        h2 ^= (_rotl((k2 * c2) & _MASK, 33) * c1) & _MASK
    if tail:
        k1 = int.from_bytes(tail[:8], "little")
        h1 ^= (_rotl((k1 * c1) & _MASK, 31) * c2) & _MASK
    h1 ^= length
    h2 ^= length
    h1 = (h1 + h2) & _MASK
    h2 = (h2 + h1) & _MASK
    h1, h2 = _fmix(h1), _fmix(h2)
    h1 = (h1 + h2) & _MASK
    h2 = (h2 + h1) & _MASK
    return h1, h2


def kicad_checksum(data: bytes, legacy_v1: bool = False) -> str:
    h1, h2 = murmur3_x64_128(data, KICAD_HASH_SEED, legacy_v1)
    return f"{h1:016X}{h2:016X}"


@dataclass
class EmbeddedFile:
    name: str
    type: str
    data: bytes
    checksum: str

    is_stub: bool = False

    @property
    def checksum_kind(self) -> str:
        """``"current"``, ``"legacy"`` (pre-fix KiCad hash), ``"bad"``, or ``"stub"``.

        A stub has a name and checksum but no data: on a board KiCad stores each embedded
        file once at board level and leaves stubs in the footprints that use it.
        """
        if self.is_stub:
            return "stub"
        if kicad_checksum(self.data) == self.checksum:
            return "current"
        if kicad_checksum(self.data, legacy_v1=True) == self.checksum:
            return "legacy"
        return "bad"

    @property
    def checksum_ok(self) -> bool:
        return self.checksum_kind != "bad"


def _file_snippet(
    name: str,
    kind: str,
    data: bytes,
    indent: str,
    newline: str,
    legacy_v1: bool,
    with_data: bool = True,
) -> str:
    """Text of one ``(file ...)`` entry, laid out the way KiCad writes it.

    ``with_data=False`` gives the stub a footprint on a board carries (name + checksum only).
    """
    t1, t3 = indent + "\t", indent + "\t\t\t"
    data_text = ""
    if with_data:
        b64 = base64.b64encode(zstd.compress(data)).decode("ascii")
        lines = [b64[i : i + _LINE] for i in range(0, len(b64), _LINE)] or [""]
        data_text = f"{t1}(data |{(newline + t3).join(lines)}|{newline}{t1}){newline}"
    return (
        f"{indent}(file{newline}"
        f"{t1}(name {sexpr.quote(name)}){newline}"
        f"{t1}(type {kind}){newline}"
        f"{data_text}"
        f'{t1}(checksum "{kicad_checksum(data, legacy_v1)}"){newline}'
        f"{indent})"
    )


def _layout(container: sexpr.SList) -> tuple[str, str, str]:
    child_ws = container.child_indent()  # newline + indentation of the container's children
    newline = "\r\n" if "\r\n" in child_ws else "\n"
    return child_ws, newline, child_ws.replace("\r", "").replace("\n", "")


def _put_file(
    container: sexpr.SList, name: str, data: bytes, legacy_v1: bool, with_data: bool
) -> None:
    """Add or replace ``name`` in the container's ``(embedded_files ...)`` block."""
    child_ws, newline, indent = _layout(container)
    block = container.find("embedded_files")
    if block is None:
        block = sexpr.SList([sexpr.Atom("embedded_files", ws="")], close_ws=child_ws)
        anchor = container.find("embedded_fonts")
        if anchor is None:  # keep it ahead of any model entries, as KiCad does
            models = container.find_all("model")
            if models:
                index = container.items.index(models[0])
                anchor = container.items[index - 1] if index > 0 else None
        container.insert_after(block, after=anchor)
    for existing in block.find_all("file"):
        if existing.get("name") == name:
            block.remove(existing)
    snippet = _file_snippet(name, "model", data, indent + "\t", newline, legacy_v1, with_data)
    file_node = sexpr.parse(snippet).root
    block.insert_after(file_node)
    file_node.ws = newline + indent + "\t"
    block.close_ws = child_ws


def remove_embedded(container: sexpr.SList, name: str) -> bool:
    """Drop the embedded file ``name`` (e.g. a model that has been replaced). True if found."""
    block = container.find("embedded_files")
    for entry in block.find_all("file") if block is not None else []:
        if entry.get("name") == name:
            block.remove(entry)
            return True
    return False


def prune_unused_models(board: sexpr.SList) -> list[str]:
    """Drop embedded 3D models nothing refers to any more: at board level, the data no
    ``kicad-embed://`` model reference on the board names, and in each footprint, stubs its own
    models do not name. KiCad itself keeps them, and saves them again (measured 2026-10-27: a
    board relinked to library files stayed 13.8 MB). Returns the names dropped at board level."""

    def prune(container: sexpr.SList, used: set[str]) -> list[str]:
        block = container.find("embedded_files")
        if block is None:
            return []
        dropped = []
        for entry in list(block.find_all("file")):
            if entry.get("type") == "model" and entry.get("name") not in used:
                block.remove(entry)
                dropped.append(entry.get("name") or "")
        if dropped and not block.find_all("file"):
            container.remove(block)
        return dropped

    def names(container: sexpr.SList) -> set[str]:
        return {(m.arg(0) or "")[len(EMBED_SCHEME):] for m in container.walk()
                if m.head == "model" and (m.arg(0) or "").startswith(EMBED_SCHEME)}  # fmt: skip

    for fp in board.find_all("footprint"):
        prune(fp, names(fp))
    return prune(board, names(board))


def embedded_checksum(container: sexpr.SList, name: str) -> str | None:
    block = container.find("embedded_files")
    for f in block.find_all("file") if block is not None else []:
        if f.get("name") == name:
            return f.get("checksum")
    return None


def embed_model(
    footprint: sexpr.SList,
    name: str,
    data: bytes,
    replace_ref: str | None = None,
    legacy_v1: bool = True,
    board: sexpr.SList | None = None,
) -> None:
    """Embed ``data`` as 3D model ``name`` in a footprint node and point a model at it.

    ``replace_ref``: an existing ``(model "<ref>" ...)`` to repoint (keeping its offset,
    scale and rotation). Otherwise a new model entry with identity transform is added.

    ``board``: the ``kicad_pcb`` root when the footprint is on a board. KiCad keeps each
    embedded file once at board level and a data-less stub in every footprint using it, so
    names share one namespace per board: reusing a name for different data is refused.
    """
    if board is not None:
        existing = embedded_checksum(board, name)
        if existing is not None and existing != kicad_checksum(data, legacy_v1):
            raise ValueError(f"the board already embeds a different file named {name!r}")
        if existing is None:
            _put_file(board, name, data, legacy_v1, with_data=True)
    _put_file(footprint, name, data, legacy_v1, with_data=board is None)

    target = EMBED_SCHEME + name
    model = None
    if replace_ref is not None:
        model = next((m for m in footprint.find_all("model") if m.arg(0) == replace_ref), None)
    if model is not None:
        model.set_arg(0, target, quoted=True)
    else:
        add_model(footprint, target)


def add_model(footprint: sexpr.SList, ref: str) -> sexpr.SList:
    """Add ``(model "<ref>" ...)`` with identity offset, scale and rotation; returns it."""
    _, newline, indent = _layout(footprint)
    i1, i2 = indent + "\t", indent + "\t\t"
    text = (
        f"(model {sexpr.quote(ref)}{newline}"
        + "".join(
            f"{i1}({key}{newline}{i2}(xyz {v} {v} {v}){newline}{i1}){newline}"
            for key, v in (("offset", 0), ("scale", 1), ("rotate", 0))
        )
        + f"{indent})"
    )
    footprint.insert_after(sexpr.parse(text).root)
    return footprint.find_all("model")[-1]


EMBED_SCHEME = "kicad-embed://"


def read_embedded(container: sexpr.SList) -> list[EmbeddedFile]:
    """Embedded files of a footprint / board / symbol node (decompressed)."""
    block = container.find("embedded_files")
    if block is None:
        return []
    out = []
    for f in block.find_all("file"):
        data_node = f.find("data")
        has_data = data_node is not None and len(data_node.items) > 1
        raw = data_node.items[1].raw if has_data else "||"
        packed = base64.b64decode("".join(raw.strip("|").split()))
        out.append(
            EmbeddedFile(
                name=f.get("name") or "",
                type=f.get("type") or "",
                data=zstd.decompress(packed) if packed else b"",
                checksum=f.get("checksum") or "",
                is_stub=not has_data,
            )
        )
    return out
