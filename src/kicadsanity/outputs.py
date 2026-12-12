"""Fabrication outputs before and after a change (PLAN-OUTPUTS, phase G1).

A *recording* is everything a design would send to manufacture - gerbers (the board's own plot
settings), drill, position, BOM, the schematic netlist, the board netlist (IPC-D-356), board
statistics - plus one SVG per layer for the picture, made from the files as they are on disk
and kept in the machine cache with a manifest (when, why, git state). *Compare* puts two
recordings side by side, file by file: same / changed / only in one of them. "Same" is exact:
KiCad writes the date into most files, and only those lines are ignored.

The real project is never written to. kicad-cli creates a missing ``.kicad_prl`` next to the
board; it is removed again when it did not exist before (as ``kicadcli`` does).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import gitops, kicadenv, outputs_detail, project, sexpr
from .kicadenv import KiCadEnv
from .modelfetch import cache_dir

KEEP = 20  # recordings kept per project, besides pinned ones (config [outputs] keep)
MANIFEST = "manifest.json"
BOM_FIELDS = "Reference,Value,Footprint,MPN,LCSC,DNP"
BOM_LABELS = "Reference,Value,Footprint,MPN,LCSC,DNP"

# Lines that carry the time of the export or the path it was made from - never a difference
# in the design. Checked on kicad-cli 10.0.1 (2026-09-27): after these are dropped, two
# exports of the same board are byte-identical.
# The project's NAME is written into several outputs too (gerber ProjectId, the job file,
# the stats metadata, the netlist's source file names): it comes from the file name, not from
# the design, so a renamed project must compare as unchanged.
_DATED = {
    "gerber": (
        re.compile(r"^%TF\.CreationDate,"),
        re.compile(r"^G04 Created by KiCad .* date "),
        re.compile(r"^%TF\.ProjectId,"),
        # the same attributes written as comments (an export set to X1-compatible output)
        re.compile(r"^G04 #@! TF\.CreationDate,"),
        re.compile(r"^G04 #@! TF\.ProjectId,"),
    ),
    "drill": (re.compile(r"^; DRILL file .* date "), re.compile(r"^; #@! TF\.CreationDate,")),
    # the job file names the project, a GUID made from its name, and every layer FILE name
    "gbrjob": (
        re.compile(r'^\s*"CreationDate":'),
        re.compile(r'^\s*"ProjectId":'),
        re.compile(r'^\s*"(Name|GUID|Path)":'),
    ),
    # the netlist: its own date, source paths, and each part's Sheetfile property value
    "netlist": (
        re.compile(r"^\t\t\(date "),
        re.compile(r"^\s*\(source "),
        re.compile(r'^\s*\(value "[^"]*\.kicad_sch"\)\s*$'),
    ),
    "ipcd356": (re.compile(r"^C\s+(File|Date|Generated)", re.I),),
    "svg": (re.compile(r"^<title>"), re.compile(r"^<!--.*(date|Created).*-->", re.I)),
    # KiCad's area figures (and the densities derived from them) vary by ~0.05 mm^2 between
    # two exports of the SAME file (10.0.1: 2754.986 / 2755.028 mm^2 seen for one board), so
    # they are not compared; a real outline or copper change shows in the gerbers anyway
    "stats": (re.compile(r'^\s*"date":'), re.compile(r'^\s*"[a-z_]*(area|density)":')),
    "position": (),
    "bom": (),
}
# Fields KiCad fills with a per-run value: the IPC-D-356 via records end in an "S" field whose
# number differs between two exports of the same board (10.0.1). Only that field is blanked.
_REWRITE = {
    "ipcd356": ((re.compile(r"^(317.*\bVIA\b.*R\d{3})S-?\d+\s*$"), r"\1S"),),
    # the project name, blanked rather than dropped so the file stays valid JSON
    "stats": ((re.compile(r'^(\s*"(?:project|board_name)": )"[^"]*"'), r'\1""'),),
}
_GERBER_SUFFIXES = {".gbr", ".gtl", ".gbl", ".gts", ".gbs", ".gtp", ".gbp", ".gto", ".gbo",
                    ".gta", ".gba", ".gm1", ".gko", ".gkr", ".g1", ".g2", ".g3", ".g4"}  # fmt: skip


def outputs_home() -> Path:
    return cache_dir().parent / "outputs"


def kind_of(rel: str) -> str:
    """What sort of output a recorded file is, by where it sits and what it is called."""
    path = Path(rel)
    top = path.parts[0] if len(path.parts) > 1 else ""
    if top == "svg":
        return "svg"
    if top == "gerbers":
        return "gbrjob" if path.suffix == ".gbrjob" else "gerber"
    if top == "drill":
        return "drill"
    return {
        "pos.csv": "position",
        "bom.csv": "bom",
        "netlist.kicad_net": "netlist",
        "board.d356": "ipcd356",
        "stats.json": "stats",
    }.get(path.name, "other")


def normalised(data: bytes, kind: str) -> bytes:
    """The file with its dated / path-carrying lines dropped and line endings unified."""
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    patterns = _DATED.get(kind, ())
    rewrites = _REWRITE.get(kind, ())
    if not patterns and not rewrites:
        return text.encode("utf-8")
    kept = []
    for line in text.split("\n"):
        if any(p.search(line) for p in patterns):
            continue
        for pattern, replacement in rewrites:
            line = pattern.sub(replacement, line)
        kept.append(line)
    return "\n".join(kept).encode("utf-8")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# -- recording --------------------------------------------------------------------------


@dataclass
class Recording:
    folder: Path
    when: str = ""
    label: str = ""
    why: str = ""
    project: str = ""
    pro: str = ""
    kicad: str = ""
    commit: str = ""
    branch: str = ""
    dirty: list[str] = field(default_factory=list)
    pinned: bool = False
    seconds: float = 0.0
    files: dict[str, str] = field(default_factory=dict)  # relative path -> sha256 (normalised)
    problems: list[str] = field(default_factory=list)  # exports that did not work

    @property
    def stamp(self) -> str:
        return self.folder.name

    def to_dict(self) -> dict:
        d = {k: v for k, v in self.__dict__.items() if k != "folder"}
        d["stamp"] = self.stamp
        return d

    def save(self) -> None:
        (self.folder / MANIFEST).write_text(json.dumps(self.to_dict(), indent=1), encoding="utf-8")

    @classmethod
    def load(cls, folder: Path) -> Recording | None:
        try:
            data = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        data.pop("stamp", None)
        known = cls.__dataclass_fields__
        return cls(folder=folder, **{k: v for k, v in data.items() if k in known})


def project_id(pro: Path) -> str:
    """Stable across a moved or renamed folder: the root schematic's uuid, else a hash of
    the project file's path."""
    root_uuid = ""
    try:
        p = project.read_project(pro)
        if p.schematic is not None:
            root_uuid = p.schematic.root_uuid
    except Exception:
        pass
    return id_for(pro, root_uuid)


def id_for(pro: Path, root_uuid: str) -> str:
    """``project_id`` for a project file that need not exist yet (a rename works it out)."""
    if root_uuid:
        return f"{pro.stem}-{root_uuid[:8]}"
    return f"{pro.stem}-{hashlib.sha1(str(pro.resolve()).encode()).hexdigest()[:8]}"


def project_home(pro: Path) -> Path:
    return outputs_home() / project_id(pro)


def board_layers(board: Path) -> list[str]:
    """Every layer the board defines, by its KiCad name (F.Cu ...), for the pictures."""
    root = sexpr.load(board).root
    layers = root.find("layers")
    if layers is None:
        return []
    # each entry is (<index> "<name>" <type> ["<user name>"]): the name is the first argument
    return [n.arg(0) for n in layers.lists() if n.arg(0)]


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-")[:40] or "outputs"


class _Exports:
    """Runs kicad-cli exports for one project into a recording folder."""

    def __init__(self, env: KiCadEnv, pro: Path, folder: Path, timeout: int = 300):
        self.cli = str(env.install.cli)
        self.pro = pro
        self.board = pro.with_suffix(".kicad_pcb")
        self.schematic = pro.with_suffix(".kicad_sch")
        self.folder = folder
        self.timeout = timeout
        self.problems: list[str] = []

    def run(self, what: str, args: list[str]) -> bool:
        try:
            done = subprocess.run(
                [self.cli, *args], capture_output=True, text=True, timeout=self.timeout
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            self.problems.append(f"{what}: {e}")
            return False
        if done.returncode != 0:
            tail = (done.stderr or done.stdout or "").strip()[-300:]
            self.problems.append(f"{what}: kicad-cli exit {done.returncode} {tail}")
            return False
        return True

    def all(self) -> None:
        b, s, out = str(self.board), str(self.schematic), self.folder
        if self.board.is_file():
            (out / "gerbers").mkdir()
            self.run("gerbers", ["pcb", "export", "gerbers", "--board-plot-params", "-o",
                                 str(out / "gerbers") + "/", b])  # fmt: skip
            (out / "drill").mkdir()
            self.run("drill", ["pcb", "export", "drill", "-o", str(out / "drill") + "/", b])
            self.run("position", ["pcb", "export", "pos", "--format", "csv", "--units", "mm",
                                  "-o", str(out / "pos.csv"), b])  # fmt: skip
            self.run(
                "board netlist", ["pcb", "export", "ipcd356", "-o", str(out / "board.d356"), b]
            )  # noqa: E501
            self.run("stats", ["pcb", "export", "stats", "--format", "json", "-o",
                               str(out / "stats.json"), b])  # fmt: skip
            layers = board_layers(self.board)
            if layers:
                (out / "svg").mkdir()
                self.run("pictures", ["pcb", "export", "svg", "--mode-multi", "--layers",
                                      ",".join(layers), "--exclude-drawing-sheet",
                                      "--page-size-mode", "2",
                                      "-o", str(out / "svg") + "/", b])  # fmt: skip
        else:
            self.problems.append("no board file: board outputs not recorded")
        if self.schematic.is_file():
            self.run("BOM", ["sch", "export", "bom", "--fields", BOM_FIELDS, "--labels",
                             BOM_LABELS, "-o", str(out / "bom.csv"), s])  # fmt: skip
            self.run(
                "netlist", ["sch", "export", "netlist", "-o", str(out / "netlist.kicad_net"), s]
            )  # noqa: E501
        else:
            self.problems.append("no schematic file: BOM and netlist not recorded")


def record(pro: Path, env: KiCadEnv, label: str = "", why: str = "manual",
           home: Path | None = None) -> Recording:  # fmt: skip
    """Export everything from the project as it is now into a new recording folder.
    ``home``: put it there, not in the project's history (a proof on a throwaway copy)."""
    pro = project.read_project(pro).pro
    elsewhere = home is not None
    home = home or project_home(pro)
    home.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = home / (f"{stamp}-{_slug(label)}" if label else stamp)
    while folder.exists():  # two in one second
        folder = folder.with_name(folder.name + "-1")
    folder.mkdir()
    started = time.perf_counter()
    prl = pro.with_suffix(".kicad_prl")
    prl_existed = prl.exists()
    try:
        exports = _Exports(env, pro, folder)
        exports.all()
    finally:
        if not prl_existed and prl.exists():
            prl.unlink()
    git = gitops.status(pro.parent)
    rec = Recording(
        folder=folder,
        when=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        label=label,
        why=why,
        project=pro.stem,
        pro=str(pro),
        kicad=kicadenv.build_version(env.install) or env.install.version,
        commit=gitops.head(pro.parent) if git.is_repo else "",
        branch=git.branch,
        dirty=sorted(git.modified + git.untracked),
        seconds=round(time.perf_counter() - started, 1),
        problems=exports.problems,
    )
    for path in sorted(p for p in folder.rglob("*") if p.is_file() and p.name != MANIFEST):
        rel = path.relative_to(folder).as_posix()
        rec.files[rel] = _sha(normalised(path.read_bytes(), kind_of(rel)))
    rec.save()
    if not elsewhere:
        prune(pro)
    return rec


def recordings(pro: Path) -> list[Recording]:
    """Newest first."""
    home = project_home(project.read_project(pro).pro)
    if not home.is_dir():
        return []
    found = [Recording.load(f) for f in sorted(home.iterdir(), reverse=True) if f.is_dir()]
    return [r for r in found if r is not None]


def find(pro: Path, which: str) -> Recording | None:
    """``latest`` / ``previous`` / a stamp (or the start of one) / a label."""
    known = recordings(pro)
    if not known:
        return None
    if which in ("", "latest"):
        return known[0]
    if which == "previous":
        return known[1] if len(known) > 1 else None
    for r in known:
        if r.stamp == which or r.stamp.startswith(which) or (r.label and r.label == which):
            return r
    return None


def pin(rec: Recording, pinned: bool = True) -> None:
    rec.pinned = pinned
    rec.save()


def forget(rec: Recording) -> None:
    shutil.rmtree(rec.folder, ignore_errors=True)


def prune(pro: Path, keep: int = KEEP) -> list[Recording]:
    """Drop the oldest unpinned recordings beyond ``keep``. Returns what was dropped."""
    unpinned = [r for r in recordings(pro) if not r.pinned]
    dropped = unpinned[keep:]
    for r in dropped:
        forget(r)
    return dropped


# -- comparing --------------------------------------------------------------------------


@dataclass
class FileResult:
    path: str  # relative, as recorded
    kind: str
    status: str  # same | changed | only_a | only_b
    details: list[str] = field(default_factory=list)  # what changed, in the file's own terms


@dataclass
class Report:
    a: Recording
    b: Recording
    files: list[FileResult] = field(default_factory=list)

    @property
    def outputs(self) -> list[FileResult]:
        """The manufacturing files; pictures are shown, not counted."""
        return [f for f in self.files if f.kind != "svg"]

    @property
    def changed(self) -> list[FileResult]:
        return [f for f in self.outputs if f.status != "same"]

    @property
    def all_same(self) -> bool:
        return not self.changed

    @property
    def kicad_note(self) -> str:
        """Said when the two were exported by different KiCad releases: a difference may then
        come from KiCad, not from the design."""
        if self.a.kicad and self.b.kicad and self.a.kicad != self.b.kicad:
            return (f"A was exported by KiCad {self.a.kicad}, B by {self.b.kicad}: a difference "
                    "may come from KiCad rather than the design")  # fmt: skip
        return ""

    @property
    def summary(self) -> str:
        n = len(self.outputs)
        if self.all_same:
            return f"{n} output files: all the same"
        names = ", ".join(_short(f.path) for f in self.changed[:6])
        more = f" and {len(self.changed) - 6} more" if len(self.changed) > 6 else ""
        same = n - len(self.changed)
        return f"{n} output files: {same} same, {len(self.changed)} changed ({names}{more})"

    def to_dict(self) -> dict:
        return {
            "a": self.a.to_dict(),
            "b": self.b.to_dict(),
            "summary": self.summary,
            "all_same": self.all_same,
            "kicad_note": self.kicad_note,
            "files": [f.__dict__ for f in self.files],
        }

    def markdown(self) -> str:
        lines = [
            f"# Outputs: {self.a.project}",
            "",
            f"A: {self.a.stamp}  {self.a.label or self.a.why}  ({self.a.when})",
            f"B: {self.b.stamp}  {self.b.label or self.b.why}  ({self.b.when})",
            "",
            self.summary,
            "",
        ]
        if self.kicad_note:
            lines[-1:-1] = ["Note: " + self.kicad_note, ""]
        words = {"same": "same", "changed": "CHANGED", "only_a": "only in A", "only_b": "only in B"}
        for f in self.files:
            lines.append(f"- {words[f.status]:10} {f.kind:9} {f.path}")
            lines += [f"      {d}" for d in f.details]
        return "\n".join(lines) + "\n"


def _short(rel: str) -> str:
    name = Path(rel).name
    # KiCad names gerbers "<project>-<layer>.<ext>": the layer is what a person wants
    stem, dot, ext = name.partition(".")
    if "-" in stem and Path(rel).parts[0] == "gerbers":
        return stem.rsplit("-", 1)[-1]
    return name


def compare(a: Recording, b: Recording, details: bool = True) -> Report:
    """Exact, per file, on the normalised contents (from the recorded hashes, so it is
    instant). With ``details``, each changed file is read and its difference described in
    its own terms (outputs_detail): a moved pad, an added hole, a changed value."""
    report = Report(a, b)
    for rel in sorted(set(a.files) | set(b.files)):
        kind = kind_of(rel)
        if rel not in a.files:
            status = "only_b"
        elif rel not in b.files:
            status = "only_a"
        else:
            status = "same" if a.files[rel] == b.files[rel] else "changed"
        result = FileResult(rel, kind, status)
        if status == "changed" and kind != "svg":
            # read both again with today's normalisation: the recorded hashes were made with
            # the normalisation of their day, and an improved one must not show as a change
            try:
                fa = normalised((a.folder / rel).read_bytes(), kind)
                fb = normalised((b.folder / rel).read_bytes(), kind)
            except OSError as e:
                result.details = [f"could not read it: {e}"]
            else:
                if fa == fb:
                    result.status = "same"
                elif details:
                    result.details = outputs_detail.describe(kind, fa, fb)
                    if result.details == [outputs_detail.EQUIVALENT]:
                        result.status, result.details = "same", []  # same objects, reordered
        report.files.append(result)
    return report


def record_from_git(pro: Path, env: KiCadEnv, revision: str, label: str = "") -> Recording:
    """A recording of the project as it was at ``revision`` (exported from a git archive in a
    temp folder; the manifest says so). PLAN-OUTPUTS G5, small enough to have now."""
    pro = project.read_project(pro).pro
    git = gitops.status(pro.parent)
    if not git.is_repo or git.root is None:
        raise RuntimeError(f"{pro.parent} is not in a git repository")
    rel_dir = pro.parent.resolve().relative_to(git.root.resolve())
    with tempfile.TemporaryDirectory(prefix="kcs-outputs-") as tmp:
        archive = Path(tmp) / "at.tar"
        done = subprocess.run(
            ["git", "-C", str(git.root), "archive", "-o", str(archive), revision,
             rel_dir.as_posix() or "."],
            capture_output=True, text=True,
        )  # fmt: skip
        if done.returncode != 0:
            why = (done.stderr or "").strip().splitlines()[-1:] or ["git archive failed"]
            raise RuntimeError(
                f"cannot read {rel_dir.as_posix() or '.'} at {revision}: {why[0]} (was the "
                "folder called something else then?)"
            )
        shutil.unpack_archive(str(archive), tmp)
        copy = Path(tmp) / rel_dir / pro.name
        rec = _record_copy(copy, pro, env, label or f"git {revision}", f"git {revision}")
    return rec


def _record_copy(copy_pro: Path, real_pro: Path, env: KiCadEnv, label: str, why: str) -> Recording:
    """Record a copy of a project but file it under the real project's history."""
    rec = record(copy_pro, env, label, why)
    home = project_home(real_pro)
    if rec.folder.parent.resolve() != home.resolve():
        # (a copy whose root schematic uuid differs, or has none: file it under the real one)
        home.mkdir(parents=True, exist_ok=True)
        target = home / rec.folder.name
        while target.exists():
            target = target.with_name(target.name + "-1")
        shutil.move(str(rec.folder), str(target))
        copy_home = rec.folder.parent
        if copy_home.is_dir() and not any(copy_home.iterdir()):
            copy_home.rmdir()
        rec.folder = target
    rec.pro = str(real_pro)
    rec.project = real_pro.stem
    rec.save()
    return rec
