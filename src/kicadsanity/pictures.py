"""Pictures of a library's parts, drawn by KiCad (PLAN-LIBVIEW §4).

- a symbol: ``kicad-cli sym export svg`` (a whole batch of symbols in one temporary library)
- a footprint: ``kicad-cli fp export svg`` (a whole batch in one temporary .pretty)
- the 3D model on its footprint: a small scratch board per footprint (``workers/
  scratch_boards.py``, one run of KiCad's Python for the batch), then ``kicad-cli pcb render``
  for a still, and ``kicad-cli pcb export glb`` for the turnable viewer (on demand)

Each picture is kept in the cache under a hash of what it shows - the symbol, the footprint
file, and for 3D the size and time of the model files it refers to - so a changed part gets a
new picture by itself and an unchanged one is never drawn again. A part KiCad cannot draw gets
a ``.failed`` note with the reason, so the page can say so instead of waiting for ever.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import sexpr
from .kicadenv import KiCadEnv, resolve_model
from .modelfetch import cache_dir

WORKER = Path(__file__).parent / "workers" / "scratch_boards.py"
SIZE = (480, 360)
ANGLE = ["--side", "top", "--rotate", "-50,0,30", "--perspective"]


def home() -> Path:
    return cache_dir().parent / "pictures"


@dataclass(frozen=True)
class Wanted:
    """One picture to have: what kind, its cache key, and what it is drawn from."""

    kind: str  # "symbol" | "footprint" | "3d"
    key: str
    source: str  # symbol: the symbol's text (flattened); footprint / 3d: the footprint file
    name: str = ""

    @property
    def path(self) -> Path:
        return home() / f"{self.key}{'.png' if self.kind == '3d' else '.svg'}"

    @property
    def failed(self) -> Path:
        return home() / f"{self.key}.failed"

    @property
    def state(self) -> str:
        """ready | failed | wanted"""
        if self.path.is_file():
            return "ready"
        return "failed" if self.failed.is_file() else "wanted"

    def reason(self) -> str:
        try:
            return self.failed.read_text(encoding="utf-8")
        except OSError:
            return ""


def _hash(*parts: str | bytes) -> str:
    h = hashlib.sha1()
    for p in parts:
        h.update(p if isinstance(p, bytes) else p.encode("utf-8"))
        h.update(b"\x1f")
    return h.hexdigest()[:20]


def symbol_wanted(node: sexpr.SList, name: str) -> Wanted:
    text = node.dumps()
    return Wanted("symbol", "S" + _hash("symbol", text), text, name)


def footprint_wanted(file: Path) -> Wanted:
    return Wanted("footprint", "F" + _hash("footprint", file.read_bytes()), str(file), file.stem)


def model_wanted(file: Path, env: KiCadEnv) -> Wanted | None:
    """The 3D still of a footprint - None when it has no 3D model at all."""
    data = file.read_bytes()
    refs = [m.arg(0) or "" for m in sexpr.parse(data.decode("utf-8")).root.find_all("model")]
    if not refs:
        return None
    stamps = []
    for ref in refs:  # an external model file that changes gives a new picture
        found = resolve_model(ref, env.variables, file.parent, set())
        if found.path is not None and found.path.is_file():
            st = found.path.stat()
            stamps.append(f"{found.path}|{st.st_size}|{st.st_mtime_ns}")
    return Wanted("3d", "M" + _hash("3d", data, *stamps), str(file), file.stem)


def _fail(w: Wanted, reason: str) -> None:
    home().mkdir(parents=True, exist_ok=True)
    w.failed.write_text(reason, encoding="utf-8")


def _cli(env: KiCadEnv, *args: str, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run([str(env.install.cli), *args], capture_output=True, text=True,
                          timeout=timeout)  # fmt: skip


def make_symbols(env: KiCadEnv, batch: list[Wanted]) -> None:
    """All of a batch of symbol pictures with one export."""
    from .libops import _HEADER
    from .settle import renamed

    batch = [w for w in batch if w.state == "wanted"]
    if not batch:
        return
    home().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kcs-pic-") as tmp:
        lib = Path(tmp) / "pictures.kicad_sym"
        # each symbol under its key: no file-name trouble with '+3V3', '~{RESET}' ...
        body = "".join(
            "\t" + renamed(sexpr.parse(w.source).root, w.key).relayout(1, "\n").dumps().lstrip()
            + "\n" for w in batch
        )  # fmt: skip
        lib.write_text(_HEADER + body + ")\n", encoding="utf-8")
        out = Path(tmp) / "out"
        out.mkdir()
        run = _cli(env, "sym", "export", "svg", "-o", str(out), str(lib))
        if len(batch) > 1 and not any(out.iterdir()):
            # KiCad could not load the batch: one symbol spoils it for all - each on its own,
            # so only that one fails (seen: a symbol extending a missing base)
            for w in batch:
                make_symbols(env, [w])
            return
        for w in batch:
            made = sorted(out.glob(f"{w.key}*.svg"))  # <key>.svg or <key>_unit1.svg, ...
            if made:
                made[0].replace(w.path)
            else:
                _fail(w, (run.stderr or run.stdout or "KiCad drew nothing").strip()[-300:])


def make_footprints(env: KiCadEnv, batch: list[Wanted]) -> None:
    """All of a batch of footprint pictures with one export."""
    batch = [w for w in batch if w.state == "wanted"]
    if not batch:
        return
    home().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kcs-pic-") as tmp:
        pretty = Path(tmp) / "pictures.pretty"
        pretty.mkdir()
        for w in batch:
            doc = sexpr.load(Path(w.source))
            doc.root.set_arg(0, w.key, quoted=True)
            (pretty / f"{w.key}.kicad_mod").write_text(doc.dumps(), encoding="utf-8")
        out = Path(tmp) / "out"
        out.mkdir()
        run = _cli(env, "fp", "export", "svg", "-o", str(out), str(pretty))
        for w in batch:
            made = out / f"{w.key}.svg"
            if made.is_file():
                made.replace(w.path)
            else:
                _fail(w, (run.stderr or run.stdout or "KiCad drew nothing").strip()[-300:])


def _scratch_boards(env: KiCadEnv, batch: list[Wanted], tmp: Path) -> dict[str, Path]:
    """key -> a scratch board holding that footprint (one run of KiCad's Python)."""
    pretty = tmp / "pictures.pretty"
    pretty.mkdir()
    jobs = []
    for w in batch:
        source = Path(w.source)
        doc = sexpr.load(source)
        doc.root.set_arg(0, w.key, quoted=True)
        for model in doc.root.find_all("model"):  # a relative path: from the footprint's folder
            ref = model.arg(0) or ""
            variable = ref.startswith(("${", "$(", "kicad-embed://"))
            if ref and not variable and not Path(ref).is_absolute():
                model.set_arg(0, (source.parent / ref).resolve().as_posix(), quoted=True)
        (pretty / f"{w.key}.kicad_mod").write_text(doc.dumps(), encoding="utf-8")
        board = str(tmp / f"{w.key}.kicad_pcb")
        jobs.append({"pretty": str(pretty), "name": w.key, "board": board})
    job, result = tmp / "job.json", tmp / "result.json"
    job.write_text(json.dumps(jobs), encoding="utf-8")
    subprocess.run([str(env.install.python), str(WORKER), str(job), str(result)],
                   capture_output=True, text=True, timeout=1800)  # fmt: skip
    try:
        done = json.loads(result.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {Path(b).stem: Path(b) for b in done.get("made", [])}


def _zoom(w: Wanted, env: KiCadEnv) -> float:
    """Zoom out for a tall part, so the angled view does not cut its top off (as the parts
    intake does): across the board against the model's height."""
    from . import stepgeom
    from .components import _model_bytes

    try:
        node = sexpr.load(Path(w.source)).root
        xs, ys = [], []
        for pad in node.find_all("pad"):
            at = [float(v) for v in pad.find("at").atoms()[:2]]
            size = [float(v) for v in pad.find("size").atoms()[:2]] if pad.find("size") else [0, 0]
            xs += [at[0] - size[0] / 2, at[0] + size[0] / 2]
            ys += [at[1] - size[1] / 2, at[1] + size[1] / 2]
        across = (max(max(xs) - min(xs), max(ys) - min(ys)) if xs else 2.0) + 4.0
        tallest = 0.0
        folder = Path(w.source).parent
        for model in node.find_all("model"):
            data = _model_bytes(model.arg(0) or "", node, None, env.variables, folder)
            is_step = data is not None and data.lstrip()[:13] == b"ISO-10303-21;"
            box = stepgeom.bounding_box(data) if is_step else None
            if box is not None:
                tallest = max(tallest, max(box.size))
        return min(1.0, across / (tallest * 1.6)) if tallest > 0 else 1.0
    except Exception:  # a picture must not fail for want of a zoom
        return 1.0


def make_models(env: KiCadEnv, batch: list[Wanted], progress=None) -> None:
    """3D stills: scratch boards for the batch, then one render each."""
    batch = [w for w in batch if w.state == "wanted"]
    if not batch:
        return
    home().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kcs-pic3d-") as tmp:
        boards = _scratch_boards(env, batch, Path(tmp))
        for index, w in enumerate(batch, start=1):
            board = boards.get(w.key)
            if board is None:
                _fail(w, "KiCad could not put the footprint on a board")
                continue
            target = Path(tmp) / f"{w.key}.png"
            zoom = _zoom(w, env)
            extra = ["--zoom", f"{zoom:.2f}"] if zoom < 1 else []
            run = _cli(env, "pcb", "render", "-o", str(target), "--width", str(SIZE[0]),
                       "--height", str(SIZE[1]), "--quality", "basic", "--background",
                       "opaque", *ANGLE, *extra, str(board), timeout=300)  # fmt: skip
            if target.is_file():
                target.replace(w.path)
            else:
                _fail(w, (run.stderr or run.stdout or "KiCad drew nothing").strip()[-300:])
            if progress:
                progress(index, len(batch))


def glb(env: KiCadEnv, footprint_file: Path) -> Path | None:
    """The footprint and its 3D model as glTF, for the turnable viewer (made on demand, kept)."""
    w = Wanted("glb", "G" + _hash("glb", footprint_file.read_bytes()), str(footprint_file))
    target = home() / f"{w.key}.glb"
    if target.is_file():
        return target
    home().mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kcs-glb-") as tmp:
        boards = _scratch_boards(env, [w], Path(tmp))
        board = boards.get(w.key)
        if board is None:
            return None
        made = Path(tmp) / "out.glb"
        _cli(env, "pcb", "export", "glb", "-o", str(made), str(board), timeout=300)
        if not made.is_file():
            return None
        made.replace(target)
    return target


# -- a library's entries ---------------------------------------------------------------------


def wanted_for(entry, env: KiCadEnv) -> dict[str, Wanted | None]:
    """The pictures of one entry (``libview.Entry``): symbol, footprint (its own, or the one
    it uses from KiCad's libraries), 3D still. None where there is nothing to draw."""
    from .components import library_symbol

    out: dict[str, Wanted | None] = {"symbol": None, "footprint": None, "3d": None}
    try:
        if entry.symbol_file:
            path = Path(entry.symbol_file)
            lib = path.parent if path.parent.suffix == ".kicad_symdir" else path
            node = library_symbol(lib, entry.name)
            if node is not None:
                out["symbol"] = symbol_wanted(node, entry.name)
        file = entry.footprint_file or entry.footprint_elsewhere
        if file and Path(file).is_file():
            out["footprint"] = footprint_wanted(Path(file))
            out["3d"] = model_wanted(Path(file), env)
    except (OSError, sexpr.SexprError, UnicodeDecodeError):
        pass
    return out


def make_all(env: KiCadEnv, entries: list, progress=None, chunk: int = 20) -> None:
    """Every picture of a library's entries that is not made yet - symbols and footprints in
    one batch each (seconds), 3D stills in chunks in the order of the page (minutes, the first
    time). ``progress(done, total)`` after each chunk."""
    wanted = [wanted_for(e, env) for e in entries]
    symbols = list({w["symbol"].key: w["symbol"] for w in wanted if w["symbol"]}.values())
    footprints = list({w["footprint"].key: w["footprint"] for w in wanted
                       if w["footprint"]}.values())  # fmt: skip
    models = list({w["3d"].key: w["3d"] for w in wanted if w["3d"]}.values())
    todo = [m for m in models if m.state == "wanted"]
    total = len(todo) + 2
    if progress:
        progress(0, total)
    make_symbols(env, symbols)
    if progress:
        progress(1, total)
    make_footprints(env, footprints)
    if progress:
        progress(2, total)
    for start in range(0, len(todo), chunk):
        make_models(env, todo[start : start + chunk])
        if progress:
            progress(2 + min(start + chunk, len(todo)), total)
