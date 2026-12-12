"""Scan projects and libraries into plain data (dicts) for the CLI, reports and the UI."""

from __future__ import annotations

from collections import Counter
from functools import cache
from pathlib import Path

from . import (
    catalogue,
    catchecks,
    checks,
    classify,
    components,
    config,
    gitops,
    kicadcli,
    kicadenv,
    kicadupdates,
    libchecks,
    nicknames,
    overrides,
    partfields,
    rohs,
    sexpr,
    standards,
    state,
    structure,
    swap,
    sync,
    waivers,
)
from .checks import INFO, WARNING, Issue
from .classify import ProjectSources
from .kicadenv import KiCadEnv, resolve_model
from .library import Library, resolve_symbol_footprint, scan_library
from .project import Project, read_project, split_lib_id

# which field holds a part number is worked out in ``partfields`` (PLAN D12): every tool and
# importer names them differently


def _git_block(git: gitops.GitStatus) -> dict:
    return {
        "lamp": git.lamp,
        "summary": git.summary,
        "label": git.label,
        "remote": git.remote_url,
        "branch": git.branch,
        "root": str(git.root) if git.root else "",
        "gate_open": git.gate_open(),
    }


def _source_text(src: classify.Source | None) -> str:
    if src is None:
        return ""
    return f"{src.kind}: {src.library}" if src.library and src.kind != classify.LOCAL else src.kind


def _part_rows(project: Project, sources: ProjectSources, issues: list[Issue]) -> list[dict]:
    """One row per reference designator, joining symbol, footprint and 3D model."""
    issue_count = Counter(i.target for i in issues)
    symbol_src = {u.ref: (u, s) for u, s in sources.symbols.values() if not u.is_power}
    rows: dict[str, dict] = {}
    for ref, (use, src) in symbol_src.items():
        rows[ref] = {
            "ref": ref,
            "value": use.value,
            "symbol": use.lib_id,
            "symbol_source": _source_text(src),
            "symbol_kind": src.kind,
            "sym_footprint": use.footprint,
            "footprint": "",
            "footprint_source": "",
            "footprint_kind": "",
            "model": "",
            "model_kind": "",
            "mpn": partfields.mpn(use.fields),
            "lcsc": partfields.lcsc(use.fields),
            "mouser": partfields.mouser(use.fields),
            "manufacturer": partfields.manufacturer(use.fields),
            "in_bom": use.in_bom,
            "dnp": use.dnp,
            "issues": issue_count.get(ref, 0),
        }
    for fp, src in sources.footprints.values():
        row = rows.setdefault(
            fp.ref,
            {
                "ref": fp.ref, "value": fp.value, "symbol": "", "symbol_source": "not in schematic",
                "symbol_kind": "", "sym_footprint": "", "mpn": "", "lcsc": "",
                "issues": issue_count.get(fp.ref, 0),
            },
        )  # fmt: skip
        models = sources.models.get(fp.uuid, [])
        kinds = [m.kind for m in models]
        worst = next(
            (
                k
                for k in ("missing", "none", "external", "embedded", "library", "stock", "exempt")
                if k in kinds
            ),
            "",  # fmt: skip
        )
        row.update(
            footprint=fp.fpid,
            footprint_source=_source_text(src),
            footprint_kind=src.kind,
            model=worst,
            model_kind=worst,
            layer=fp.layer,
        )
    return sorted(rows.values(), key=lambda r: _ref_key(r["ref"]))


def _component_records(pro: Path, env: KiCadEnv, cat, stock) -> list[dict]:
    """One record per component (``components``), as plain data for the page."""
    try:
        if cat is None:
            cat = catalogue.build(env, config.load().libraries, [])
        if stock is None:
            stock = catalogue.stock_footprints(env)
        return [c.to_dict() for c in components.components(pro, env, cat, stock)]
    except Exception as e:  # one part of the scan must never take the page down
        return [{"error": f"{type(e).__name__}: {e}"}]


def _ref_key(ref: str) -> tuple[str, int, str]:
    prefix = ref.rstrip("0123456789")
    digits = ref[len(prefix) :]
    return (prefix, int(digits) if digits else 0, ref)


def _pad_sizes(sizes: list[tuple[float, float]]) -> str:
    unique = sorted({(round(max(s), 3), round(min(s), 3)) for s in sizes if s and max(s) > 0})
    return ", ".join(f"{a:g} x {b:g} mm" for a, b in unique)


def _loose_mounting_holes(project: Project, env: KiCadEnv) -> list[Issue]:
    """Drilled pads an importer wrapped in one-off footprints, where a stock mounting hole of
    the same drill exists (what F-SWAP would propose)."""
    if project.schematic is None:
        return []
    _, tables = env.for_project(project.dir)
    symbol_refs = {s.ref for s in project.schematic.symbols}
    by_ref = {fp.ref: fp for fp in project.board.footprints}
    found = []
    for c in swap.mounting_holes(project.board.footprints, tables, symbol_refs):
        pad = by_ref[c.ref].pads[0]
        found.append(
            Issue(
                "P-FP-11",
                checks.WARNING,
                c.ref,
                f"a loose drilled pad ({pad.drill:g} mm hole, {max(pad.size):g} mm land) in a "
                f"one-off footprint: the standard {c.nickname}:{c.name} matches it"
                + (f" (and it would be called {c.new_ref})" if c.new_ref else ""),
                ["F-SWAP"],
                {"wanted": f"{c.nickname}:{c.name}", "new_ref": c.new_ref},
            )
        )
    return found


def _differs_from_library(project: Project, env: KiCadEnv, uuids: list[str]) -> list[Issue]:
    """Footprints KiCad's DRC reports as 'does not match copy in library' - sorted into
    "only rounding" (F-REFRESH takes a fresh copy) and "really different" (a person decides)."""
    if not uuids or project.board is None:
        return []
    _, tables = env.for_project(project.dir)
    nodes = {n.get("uuid"): n for n in sexpr.load(project.board.file).root.find_all("footprint")}
    found = []
    for fp in project.board.footprints:
        if fp.uuid not in uuids:
            continue
        row = tables.footprints.get(fp.nickname)
        try:
            library_fp = sexpr.load(row.path / f"{fp.name}.kicad_mod").root
        except (AttributeError, OSError, sexpr.SexprError):
            continue
        differs = swap.library_difference(nodes[fp.uuid], library_fp)
        if not differs:
            changes = swap.attribute_change(nodes[fp.uuid], library_fp)
            found.append(
                Issue(
                    "P-FP-12",
                    checks.WARNING,
                    fp.ref,
                    f"KiCad reports that it does not match its copy in library '{fp.nickname}'"
                    + (f" - same pads and drawing, but the library's copy has other "
                       f"attributes: a fresh copy is the same part, and {changes}"
                       if changes else
                       " - only by rounding: a fresh copy from the library changes nothing that "
                       "matters"),  # fmt: skip
                    ["F-REFRESH"],
                )
            )
        else:
            found.append(
                Issue(
                    "P-FP-12",
                    checks.WARNING,
                    fp.ref,
                    f"differs from its copy in library '{fp.nickname}': " + "; ".join(differs),
                    ["F-REFRESH"],
                    {
                        "decision": f"P-FP-12|{fp.ref}|{fp.fpid}",
                        "library_copy": fp.fpid,
                        "differences": differs,
                    },  # fmt: skip
                )
            )
    return found


def _blocked_standard_footprints(project: Project, env: KiCadEnv) -> list[Issue]:
    """Parts that should be on a standard (stock) footprint but could not be moved to it,
    from what earlier plans learned - as long as the part still has the footprint it had.

    Refused by KiCad's DRC = the board can be changed to make room: a warning, with what to do.
    Pads that do not line up = no standard footprint fits this part: information only.
    """
    found: list[Issue] = []
    _, tables = env.for_project(project.dir)
    stale = state.out_of_date_refusals(project.pro, project.board.layout_stamp)
    for key, why in state.refused_swaps(project.pro).items():
        ref, old_name, wanted = (key.split("|", 2) + ["", ""])[:3]
        fp = next((f for f in project.board.footprints if f.ref == ref), None)
        if fp is None or fp.name != old_name or fp.fpid == wanted:
            continue  # the part has changed since: what was learned no longer applies
        if "do not line up" in why:
            found.append(
                Issue(
                    "P-FP-10",
                    INFO,
                    ref,
                    f"no standard footprint fits: {wanted} was tried, but {why}",
                    [],
                    {"blocked": "geometry", "wanted": wanted, "current": fp.fpid, "reason": why},
                )
            )
            continue
        nick, name = split_lib_id(wanted)
        row = tables.footprints.get(nick)
        wanted_pads = ""
        if row is not None and row.path is not None:
            try:
                root = sexpr.load(row.path / f"{name}.kicad_mod").root
                sizes = [tuple(float(v) for v in p.find("size").atoms()[:2])
                         for p in root.find_all("pad") if p.find("size")]  # fmt: skip
                wanted_pads = _pad_sizes(sizes)
            except (OSError, ValueError, sexpr.SexprError):
                pass
        found.append(
            Issue(
                "P-FP-10",
                checks.WARNING,
                ref,
                (
                    f"the standard footprint {wanted} was refused by KiCad's design-rule check "
                    f"({why}) - but the board's layout has changed since, so that may no longer "
                    "be true: 'Preview fixes' tries it again"
                    if key in stale
                    else f"cannot use the standard footprint {wanted} yet - KiCad's design-rule "
                    f"check says it would cause: {why}"
                ),
                ["F-SWAP"],
                {
                    "blocked": "drc",
                    "out_of_date": key in stale,
                    "decision": f"P-FP-10|{key}",
                    "wanted": wanted,
                    "current": fp.fpid,
                    "reason": why,
                    "current_pads": _pad_sizes([p.size for p in fp.pads]),
                    "wanted_pads": wanted_pads,
                },
            )
        )
    return found


def scan_project(
    path: Path, env: KiCadEnv | None = None, rules: bool = False, detail: bool = True,
    cat=None, stock=None,
) -> dict:  # fmt: skip
    """Everything KiCadSanity knows about one project. ``rules`` also runs KiCad ERC/DRC.
    ``cat`` / ``stock``: the catalogue of the libraries and KiCad's footprint index, for where
    else each part is (PLAN-COMPONENTS); built here when not given (both are quick once their
    files have been read: they are cached by size and time)."""
    env = env or kicadenv.discover()
    project = read_project(path)
    git = gitops.status(project.dir)
    sources = None if project.needs_upgrade else classify.classify_project(project, env)
    issues = checks.check_project(project, sources or ProjectSources())
    if git.is_repo and git.root is not None:
        # KiCad's working folders (.history/, <project>-backups/) belong in .gitignore - on
        # every project in git, whether or not KiCad has made them yet (2026-10-17)
        missing = gitops.kicad_ignore_missing(git.root)
        if missing:
            tracked = gitops.tracked_paths(git.root, ".history", "*-backups/*", "*.kicad_prl",
                                           "fp-info-cache")  # fmt: skip
            text = f"KiCad's working files are not in .gitignore: {', '.join(missing)}"
            if tracked:
                text += (f"; already committed: {', '.join(tracked[:3])}"
                         + (" ..." if len(tracked) > 3 else "")
                         + " - 'git rm -r --cached' takes them out of the next commit")  # fmt: skip
            issues.append(
                Issue(
                    "P-GIT-01",
                    WARNING if tracked else INFO,
                    project.name,
                    text,
                    ["F-GITIGNORE"],
                    {"missing": missing, "tracked": tracked},
                )
            )
    issues += nicknames.project_issues(project, env)  # the board's own library tables
    # every part from a shared library, no library of the board's own (PLAN-SYNC)
    sync_found = None
    if not project.needs_upgrade:
        sync_found = sync.detect(project, env, config.load().home_for(project.dir))
        issues += sync.issues(sync_found)
        sync_states = [] if sync_found.archived else sync.assess(project, env)
        issues += sync.record_issues(sync_states)
    if project.board and not project.needs_upgrade:
        issues += _loose_mounting_holes(project, env)
        issues += overrides.check_overrides(env, project)
        issues += _blocked_standard_footprints(project, env)
        # 'swap to a standard footprint' is only a fix for a part that HAS a standard
        # equivalent (seen for real: '6 of 7 findings have an automatic fix' - none had)
        _, tables = env.for_project(project.dir)
        swappable = {c.ref for c in swap.candidates(project.board.footprints, tables)[0]}
        for issue in issues:
            if "F-SWAP" in issue.fixers and issue.check != "P-FP-10":
                refs = {t.strip() for t in issue.target.split(",")}
                if not refs & swappable:
                    issue.fixers = [f for f in issue.fixers if f != "F-SWAP"]
    # findings a person decided to live with stay visible, but no longer count as warnings
    accepted = state.accepted_decisions(project.pro)
    for issue in issues:
        if issue.evidence.get("decision") in accepted:
            issue.severity = INFO
            issue.evidence["accepted"] = True
    waived = waivers.read(project.dir)  # and the ones waived with a note, in kicadsanity.toml
    sch, board = project.schematic, project.board
    rohs_block = None
    if sources and not project.needs_upgrade:
        rohs_block, found = rohs.for_scan(
            project.pro, _part_rows(project, sources, []),
            config.load().rohs_certificate_required,
        )  # fmt: skip
        issues += [Issue(check, severity, target, text) for check, severity, target, text in found]
    waivers.apply(issues, waived)
    result = {
        "project": project.name,
        "path": str(project.pro),
        "dir": str(project.dir),
        "schematic": str(sch.root_file) if sch else "",
        "board": str(board.file) if board else "",
        "needs_upgrade": project.needs_upgrade,
        "git": _git_block(git),
        "part_count": len({s.ref for s in sch.symbols if not s.is_power}) if sch else 0,
        "sources": {k: dict(v) for k, v in sources.counts().items()} if sources else {},
        "summary": checks.summarise(issues),
        "issues": [i.to_dict() for i in issues],
    }
    if rohs_block is not None:
        result["rohs"] = rohs_block
    if sync_found is not None:
        result["sync"] = sync.block(sync_found) | {"parts": sync.record_counts(sync_states)}
    if detail and sources:
        result["parts"] = _part_rows(project, sources, issues)
    if detail and not project.needs_upgrade:
        # what KiCad's own updates would change: on a finished board, nothing (GUIDELINES)
        result["kicad_updates"] = kicadupdates.predict(project, env)
        result["components"] = _component_records(project.pro, env, cat, stock)
        # the standard parts (PLAN-STANDARDS): every component against the libraries' lists
        roots = config.load().libraries
        _, std_tables = env.for_project(project.dir)
        std_nicks = {row.path.resolve(): nick for nick, row in std_tables.symbols.items()
                     if row.path is not None and not row.disabled}  # fmt: skip
        std_issues, result["standards"] = standards.issues_for(
            result["components"], standards.merge(roots), roots, std_nicks
        )
        why = standards.exemption(project.dir)
        if why:  # a board that is not part of the standardisation (Robot-main: made in volume)
            std_issues = []
            result["standards"]["exempt"] = why
        if std_issues:
            issues += std_issues
            waivers.apply(issues, waived)
            result["issues"] = [i.to_dict() for i in issues]
            result["summary"] = checks.summarise(issues)
    if rules and not project.needs_upgrade:
        if sch:
            result["erc"] = kicadcli.run_erc(env, sch.root_file).to_dict()
        if board:
            result["drc"] = kicadcli.run_drc(env, board.file).to_dict()
        fonts = sorted(
            {f for tool in ("erc", "drc") for f in result.get(tool, {}).get("missing_fonts", [])}
        )
        for font in fonts:
            issues.append(
                Issue(
                    "P-FONT-01",
                    INFO,
                    font,
                    "font is not installed on this machine: KiCad substitutes another, so text "
                    "may render differently (EasyEDA imports use NotoSerifCJK)",
                )
            )
        stale = _differs_from_library(project, env, result.get("drc", {}).get("lib_mismatch", []))
        for issue in stale:
            if issue.evidence.get("decision") in accepted:
                issue.severity = INFO
                issue.evidence["accepted"] = True
        issues += stale
        if fonts or stale:
            waivers.apply(issues, waived)
            result["issues"] = [i.to_dict() for i in issues]
            result["summary"] = checks.summarise(issues)
    return result


def _footprint_file_models(mod_file: Path) -> tuple[tuple[str, ...], frozenset[str]]:
    try:
        st = mod_file.stat()
        stamp = (st.st_size, st.st_mtime_ns)
    except OSError:
        stamp = ()
    return _footprint_file_models_at(mod_file, stamp)


@cache
def _footprint_file_models_at(
    mod_file: Path, stamp: tuple
) -> tuple[tuple[str, ...], frozenset[str]]:
    # cached on size + time, not the path: the dashboard runs for days and a model added to a
    # footprint must show on the next scan
    root = sexpr.load(mod_file).root
    files = root.find("embedded_files")
    names = frozenset(f.get("name") or "" for f in files.find_all("file")) if files else frozenset()
    return tuple(m.arg(0) or "" for m in root.find_all("model")), names


# a footprint's models, judged by the worst of them (GUIDELINES section 2: a library file
# linked through its variable, or KiCad's own, is right; embedded or by a path is not)
_MODEL_WORST_FIRST = ("missing", "external", "embedded", "library", "stock")


def _model_state(mod_file: Path, env: KiCadEnv) -> str:
    try:
        refs, embedded = _footprint_file_models(mod_file)
    except (sexpr.SexprError, OSError, UnicodeDecodeError):
        return "unreadable"
    if not refs:
        return "none"
    kinds = [resolve_model(r, env.variables, None, set(embedded)).kind for r in refs]
    return next(k for k in _MODEL_WORST_FIRST if k in kinds)


def _library_rows(lib: Library, env: KiCadEnv) -> tuple[list[dict], list[dict]]:
    fp_files = {
        (fl.default_nickname, f.name): f.file for fl in lib.footprint_libs for f in fl.footprints
    }
    tables = env.global_tables()
    symbol_rows = []
    for sym_lib, sym in lib.symbols:
        state, detail = resolve_symbol_footprint(sym.footprint, lib, env)
        nick, name = split_lib_id(sym.footprint)
        mod_file = fp_files.get((nick, name))
        if mod_file is None and state in ("ok", "stock"):
            row = tables.footprints.get(nick)
            mod_file = row.path / f"{name}.kicad_mod" if row and row.path else None
        exempt = not libchecks.symbol_needs_footprint(sym) or bool(sym.extends)
        symbol_rows.append(
            {
                "library": sym_lib.default_nickname,
                "name": sym.name,
                "description": sym.fields.get("Description")
                or sym.fields.get("ki_description", ""),
                "footprint": sym.footprint,
                "footprint_state": "exempt" if exempt and state == "empty" else state,
                "footprint_detail": detail,
                "model_state": _model_state(mod_file, env) if mod_file else "",
                "mpn": partfields.mpn(sym.fields),
                "lcsc": partfields.lcsc(sym.fields),
                "datasheet": sym.fields.get("Datasheet", ""),
                "extends": sym.extends or "",
                "file": str(sym_lib.path),
            }
        )
    footprint_rows = []
    for fp_lib, fp in lib.footprints:
        kinds = [m.kind for m in fp.models]
        state = next(
            (k for k in _MODEL_WORST_FIRST if k in kinds), "none"
        )
        if state == "none" and not libchecks.footprint_needs_model(fp, fp_lib.path.stem):
            state = "exempt"
        footprint_rows.append(
            {
                "library": fp_lib.default_nickname,
                "name": fp.name,
                "pads": fp.pad_count,
                "model_state": state,
                "model": ", ".join(fp.model_refs),
                "file": str(fp.file),
            }
        )
    return symbol_rows, footprint_rows


def _library_block(lib: Library, path: Path, env: KiCadEnv, detail: bool) -> dict:
    git = gitops.status(path)
    issues, score = libchecks.check_library(lib, env, git)
    structural = structure.check_structure(lib, env=env) if lib.present else []
    issues = structural + issues
    if lib.present:  # the standard-parts list this library holds, and the symbols it marks
        roots = list(config.load().libraries)
        if path.resolve() not in {Path(r).resolve() for r in roots}:
            roots.append(path)
        issues += standards.library_issues(path, standards.merge(roots), roots,
                                           env.global_tables())  # fmt: skip
        waivers.apply(issues, waivers.read(path))  # the ones a person judged acceptable
    subs = [
        {
            "kind": "symbols",
            "name": s.path.relative_to(lib.root).as_posix(),
            "nicknames": s.nicknames,
            "items": len(s.symbols),
            "folder_style": s.folder_style,
            "path": str(s.path),
        }
        for s in lib.symbol_libs
    ] + [
        {
            "kind": "footprints",
            "name": f.path.relative_to(lib.root).as_posix(),
            "nicknames": f.nicknames,
            "items": len(f.footprints),
            "path": str(f.path),
        }
        for f in lib.footprint_libs
    ]
    result = {
        "library": lib.name,
        "path": str(path),
        "present": lib.present,
        "git": _git_block(git),
        "counts": {
            "symbol_libs": len(lib.symbol_libs),
            "symbols": len(lib.symbols),
            "footprint_libs": len(lib.footprint_libs),
            "footprints": len(lib.footprints),
            "model_files": len(lib.model_files),
            "legacy_files": len(lib.legacy_files),
            "registered": sum(1 for s in subs if s["nicknames"]),
            "sub_libraries": len(subs),
        },
        "sub_libraries": subs,
        "completeness": score.to_dict(),
        "summary": checks.summarise(issues),
        "issues": [i.to_dict() for i in issues],
        "structure": {"verdict": structure.verdict(structural), "count": len(structural)},
    }
    if detail and lib.present:
        result["symbols"], result["footprints"] = _library_rows(lib, env)
    return result


def scan_library_path(path: Path, env: KiCadEnv | None = None, detail: bool = True) -> dict:
    env = env or kicadenv.discover()
    return _library_block(scan_library(path, env), path, env, detail)


def _summarise_dicts(issues: list[dict]) -> dict:
    by_check = Counter(i["check"] for i in issues)
    by_severity = Counter(i["severity"] for i in issues)
    return {"by_check": dict(sorted(by_check.items())), "by_severity": dict(by_severity)}


def overview(
    libraries: list[Path], projects: list[Path], rules: bool = False, detail: bool = True,
    stock_matches: bool = True, keep: dict | None = None, fresh: bool = False,
) -> dict:  # fmt: skip
    """The dashboard: every library and every project, plus cross-library findings.
    ``keep``: given a dict, the catalogue and KiCad's footprint index built here are put in it
    ("catalogue", "stock") - a later scan of one project uses them instead of building them
    again (5 s), until the next full scan."""
    env = kicadenv.discover()
    scanned = [(p, scan_library(p, env)) for p in libraries]
    result = {
        "kicad": {"version": env.install.version, "root": str(env.install.root),
                  "build": kicadenv.build_version(env.install)},  # fmt: skip
        "libraries": [_library_block(lib, p, env, detail) for p, lib in scanned],
        "cross_library_issues": [],
        "projects": [],
    }
    # who uses what: the catalogue over every library and every project the app knows -
    # first, so that each project's components can say where else their parts are
    try:
        cat = catalogue.build(env, libraries, projects, cached=not fresh)
    except Exception as e:  # never take the dashboard down for this
        cat = catalogue.Catalogue(problems=[f"{type(e).__name__}: {e}"])
    try:
        stock_index = catalogue.stock_footprints(env) if stock_matches else {}
    except Exception:
        stock_index = {}
    if keep is not None:
        keep.update(catalogue=cat, stock=stock_index)
    # a board whose files, libraries, KiCad tables, settings and this code are as they were
    # at its last scan gets that scan's result back (scancache) - most boards, most of the time
    from . import scancache

    libraries_digest = scancache.libraries_stamp(libraries)
    environment_digest = scancache.environment_stamp(env)
    for pro in projects:
        try:
            result["projects"].append(scancache.scan(
                pro, env, rules, detail, cat, stock_index, libraries, libraries_digest,
                environment_digest, fresh))  # fmt: skip
        except Exception as e:  # one unreadable project must not take the dashboard down
            result["projects"].append(
                {"project": pro.stem, "path": str(pro), "error": f"{type(e).__name__}: {e}"}
            )
    try:
        stock = stock_index if stock_matches else None
        across, per_root = catchecks.check_catalogue(cat, env, libraries, stock)
    except Exception as e:  # never take the dashboard down for this
        cat.problems.append(f"catalogue checks: {type(e).__name__}: {e}")
        across, per_root = [], {}
    result["cross_library_issues"] = [i.to_dict() for i in across]
    result["catalogue"] = {
        "boards_known": len(cat.projects),
        "entities": len(cat.entities),
        "problems": cat.problems,
    }
    for block, root in zip(result["libraries"], libraries, strict=True):
        block["usage"] = catalogue.usage_block(cat, root)
        extra = [i.to_dict() for i in per_root.get(str(root), [])]
        if extra:
            block["issues"] = block["issues"] + extra
            block["summary"] = _summarise_dicts(block["issues"])
        attach_used_by(block)
    return result


def attach_used_by(block: dict) -> None:
    """Each symbol / footprint row of a library gets its 'Used by' text. The rows name a
    .kicad_symdir by its folder, the catalogue each symbol by its own file in it - so both are
    keyed by (kind, the file or the symdir folder, name). Seen for real (2026-10-02): the
    column was empty for every symbol once the library was one symbol per file."""
    used_by = {}
    for key, text in block["usage"]["used_by"].items():
        kind, file, name = key.split("|", 2)
        folder = Path(file).parent
        used_by[(kind, str(folder if folder.suffix == ".kicad_symdir" else file), name)] = text
    for kind, rows in (("symbol", block.get("symbols", [])),
                       ("footprint", block.get("footprints", []))):  # fmt: skip
        for row in rows:
            row["used_by"] = used_by.get((kind, row["file"], row["name"]), "")
