"""`kcs` command line entry point. A thin layer over scan / config / report."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import __version__, sexpr

KICAD_SUFFIXES = {".kicad_sch", ".kicad_pcb", ".kicad_sym", ".kicad_mod"}
SKIP_DIRS = {".history", ".git", ".venv", "node_modules"}
_SOURCE_ORDER = ("library", "stock", "embedded", "local", "external", "missing", "none")
RETRY_HELP = "try footprint swaps again that KiCad refused for this project before"


def _print_issue_groups(issues: list[dict], limit: int = 8) -> None:
    by_check: dict[str, list[dict]] = {}
    for issue in issues:
        by_check.setdefault(issue["check"], []).append(issue)
    for check, group in sorted(by_check.items()):
        first = group[0]
        targets = ", ".join(i["target"] for i in group[:limit])
        targets += " ..." if len(group) > limit else ""
        print(f"  {check:10} {first['severity']:7} x{len(group):<3} {first['message']}")
        print(f"             {targets}")
        from . import fixes, promote  # only fixers that exist: planned ones are not promised

        built = set(fixes.DESCRIPTIONS) | set(promote.DESCRIPTIONS)
        ready = [f for f in first["fixers"] if f in built]
        if ready:
            print(f"             fix: {', '.join(ready)}")


def _sources_line(counts: dict[str, int]) -> str:
    return ", ".join(f"{k} {counts[k]}" for k in _SOURCE_ORDER if counts.get(k)) or "-"


def _severity_line(summary: dict) -> str:
    s = summary["by_severity"]
    return f"{s.get('error', 0)} error, {s.get('warning', 0)} warning, {s.get('info', 0)} info"


# -- commands -----------------------------------------------------------------------


def cmd_roundtrip(args: argparse.Namespace) -> int:
    """Parse and re-serialise every KiCad file; report any that are not byte-identical."""
    started = time.perf_counter()
    count = failed = total_bytes = 0
    for root in (Path(p) for p in args.paths):
        files = [root] if root.is_file() else root.rglob("*")
        for f in files:
            if f.suffix not in KICAD_SUFFIXES or SKIP_DIRS & set(f.parts) or not f.is_file():
                continue
            count += 1
            try:
                with open(f, encoding="utf-8", newline="") as fh:
                    text = fh.read()
                total_bytes += len(text)
                if sexpr.parse(text).dumps() != text:
                    failed += 1
                    print(f"MISMATCH  {f}")
            except (sexpr.SexprError, UnicodeDecodeError, OSError) as e:
                failed += 1
                print(f"ERROR     {f}: {e}")
    secs = time.perf_counter() - started
    print(f"{count} files, {total_bytes / 1e6:.1f} MB, {failed} failed, {secs:.1f}s")
    return 1 if failed else 0


def cmd_env(args: argparse.Namespace) -> int:
    """Show the KiCad environment KiCadSanity sees."""
    from . import kicadenv

    env = kicadenv.discover()
    print(f"KiCad {env.install.version} at {env.install.root}")
    print(f"config  {env.config_dir}")
    for name, value in sorted(env.variables.values.items()):
        print(f"  ${{{name}}} = {value}   [{env.variables.sources[name]}]")
    tables = env.global_tables()
    for label, rows in (("symbol", tables.symbols), ("footprint", tables.footprints)):
        own = [r for r in rows.values() if not r.is_stock]
        print(f"{label} libraries: {len(rows)} ({len(rows) - len(own)} stock)")
        for r in own:
            state = "ok" if r.exists else "MISSING"
            print(f"  {r.nickname!r:40} {state:8} {r.uri}")
    return 0


_MARK = {"ok": "ok  ", "info": "info", "warn": "WARN", "fail": "FAIL"}


def _print_doctor(report, verbose: bool) -> None:
    for f in report.findings:
        if f.status == "ok" and not verbose:
            continue
        print(f"  {_MARK[f.status]}  {f.check:10} {f.title}")
        if f.detail and (verbose or f.status != "ok"):
            print(f"{'':18}{f.detail}")
        if f.fix:
            print(f"{'':18}-> {f.fix}")
    counts = ", ".join(f"{report.count(s)} {s}" for s in ("fail", "warn", "info", "ok"))
    print(f"  {counts}")
    print(f"  fingerprint {report.fingerprint}  (the same on two computers: set up alike;"
          " --fingerprint lists what it covers)")  # fmt: skip


def cmd_doctor(args: argparse.Namespace) -> int:
    """Check this computer's KiCad setup for what makes results differ between computers."""
    from . import doctor

    report = doctor.check(deep=not args.quick)
    if args.json:
        print(json.dumps(report.to_dict(), indent=1))
    elif args.fingerprint:
        print(report.fingerprint)
        for item in sorted(report.fingerprint_items):
            print(f"  {item}")
    else:
        print("KiCad setup")
        _print_doctor(report, args.verbose)
    return 1 if report.worst == "fail" else 0


def cmd_setup(args: argparse.Namespace) -> int:
    """First run: library folders, project folders and the KiCad to use, from what KiCad
    already knows or from the folders given; then the setup check."""
    from . import config, doctor, kicadenv

    cfg = config.load()
    given = bool(args.library or args.root or args.project or args.kicad)
    if args.kicad and kicadenv.install_at(Path(args.kicad)) is None:
        print(f"no kicad-cli at {args.kicad}: give KiCad's install folder (or KiCad.app)")
        return 1
    if given:
        prop = doctor.Proposal(libraries=[Path(p).resolve() for p in args.library],
                               roots=[Path(p).resolve() for p in args.root])  # fmt: skip
        missing = [p for p in [*prop.libraries, *prop.roots, *map(Path, args.project)]
                   if not p.exists()]  # fmt: skip
        if missing:
            print("not found: " + ", ".join(map(str, missing)))
            return 1
    else:
        try:
            env = kicadenv.discover()
        except RuntimeError as e:
            print(f"{e}\nInstall KiCad {kicadenv.MIN_MAJOR}+, or name it: "
                  "kcs setup --kicad <folder>")
            return 1
        prop = doctor.proposals(env, cfg)
    print(f"Settings: {cfg.path}" + ("" if cfg.path.is_file() else "  (new)"))
    if prop.empty and not args.project and not args.kicad:
        print("  nothing to add" + ("" if given else ": KiCad knows no library or project "
                                    "that is not listed already"))  # fmt: skip
    for lib in prop.libraries:
        print(f"  + library folder   {lib}")
    for root in prop.roots:
        print(f"  + project folder   {root}")
    for pro in args.project:
        print(f"  + project          {Path(pro).resolve()}")
    for folder, lib in prop.homes.items():
        print(f"  + home library     projects under {folder} -> {lib.name}")
    if args.kicad:
        print(f"  + KiCad            {Path(args.kicad).resolve()}")
    for note in prop.notes:
        print(f"  note: {note}")
    if not args.apply:
        if not prop.empty or args.project or args.kicad:
            print("Nothing written: add --apply to save it" +
                  ("" if given else " (or name folders: --library, --root)"))  # fmt: skip
    # the check looks at the settings as they would be (a dry run changes only a copy)
    if not args.apply:
        cfg = config.load_text(config.text(cfg), cfg.path)
    for pro in args.project:
        cfg.add("projects", Path(pro))
    if args.kicad:
        cfg.kicad_install = str(Path(args.kicad).resolve())
    doctor.apply_proposal(cfg, prop, save=args.apply)
    if args.apply:
        print("Saved.")
    print()
    print("KiCad setup" + ("" if args.apply else " (with the above)"))
    _print_doctor(doctor.check(cfg=cfg), verbose=False)
    print("\nNext: kcs ui (the dashboard), or kcs overview")
    return 0


def cmd_scan(args: argparse.Namespace) -> int:
    """Run all checks on one project (its kept result when nothing it depends on changed)."""
    from . import config, kicadenv, scancache

    result = scancache.scan(Path(args.project), kicadenv.discover(), args.rules, True,
                            libraries=config.load().libraries, fresh=args.fresh)  # fmt: skip
    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    print(f"{result['project']}  ({result['path']})")
    print(f"  git        [{result['git']['lamp']}] {result['git']['summary']}")
    if result["needs_upgrade"]:
        print("  needs KiCad upgrade (pre-KiCad-10 file format) - not analysed")
        return 0
    for group, counts in result["sources"].items():
        print(f"  {group:10} {_sources_line(counts)}")
    for tool in ("erc", "drc"):
        if tool in result:
            r = result[tool]
            extra = f", {r['parity_total']} schematic-parity" if tool == "drc" else ""
            text = f"{r['total']} violations{extra}" if r["ok"] else f"failed: {r['error']}"
            print(f"  {tool:10} {text}")
    updates = result.get("kicad_updates")
    if updates:
        print(f"  updates    KiCad's Update Symbols from Library / Update PCB from Schematic: "
              f"{updates['label']}")  # fmt: skip
        changes = updates["symbols"] + (updates["board"] or [])
        shown = [c for c in changes if not c.get("notes")][:15]
        for c in shown:
            which = "symbol" if c["update"] == "symbols" else "board "
            print(f"             {which} {c['ref']:10} {c['what']}")
        if len([c for c in changes if not c.get("notes")]) > len(shown):
            print("             ... and more ('kcs scan --json' lists them all)")
    print(f"  issues     {_severity_line(result['summary'])}")
    _print_issue_groups(result["issues"])
    return 0


def cmd_standards(args: argparse.Namespace) -> int:
    """The merged standard-parts list (PLAN-STANDARDS S1), and where a board's parts stand
    against it. Reads only."""
    from . import config, standards

    cfg = config.load()
    merged = standards.merge(cfg.libraries)
    if args.action == "list":
        rows = []
        for s in merged.standards:
            where = standards.symbol_file(s, cfg.libraries)
            rows.append({
                "kind": s.kind, "package": s.package, "value": s.value, "role": s.role,
                "mpn": s.mpn, "lcsc": s.lcsc, "footprint": s.footprint, "note": s.note,
                "symbol": str(where) if where else "", "source": s.source,
            })  # fmt: skip
        if args.json:
            print(json.dumps({
                "standards": rows, "retired": [r.__dict__ for r in merged.retired],
                "same": merged.same, "conflicts": merged.conflicts,
                "sources": [str(p) for p in merged.sources], "problems": merged.problems,
            }, indent=1))  # fmt: skip
            return 0
        if not merged.sources:
            print(f"no {standards.FILE} in any configured library")
            return 1
        print("from: " + ", ".join(str(p) for p in merged.sources))
        print(f"{'kind':4} {'pkg':5} {'value / role':22} {'part':26} {'LCSC Part #':10} symbol")
        for r in rows:
            sym = "in library" if r["symbol"] else "NO SYMBOL in any library"
            print(f"{r['kind']:4} {r['package']:5} {(r['value'] or r['role'])[:22]:22} "
                  f"{r['mpn'][:26]:26} {r['lcsc']:10} {sym}")  # fmt: skip
        for r in merged.retired:
            print(f"retired {r.mpn} ({r.lcsc}) {r.retired}: {r.reason or 'no reason given'}"
                  + (f" -> {r.successor}" if r.successor else ""))  # fmt: skip
        for c in merged.conflicts:
            print(f"CONFLICT  {c}")
        for p in merged.problems:
            print(f"PROBLEM   {p}")
        missing = sum(1 for r in rows if not r["symbol"])
        print(f"{len(rows)} standards, {len(merged.retired)} retired, "
              f"{len(merged.conflicts)} conflicts, {missing} without a library symbol")  # fmt: skip
        return 1 if merged.conflicts or merged.problems else 0

    if args.action in ("symbols", "mark", "redraw"):
        # S2: symbols for standards that have none; the mark on every listed symbol; a
        # standard's symbol redrawn like the part it replaced (the wires then still reach)
        from . import manifest, rohs

        if not args.project:
            print(f"usage: kcs standards {args.action} <library>")
            return 2
        root = Path(args.project).resolve()
        m = manifest.read(root)
        symdir = root / (m.symbol_target if m and m.symbol_target else "")
        if not symdir.is_dir() or symdir == root:
            found = sorted(root.glob("*.kicad_symdir"))
            if not found:
                print(f"{root.name}: no .kicad_symdir folder to put symbols in")
                return 2
            symdir = found[0]
        if args.action == "symbols":
            def lookup(code: str) -> tuple[str, str]:
                info = rohs.lookup(code) if code else None
                return (info.manufacturer, "") if info else ("", "")

            plan = standards.plan_symbols(merged, root, symdir, lookup if not args.offline
                                          else None)  # fmt: skip
            return _library_fix(args, root, plan, "standard symbols", "symbol")
        if args.action == "redraw":
            plan = standards.plan_redraw(merged, root, symdir)
            if plan.empty:
                print("every standard's symbol is drawn like the part it replaced (or has no "
                      "'previous' to compare with)")  # fmt: skip
                return 0
            return _library_fix(args, root, plan, "standard symbols redrawn", "symbol")
        plan = standards.plan_mark(sorted(symdir.glob("*.kicad_sym")), merged)
        return _library_fix(args, root, plan, "standard marks", "symbol")

    if args.action == "fix":
        # S4: the standard parts put in, proved on a copy, written with --apply
        from . import fixes, kicadenv, project, proof

        if not args.project:
            print("usage: kcs standards fix <project> [--apply] [--no-rules]")
            return 2
        pro = project.read_project(Path(args.project)).pro
        if standards.exemption(pro.parent):
            print(f"{pro.stem}: exempt from the standard-parts checks "
                  f"({standards.exemption(pro.parent)}); nothing to do")  # fmt: skip
            return 0
        env = kicadenv.discover()
        plan = fixes.plan_project(pro, env, ["F-STD"])
        for a in plan.actions + plan.skipped:
            print(f"  {a.target}: {a.description}")
        if plan.empty:
            print("every part is standard, special, or no standard exists for it: nothing to do")
            return 0
        found = proof.prove(pro, env, plan, fabrication_must_not_change=not args.outputs_may_change,
                            rules=not args.no_rules)  # fmt: skip
        for line in found.lines:
            print(f"  {line}")
        for problem in found.problems:
            print(f"  STANDS IN THE WAY: {problem}")
        if found.problems:
            print("(a value the board shows differently from the schematic changes the "
                  "position file: Update PCB from Schematic first, or --outputs-may-change)")
            return 2
        if not args.apply:
            print(f"{len(plan.edits)} file(s) would change. Nothing written: add --apply")
            return 0
        try:
            written = fixes.apply(plan, False, f"{plan.project}: standard parts")
        except fixes.GateError as e:
            print("not written: " + "; ".join(e.problems))
            return 1
        print(f"{len(written)} file(s) written (undo copy kept)")
        return 0

    if args.action == "special":
        # a part that is deliberately not the standard: say why, on the instance
        from . import fixes, project

        if not args.project or len(args.rest) < 2:
            print('usage: kcs standards special <project> <refs> "<reason>" [--apply]')
            return 2
        pro = project.read_project(Path(args.project)).pro
        refs = [r.strip() for r in args.rest[0].split(",") if r.strip()]
        plan = standards.plan_special(pro, refs, " ".join(args.rest[1:]))
        for a in plan.actions + plan.skipped:
            print(f"  {a.target}: {a.description}")
        if plan.empty:
            return 1
        if not args.apply:
            print(f"{len(plan.edits)} file(s) would change. Nothing written: add --apply")
            return 0
        try:
            written = fixes.apply(plan, False, f"{plan.project}: special parts")
        except fixes.GateError as e:
            print("not written: " + "; ".join(e.problems))
            return 1
        print(f"{len(written)} file(s) written (undo copy kept)")
        return 0

    if args.action == "candidates":
        # S6: what should be standardised, from every known board
        from . import components, kicadenv

        env = kicadenv.discover()
        paths = [Path(x) for x in [args.project, *args.rest] if x] or config.discover_projects(cfg)
        boards = {}
        for path in paths:
            if standards.exemption(path if path.is_dir() else path.parent):
                continue
            try:
                boards[path.stem if path.suffix else path.name] = [
                    c.to_dict() for c in components.components(path, env)
                ]
            except Exception as e:  # noqa: BLE001 - one unreadable board must not stop the rest
                print(f"  (skipped {path.name}: {type(e).__name__}: {e})")
        found = standards.candidates(boards, merged)
        if args.json:
            print(json.dumps([c.to_dict() for c in found], indent=1))
            return 0
        if not found:
            print("nothing to propose: every value used on several boards has a standard")
            return 0
        for c in found:
            print(f"{c.label:22s} {len(c.boards)} boards {c.pieces:3d} pieces - "
                  f"{standards.CANDIDATE_WORDS[c.why]}"
                  + (f" ({c.standard})" if c.standard else ""))  # fmt: skip
            for part in c.parts[:4]:
                nb = len(part["boards"])
                print(f"    {part['mpn'] or '?':26s} {part['lcsc']:10s} {nb} boards "
                      f"{part['pieces']:3d} pieces  [{', '.join(part['boards'])}]")  # fmt: skip
        print(f"{len(found)} candidate(s) across {len(boards)} boards")
        return 0

    if args.action == "exempt":
        # a board that is not part of the standardisation: Robot-main, made in volume
        from . import fixes, project

        if not args.project:
            print('usage: kcs standards exempt <project> ["<reason>"] [--lift] [--apply]')
            return 2
        pro = project.read_project(Path(args.project)).pro
        plan = standards.plan_exemption(pro.parent, not args.lift, " ".join(args.rest))
        for a in plan.actions:
            print(f"  {a.target}: {a.description}")
        if plan.empty:
            print("already so")
            return 0
        if not args.apply:
            print("Nothing written: add --apply")
            return 0
        try:
            written = fixes.apply(plan, False, f"{plan.project}: standards exemption",
                                  undo_is_enough=True)  # fmt: skip
        except fixes.GateError as e:
            print("not written: " + "; ".join(e.problems))
            return 1
        print(f"{len(written)} file(s) written (undo copy kept)")
        return 0

    if args.action == "feeders":
        # S5: the pick-and-place feeder slots a run of these boards needs together
        from . import components, kicadenv

        paths = [Path(x) for x in [args.project, *args.rest] if x]
        if not paths:
            print("usage: kcs standards feeders <project> [<project> ...]")
            return 2
        env = kicadenv.discover()
        blocks = []
        for path in paths:
            records = [c.to_dict() for c in components.components(path, env)]
            _, block = standards.issues_for(records, merged)
            blocks.append((path.name if path.is_dir() else path.stem, block))
            states = ", ".join(f"{n} {s}" for s, n in sorted(block["states"].items()))
            print(f"{blocks[-1][0]:28s} {block['feeders']:3d} feeders  ({states})")
        if len(blocks) > 1:
            together = standards.feeders_together(blocks)
            print(f"{'together':28s} {together['feeders']:3d} feeders  "
                  f"({together['shared']} shared by all)")  # fmt: skip
            for name, only in together["only"].items():
                print(f"  {name} alone adds {len(only)}: {', '.join(only[:12])}"
                      + (" ..." if len(only) > 12 else ""))  # fmt: skip
        if args.json:
            print(json.dumps({"boards": dict(blocks), "together": standards.feeders_together(blocks)
                              if len(blocks) > 1 else None}, indent=1))  # fmt: skip
        return 0

    # check <project>: every placed part's state against the list
    from collections import Counter

    from . import components, kicadenv

    if not args.project:
        print("usage: kcs standards check <project>")
        return 2
    env = kicadenv.discover()
    root = Path(args.project)
    why = standards.exemption(root if root.is_dir() else root.parent)
    if why:
        print(f"{root.name}: exempt from the standard-parts checks - {why}")
    records = components.components(root, env)
    verdicts = []
    for c in records:
        if c.fields.get("in_bom") == "False" or c.fields.get("dnp") == "True":
            continue
        fp = c.footprint.link.lib_id if c.footprint else c.fields.get("footprint_field", "")
        v = standards.judge(merged, c.ref, c.value, c.fields.get("mpn", ""),
                            c.fields.get("lcsc", ""), fp, c.fields.get("special", ""))  # fmt: skip
        verdicts.append((c, fp, v))
    if args.json:
        print(json.dumps([{
            "ref": c.ref, "value": c.value, "mpn": c.fields.get("mpn", ""),
            "lcsc": c.fields.get("lcsc", ""), "footprint": fp, "state": v.state,
            "standard": v.standard.mpn if v.standard else "", "message": v.message,
            "footprint_differs": v.footprint_differs, "spelling_differs": v.spelling_differs,
        } for c, fp, v in verdicts], indent=1))  # fmt: skip
        return 0
    counts = Counter(v.state for _, _, v in verdicts)
    order = {standards.NON_STANDARD: 0, standards.RETIRED: 1, standards.SPECIAL: 2,
             standards.STANDARD: 3, standards.OTHER: 4}  # fmt: skip
    for c, fp, v in sorted(verdicts, key=lambda t: (order[t[2].state], t[0].ref)):
        if v.state == standards.OTHER and not args.all:
            continue
        extra = ""
        if v.state == standards.STANDARD:
            notes = []
            if v.footprint_differs:
                notes.append(f"on {fp}, standard footprint is {v.standard.footprint}")
            if v.spelling_differs:
                notes.append(f"spelt {c.value!r}, the list says {v.standard.value!r}")
            extra = "; ".join(notes)
        else:
            extra = v.message
        print(f"{c.ref:7} {c.value[:14]:14} {c.fields.get('mpn', '')[:24]:24} "
              f"{v.state:13} {extra}")  # fmt: skip
    parts = sum(counts.values())
    numbers = {(c.fields.get("lcsc") or c.fields.get("mpn") or c.ref) for c, _, _ in verdicts}
    print(f"\n{parts} parts, {len(numbers)} distinct part numbers (feeders): "
          + ", ".join(f"{counts[s]} {s}" for s in order if counts[s]))  # fmt: skip
    return 0


def cmd_lib(args: argparse.Namespace) -> int:
    """Scan one library folder."""
    from .scan import scan_library_path

    result = scan_library_path(Path(args.library))
    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    _print_library(result, detail=True)
    return 0


def _print_library(result: dict, detail: bool) -> None:
    print(f"{result['library']}  ({result['path']})")
    if not result["present"]:
        print("  MISSING OR EMPTY")
        return
    c, comp = result["counts"], result["completeness"]
    print(f"  git        [{result['git']['lamp']}] {result['git']['summary']}")
    print(
        f"  contents   {c['symbols']} symbols in {c['symbol_libs']} libs, {c['footprints']} "
        f"footprints in {c['footprint_libs']} libs, {c['model_files']} loose 3D files, "
        f"{c['legacy_files']} legacy files; {c['registered']}/{c['sub_libraries']} registered"
    )

    def pct(part: int, whole: int, value: int | None) -> str:
        return "n/a" if value is None else f"{value}% ({part}/{whole})"

    print(
        "  complete   symbols with footprint "
        + pct(comp["symbols_with_footprint"], comp["symbols_total"], comp["symbols_pct"])
        + ", footprints with 3D model "
        + pct(comp["footprints_with_model"], comp["footprints_total"], comp["footprints_pct"])
    )
    print(f"  issues     {_severity_line(result['summary'])}")
    if detail:
        for sub in result["sub_libraries"]:
            nick = ", ".join(sub["nicknames"]) or "NOT REGISTERED"
            print(f"    {sub['kind']:10} {sub['name']:46} {sub['items']:4}  [{nick}]")
        _print_issue_groups(result["issues"])


def cmd_overview(args: argparse.Namespace) -> int:
    """The dashboard in text form: every configured library and project."""
    from . import config, report
    from .scan import overview

    cfg = config.load()
    if not cfg.libraries and not cfg.roots and not cfg.projects:
        print(f"nothing configured yet ({cfg.path}).")
        print("add things with:  kcs config add-library <folder>   kcs config add-root <folder>")
        return 1
    data = overview(
        cfg.libraries, config.discover_projects(cfg), rules=args.rules, detail=args.json
    )
    if args.md:
        Path(args.md).write_text(report.markdown(data), encoding="utf-8")
        print(f"wrote {args.md}")
    if args.json:
        print(json.dumps(data, indent=2))
        return 0
    print(f"KiCad {data['kicad']['version']}\n\nLIBRARIES")
    for lib in data["libraries"]:
        _print_library(lib, detail=False)
    if data["cross_library_issues"]:
        print("across libraries")
        _print_issue_groups(data["cross_library_issues"])
    print("\nPROJECTS")
    for p in data["projects"]:
        if "error" in p:
            print(f"{p['project']:34} ERROR {p['error']}")
            continue
        head = f"{p['project']:34} [{p['git']['lamp']:5}]"
        if p["needs_upgrade"]:
            print(f"{head} needs KiCad upgrade")
            continue
        s = p["sources"]
        rules = ""
        if "erc" in p and "drc" in p:
            rules = (
                f"  ERC {p['erc']['total']} DRC {p['drc']['total']}(+{p['drc']['parity_total']})"
            )
        print(f"{head} {p['part_count']:3} parts  {_severity_line(p['summary'])}{rules}")
        print(f"{'':34}   symbols: {_sources_line(s.get('symbols', {}))}")
        print(f"{'':34}   footprints: {_sources_line(s.get('footprints', {}))}")
        print(f"{'':34}   3D models: {_sources_line(s.get('models', {}))}")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    """Show or edit the machine-local configuration."""
    from . import config

    cfg = config.load()
    kinds = {"add-library": "libraries", "add-root": "roots", "add-project": "projects",
             "hide": "hidden"}  # fmt: skip
    if args.action == "show":
        print(cfg.path, "" if cfg.path.is_file() else "(not created yet)")
        for kind in ("libraries", "roots", "projects", "hidden"):
            print(f"{kind}:")
            for p in getattr(cfg, kind):
                print(f"  {p}{'' if p.exists() else '   (missing)'}")
        print("home libraries:")
        for folder, library in cfg.homes.items():
            print(f"  projects under {folder}  ->  {library}")
        found = config.discover_projects(cfg)
        print(f"projects discovered: {len(found)}")
        return 0
    target = Path(args.path)
    if not target.exists():
        print(f"not found: {target}")
        return 1
    if args.action == "set-home":
        if not args.library or not Path(args.library).is_dir():
            print("usage: kcs config set-home <projects folder> <library folder>")
            return 1
        cfg.homes[target.resolve()] = Path(args.library).resolve()
        config.save(cfg)
        print(f"home library for projects under {target.resolve()}: {Path(args.library).resolve()}")
        return 0
    changed = cfg.add(kinds[args.action], target)
    if changed:
        config.save(cfg)
    print(("added" if changed else "already present") + f": {target.resolve()}  ->  {cfg.path}")
    return 0


def cmd_fix(args: argparse.Namespace) -> int:
    """Plan fixes for a project; show them; apply only with --apply."""
    from . import cascade, fixes, kicadenv
    from .scan import scan_project

    env = kicadenv.discover()
    chosen = [f.strip().upper() for f in args.only.split(",")] if args.only else None
    unknown = [f for f in chosen or [] if f not in fixes.ALL_FIXERS]
    if unknown:
        print(
            f"unknown fixer(s): {', '.join(unknown)}; available: {', '.join(fixes.ALL_FIXERS)}"
        )
        return 1
    project = Path(args.project)
    before = scan_project(project, env, detail=False)
    allowed = frozenset(t.strip() for t in (args.allow_drc or "").split(",") if t.strip())
    from . import state
    from .project import read_project

    read = read_project(project)
    pro, stamp = read.pro, read.board.layout_stamp if read.board else ""
    remembered = None if (args.retry_swaps or allowed) else state.refused_swaps(pro, stamp)
    # a person's choice (the Decisions tab's 'take the library's copy'): these footprints get
    # a fresh copy from their own library even where it differs in more than rounding
    targets = None
    if args.library_copy:
        wanted = {r.strip() for r in args.library_copy.split(",") if r.strip()}
        on_board = {fp.ref: fp.fpid for fp in read.board.footprints} if read.board else {}
        missing = sorted(wanted - set(on_board))
        if missing:
            print(f"not on the board: {', '.join(missing)}")
            return 1
        targets = {ref: on_board[ref] for ref in wanted}
        chosen = ["F-SWAP"]
    patterns = (getattr(args, "swap_refs", None) or "").split(",")
    swap_refs = [r.strip() for r in patterns if r.strip()] or None
    plan = cascade.plan(
        project, env, chosen, allow_drc=allowed, remembered_refusals=remembered,
        swap_targets=targets, swap_refs=swap_refs,
    )  # fmt: skip
    state.remember_refused_swaps(pro, plan.new_refusals, stamp, plan.fitted)
    print(f"{plan.project}: {len(plan.actions)} changes in {len(plan.edits)} file(s)")
    for fixer, n in plan.counts().items():
        print(f"  {fixer:14} x{n:<3} {fixes.DESCRIPTIONS[fixer]}")
    if args.verbose:
        for a in plan.actions:
            print(f"    {a.fixer:14} {a.target:12} {a.description}")
    for a in plan.skipped:
        print(f"  CANNOT BE MADE YET  {fixes.not_done_line(a)}")
    tried = cascade.tried_line(plan)
    if tried:
        print(f"  {tried}")
    follow, left = cascade.lines(plan)
    for line in follow:
        print(f"  FOLLOW-UP  {line}")
    for line in left:
        print(f"  WOULD STILL BRING  {line}")
    if plan.drc_new:
        print("  WARNING: KiCad's DRC would report MORE of these after the footprint swaps:")
        for kind, (was, now) in plan.drc_new.items():
            print(f"    {kind}: {was} -> {now}")
        print("  (use --only to leave F-SWAP out, or review these in KiCad after applying)")
    elif plan.drc_new == {}:
        print("  KiCad DRC checked on a copy: the swaps introduce no new violations.")
    for line in fixes.courtyard_note(plan):
        print(f"  {line}")
    if args.diff:
        print(plan.diff())
    if plan.empty:
        print("nothing to fix.")
        return 0
    problems = fixes.gate_problems(list(plan.edits), args.force)
    if not args.apply:
        state = "open" if not problems else "CLOSED: " + "; ".join(problems)
        print(f"\ndry run - nothing written. Safety gate: {state}")
        print("re-run with --apply to write the changes (review with --diff first).")
        return 0
    try:
        written = fixes.apply(plan, args.force)
    except fixes.GateError as e:
        print("\nNOT APPLIED:")
        for problem in e.problems:
            print(f"  - {problem}")
        return 2
    result = fixes.verify(before, scan_project(project, env, detail=False), plan)
    print(f"\napplied to: {', '.join(p.name for p in written)}")
    for check, n in result["cleared"].items():
        print(f"  {check:10} {n['before']:3} -> {n['after']}")
    worse, learned = fixes.verify_lines(result)
    for line in worse:
        print(f"  MORE THAN BEFORE - {line}")
    for line in learned:
        print(f"  FOUND OUT - {line}")
    print(
        "verified ok."
        if result["ok"]
        else "NOT AS HOPED - review, or take it back: kcs undo --last"
    )
    print(
        "next, in KiCad: run 'Update PCB from Schematic' once. That adopts KiCad's net names and "
        "copies symbol fields to the footprints, which clears the remaining schematic-parity "
        "notes in DRC (net_conflict, footprint_symbol_field_mismatch)."
    )
    print("review with `git diff`, undo with `git restore <files>`, keep with `git commit`.")
    return 0 if result["ok"] else 3


def cmd_model(args: argparse.Namespace) -> int:
    """Put a STEP file into a library footprint: look, draw the candidates, plan, apply."""
    from . import fixes, gitops, kicadenv
    from .parts import addmodel

    library, step = Path(args.library), Path(args.step)
    matches = [f for f in library.rglob(f"{args.footprint}.kicad_mod") if ".git" not in f.parts]
    if len(matches) != 1 or not step.is_file():
        print(f"need exactly one footprint '{args.footprint}' under {library} (found "
              f"{len(matches)}) and an existing STEP file")  # fmt: skip
        return 1
    found = addmodel.look(matches[0], step)
    for check in found.record.checks:
        print(f"  {check}")
    if found.record.blocked:
        print("\nnot possible - see the failed check(s) above.")
        return 2
    print(f"\nfootprint body from {found.body.basis}; pad 1 is at the {found.pad_one} of the "
          "pictures" if found.pad_one else "")  # fmt: skip
    for number, p in enumerate(found.placements, start=1):
        print(f"  {number}. {p.label:32} match {p.fit:.2f}  score {p.score:.2f}  "
              f"offset {p.offset}  rotation {p.rotate}")  # fmt: skip
    if args.pictures:
        pics, problems = addmodel.pictures(kicadenv.discover(), found, Path(args.pictures))
        print(
            f"\n{len(pics)} picture(s) in {args.pictures}" + "".join(f"\n  ! {p}" for p in problems)
        )
    if not args.pick:
        print("\nlook at the pictures (--pictures DIR), then choose one with --pick N.")
        return 0
    if not 1 <= args.pick <= len(found.placements):
        print(f"--pick must be 1..{len(found.placements)}")
        return 1
    plan = addmodel.plan(found, args.pick, library)
    for a in plan.actions:
        print(f"  {a.target:36} {a.description}")
    problems = fixes.gate_problems(list(plan.edits), force=False)
    branch = gitops.shared_default_branch(library)
    if branch and not args.on_default_branch:
        problems.append(f"the library is shared and on its default branch '{branch}': make a "
                        "branch first, or pass --on-default-branch")  # fmt: skip
    if not args.apply:
        print("\ndry run - nothing written.  safety gate: "
              + ("open" if not problems else "CLOSED: " + "; ".join(problems)))  # fmt: skip
        return 0
    if problems:
        print("\nNOT APPLIED - nothing was written:" + "".join(f"\n  - {p}" for p in problems))
        return 2
    written = fixes.apply(plan)
    print(f"\nwritten: {len(written)} file(s). Review with git diff; boards that use the "
          "footprint will report that the library's copy has changed.")  # fmt: skip
    return 0


def cmd_undo(args: argparse.Namespace) -> int:
    """Show what KiCadSanity has written lately; with --last, take the newest change back."""
    from . import undo

    changes = undo.history()
    if not changes:
        print("nothing to undo.")
        return 0
    if not args.last:
        for n, change in enumerate(changes, start=1):
            print(f"  {n:2}. {change.when}  {change.label}  ({len(change.files)} file(s))")
        print("\ntake the newest one back with:  kcs undo --last")
        return 0
    change, problems = undo.undo_last()
    if problems:
        print("NOT UNDONE:" + "".join(f"\n  - {p}" for p in problems))
        return 2
    print(f"undone: {change.label}")
    return 0


def cmd_settings(args: argparse.Namespace) -> int:
    """kcs settings export|import: KiCadSanity's settings to another computer."""
    from . import transfer

    bundle = Path(args.bundle)
    if args.action == "export":
        result = transfer.export(bundle, args.with_records)
        print(f"wrote {result.file} ({result.members} file(s))")
        print(f"  common folder of every path: {result.base or '(none - paths are not moved)'}")
        for note in result.notes:
            print(f"  note: {note}")
        print("on the other computer: clone the repositories, then")
        print(f'  kcs settings import "{result.file.name}" --to <the folder that replaces '
              f"{result.base or 'it'}> --kicad")
        return 0
    if not bundle.is_file():
        print(f"no such bundle: {bundle}")
        return 2
    plan = transfer.plan_import(bundle, args.to, args.kicad)
    print(f"paths: {plan.old_base or '(none)'} -> {plan.new_base or '(unchanged)'}")
    for line in plan.changes or ["nothing to change"]:
        print(f"  {line}")
    if plan.skipped_copies:
        print(f"  ({plan.skipped_copies} recorded file(s) already here, kept)")
    for note in plan.notes:
        print(f"  note: {note}")
    if plan.missing:
        print("  not on this computer yet (clone or copy them before scanning):")
        for path in plan.missing:
            print(f"    {path}")
    if not args.apply:
        print("dry run - nothing written. Re-run with --apply.")
        return 0
    try:
        backup = transfer.apply_import(plan)
    except RuntimeError as e:
        print(f"NOT DONE: {e}")
        return 2
    print(f"done. The files it replaced are in {backup}" if backup.exists() else "done.")
    print("restart 'kcs ui' to see the settings.")
    return 0


def cmd_libop(args: argparse.Namespace) -> int:
    """merge <keep> <other>... | rename <entity> <new name> | move <entity> <destination>.
    Entities are 'symbol Nick:Name' / 'footprint Nick:Name' (a registered nickname), or a
    file path plus name for an unregistered one ('symbol <file.kicad_sym>:Name')."""
    from . import catalogue, config, fixes, kicadenv, libops

    cfg = config.load()
    env = kicadenv.discover()
    cat = catalogue.build(env, cfg.libraries, config.discover_projects(cfg))

    def entity(spec: str):
        kind, _, ident = spec.partition(" ")
        nick, _, name = ident.rpartition(":")
        for e in cat.entities:
            if e.kind == kind and e.name == name and (nick in e.nicknames or e.file == nick
                                                       or Path(e.file).name == nick):  # fmt: skip
                return e
        raise SystemExit(f"not in the catalogue: {spec}")

    if args.op == "merge":
        keep, *others = (entity(s) for s in args.what)
        plan = libops.plan_merge(cat, env, keep, list(others), remove=not args.keep_others)
    elif args.op == "rename":
        plan = libops.plan_rename(cat, env, entity(args.what[0]), args.what[1])
    elif args.op == "relink":
        only = Path(args.project).resolve() if args.project else None
        if only is not None and only.is_dir():
            only = next(only.glob("*.kicad_pro"), only)
        plan = libops.plan_relink(cat, env, args.what[0], args.what[1], args.what[2], only)
    else:
        plan = libops.plan_move(cat, env, entity(args.what[0]), Path(args.what[1]).resolve())
    for a in plan.actions:
        print(f"  {a.target:30} {a.description}")
    for s in plan.skipped:
        print(f"  NOTE {s.target}: {s.description}")
    if plan.empty:
        print("nothing to do.")
        return 0
    if not args.apply:
        print(f"\n{len(plan.edits)} file(s) would change, {len(plan.deletes)} removed. Nothing "
              "written: add --apply")  # fmt: skip
        return 0
    try:
        written = fixes.apply(plan, label=f"library {args.op}: {args.what[0]}")
    except fixes.GateError as e:
        print("NOT WRITTEN:" + "".join(f"\n  - {p}" for p in e.problems))
        return 2
    print(f"\n{len(written)} file(s) written. 'kcs undo --last' takes it back.")
    return 0


def cmd_table(args: argparse.Namespace) -> int:
    """Mend an entry in KiCad's global library list: remove it, or point it elsewhere."""
    from . import catalogue, config, kicadenv, libops, register

    cfg = config.load()
    env = kicadenv.discover()
    cat = catalogue.build(env, cfg.libraries, config.discover_projects(cfg))
    plan = libops.plan_table(cat, env, args.kind, args.nickname, args.action, args.to or "")
    for n in plan.notes:
        print(f"  {n}")
    for p in plan.problems:
        print(f"  PROBLEM {p}")
    if not plan.ok:
        return 2
    running = register.kicad_running()
    if running:
        print(f"  KiCad is running ({', '.join(running)}): close it first")
        return 2
    if not args.yes:
        print("\nThis edits KiCad's own configuration. Nothing written: add --yes")
        return 0
    libops.apply_table(plan)
    print("done (a backup is beside the table file).")
    return 0


def cmd_override(args: argparse.Namespace) -> int:
    """add <project> symbol|footprint Nick:Name [--why] | drop <project> Local:Name |
    fold <project> Local:Name - a project's own version of a base-library part."""
    from . import fixes, kicadenv, overrides

    env = kicadenv.discover()
    pro = Path(args.project).resolve()
    if pro.is_dir():
        pro = next(pro.glob("*.kicad_pro"))
    if args.action == "add":
        plan = overrides.plan_override(env, pro, args.kind, args.lib_id, args.why or "")
    elif args.action == "drop":
        plan = overrides.plan_drop(env, pro, args.lib_id)
    else:
        plan = overrides.plan_fold_back(env, pro, args.lib_id)
    for a in plan.actions:
        print(f"  {a.target:30} {a.description}")
    for s in plan.skipped:
        print(f"  NOTE {s.target}: {s.description}")
    if plan.empty:
        print("nothing to do.")
        return 0
    if not args.apply:
        print(f"\n{len(plan.edits)} file(s) would change. Nothing written: add --apply")
        return 0
    try:
        written = fixes.apply(plan, label=f"override {args.action}: {args.lib_id}")
    except fixes.GateError as e:
        print("NOT WRITTEN:" + "".join(f"\n  - {p}" for p in e.problems))
        return 2
    print(f"\n{len(written)} file(s) written. 'kcs undo --last' takes it back.")
    return 0


def cmd_manifest(args: argparse.Namespace) -> int:
    """Show a library's manifest; with --propose print a draft from what is found; with
    --write write that draft (an undo copy is kept)."""
    from . import catalogue, config, fixes, kicadenv, manifest

    root = Path(args.library).resolve()
    if not (args.propose or args.write):
        m = manifest.read(root)
        print(
            (root / manifest.FILE).read_text(encoding="utf-8")
            if m
            else f"no {manifest.FILE} in {root.name}"
        )
        return 0
    cfg = config.load()
    cat = catalogue.build(kicadenv.discover(), list(dict.fromkeys(cfg.libraries + [root])),
                          config.discover_projects(cfg))  # fmt: skip
    from . import catchecks

    stock = catalogue.stock_footprints(kicadenv.discover())
    copies = {i.target for i in catchecks.stock_copy_issues(cat, root, stock)}
    draft = manifest.text(manifest.propose(root, cat, copies))
    print(draft)
    if args.write:
        path = root / manifest.FILE
        before = path.read_text(encoding="utf-8") if path.is_file() else ""
        fixes.apply(fixes.FixPlan(project=root.name, edits={path: (before, draft)}),
                    label=f"manifest for {root.name}")  # fmt: skip
        print(f"written: {path}")
    return 0


def cmd_restructure(args: argparse.Namespace) -> int:
    """The guided restructure, step by step: what each step still has to do, and the
    command that makes the next one. Writes nothing itself."""
    from . import catalogue, catchecks, config, kicadenv, manifest, restructure
    from .scan import scan_library_path

    root = Path(args.library).resolve()
    env = kicadenv.discover()
    lib = scan_library_path(root, env)
    m = manifest.read(root)
    if m is not None:  # the 'belongs in' findings need the catalogue (who uses what)
        cfg = config.load()
        cat = catalogue.build(
            env, list(dict.fromkeys(cfg.libraries + [root])), config.discover_projects(cfg)
        )  # noqa: E501
        lib["issues"] += [i.to_dict() for i in catchecks.manifest_issues(cat, env, root, m)]
    steps = restructure.steps_for(lib)
    print(f"{root.name}: {lib['structure']['verdict']}")
    for s in steps:
        mark = "done" if s.done else f"{len(s.items)} to do"
        print(f"  [{mark:8}] {s.title}")
        for i in s.items[:6]:
            print(f"             {i['target']}: {i['message'][:100]}")
        if len(s.items) > 6:
            print(f"             ... and {len(s.items) - 6} more")
        if s.note:
            print(f"             note: {s.note}")
    nxt = restructure.next_step(steps)
    if nxt is None:
        print("\nevery step is done; what is left is yours to decide (see above).")
        return 0
    how = {
        "manifest": f'kcs manifest "{root}" --propose   (then edit and --write)',
        "split": f'kcs split "{root}" <file>  --apply --yes',
        "consolidate": f'kcs consolidate "{root}" <sub-library> --apply',
        "link": f'kcs link-models "{root}" --apply',
        "legacy": f'kcs legacy "{root}" --apply',
        "register": f'kcs register "{root}" --yes',
    }[nxt.key]
    print(f"\nnext: {nxt.title}\n  {how}\n(or: the library's page on the dashboard, 'Restructure')")
    return 0


def cmd_legacy(args: argparse.Namespace) -> int:
    """Fold legacy .lib files' symbols into the manifest's symbol target, then remove them."""
    from . import catalogue, config, fixes, kicadenv, libops, manifest, settle

    root = Path(args.library).resolve()
    m = manifest.read(root)
    if m is None or not m.symbol_target.endswith(".kicad_symdir"):
        print("the manifest must name a .kicad_symdir symbol target first (kcs manifest)")
        return 1
    cfg = config.load()
    env = kicadenv.discover()
    cat = catalogue.build(
        env, list(dict.fromkeys(cfg.libraries + [root])), config.discover_projects(cfg)
    )  # noqa: E501
    plan = libops.plan_legacy(cat, env, root, root / m.symbol_target,
                              settle.parse_choices(args.choose))  # fmt: skip
    for a in plan.actions:
        print(f"  {a.target:30} {a.description}")
    for s in plan.skipped:
        print(f"  NOTE {s.target}: {s.description}")
    if plan.conflicts:
        print("\nsame name, different copy:", *settle.report(plan.conflicts), sep="\n")
    if plan.empty:
        print("nothing to do.")
        return 0
    if not args.apply:
        print(
            f"\n{len(plan.edits)} file(s) would be written, {len(plan.deletes)} removed. Nothing written: add --apply"  # noqa: E501
        )  # noqa: E501
        return 0
    try:
        written = fixes.apply(plan, label=f"legacy files of {root.name}")
    except fixes.GateError as e:
        print("NOT WRITTEN:" + "".join(f"\n  - {p}" for p in e.problems))
        return 2
    print(f"\n{len(written)} file(s) written. 'kcs undo --last' takes it back.")
    return 0


def cmd_register(args: argparse.Namespace) -> int:
    """Register every unregistered sub-library of a library in KiCad, under its folder name."""
    from . import kicadenv, libops, register
    from .scan import scan_library_path

    root = Path(args.library).resolve()
    env = kicadenv.discover()
    plan = libops.plan_register(env, root, scan_library_path(root, env, detail=False))
    for file_name, nick, uri in plan.rows:
        print(f"  {file_name}: '{nick}' -> {uri}")
    for p in plan.problems:
        print(f"  PROBLEM {p}")
    if plan.variable_is_new and plan.rows:
        print(f"  kicad_common.json: {plan.variable} = {root}")
    if not plan.rows:
        print("nothing to register.")
        return 0
    if plan.problems:
        return 2
    if not args.yes:
        print(
            "\nThis edits KiCad's own configuration. Nothing written: add --yes (with KiCad closed)"
        )
        return 0
    try:
        register.apply_registration(plan)
    except RuntimeError as e:
        print(f"NOT WRITTEN: {e}")
        return 2
    print("registered (backups are beside the table files).")
    return 0


def cmd_split(args: argparse.Namespace) -> int:
    """A one-file symbol library -> <Nick>.kicad_symdir, one symbol per file (KiCad's own
    converter, every symbol checked unchanged); KiCad's entry repointed with --yes."""
    from . import catalogue, config, fixes, kicadenv, libops, register

    root = Path(args.library).resolve()
    source = (root / args.source).resolve()
    cfg = config.load()
    env = kicadenv.discover()
    cat = catalogue.build(
        env, list(dict.fromkeys(cfg.libraries + [root])), config.discover_projects(cfg)
    )  # noqa: E501
    plan, table = libops.plan_split(cat, env, source, root)
    for a in plan.actions:
        print(f"  {a.target:30} {a.description}")
    for s in plan.skipped:
        print(f"  NOTE {s.target}: {s.description}")
    if plan.empty:
        print("nothing to do.")
        return 0
    if not args.apply:
        print(f"\n{len(plan.edits)} file(s) would be written, {len(plan.deletes)} removed"
              + ("; KiCad's entry repointed" if table else "") + ". Nothing written: add --apply"
              + (" --yes" if table else ""))  # fmt: skip
        return 0
    if table and not args.yes:
        print("KiCad's library entry must follow the files: add --yes (and close KiCad)")
        return 2
    if table and register.kicad_running():
        print("KiCad is running: close it first (it rewrites its library list when it exits)")
        return 2
    try:
        written = fixes.apply(plan, label=f"split {source.name}")
    except fixes.GateError as e:
        print("NOT WRITTEN:" + "".join(f"\n  - {p}" for p in e.problems))
        return 2
    print(f"\n{len(written)} file(s) written. 'kcs undo --last' takes the files back.")
    if table:
        libops.apply_table(table)
        print("KiCad's entry repointed (a backup is beside the table file).")
    return 0


def cmd_consolidate(args: argparse.Namespace) -> int:
    """Move a whole sub-library into its manifest target (or a given destination)."""
    from . import catalogue, config, fixes, kicadenv, libops, manifest, settle

    root = Path(args.library).resolve()
    cfg = config.load()
    env = kicadenv.discover()
    cat = catalogue.build(
        env, list(dict.fromkeys(cfg.libraries + [root])), config.discover_projects(cfg)
    )
    entities = [
        e for e in cat.entities if e.root == str(root) and e.sub_library == args.sub_library
    ]
    if not entities:
        print(f"nothing called {args.sub_library} in {root.name}")
        return 1
    m = manifest.read(root)
    home = args.to or (m.home_of(args.sub_library, entities[0].kind) if m else "")
    if home in ("", manifest.KEEP, manifest.LATER):
        print(f"the manifest says '{home or 'no policy'}' for {args.sub_library}: give --to")
        return 1
    dest = Path(home) if Path(home).is_absolute() else root / home
    plan = libops.plan_consolidate(cat, env, entities, dest, settle.parse_choices(args.choose))
    for a in plan.actions:
        print(f"  {a.target:30} {a.description}")
    for s in plan.skipped:
        print(f"  NOTE {s.target}: {s.description}")
    if plan.conflicts:
        print("\nsame name, different copy:", *settle.report(plan.conflicts), sep="\n")
    if plan.empty:
        print("nothing to do.")
        return 0
    if not args.apply:
        print(
            f"\n{len(plan.edits)} file(s) would change, {len(plan.deletes)} removed. Nothing written: add --apply"  # noqa: E501
        )
        return 0
    try:
        written = fixes.apply(plan, label=f"consolidate {args.sub_library}")
    except fixes.GateError as e:
        print("NOT WRITTEN:" + "".join(f"\n  - {p}" for p in e.problems))
        return 2
    print(f"\n{len(written)} file(s) written. 'kcs undo --last' takes it back.")
    return 0


def cmd_usage(args: argparse.Namespace) -> int:
    """Which of a library's symbols, footprints and 3D models the known boards use, and which
    none of them does. Reporting only."""
    from . import catalogue, config, kicadenv

    cfg = config.load()
    env = kicadenv.discover()
    root = Path(args.library).resolve()
    libraries = list(dict.fromkeys(cfg.libraries + [root]))
    cat = catalogue.build(env, libraries, config.discover_projects(cfg))
    block = catalogue.usage_block(cat, root)
    print(
        f"{root.name}: {block['entities']} entities; {block['used']} used by the "
        f"{block['boards_known']} board(s) the app knows, {block['unused']} used by none of them"
    )
    if args.all:
        for key, text in sorted(block["used_by"].items()):
            kind, _, name = key.split("|", 2)
            print(f"  {kind:9} {name:45} {text}")
    print("\nused by no known board (other boards exist that are not added; nothing is removed on "
          "this basis):")  # fmt: skip
    for row in block["unused_rows"]:
        print(f"  {row['kind']:9} {row['sub_library']:32} {row['name']}")
    for u in block["unresolved"]:
        print(f"  UNRESOLVED {u['project_name']}: {u['ref']} -> {u['lib_id']}")
    for p in block["problems"]:
        print(f"  PROBLEM {p}")
    return 0


def cmd_pintypes(args: argparse.Namespace) -> int:
    """Library symbols with no electrical pin types (L-SYM-05): list what would be set; with
    --apply, set it (an undo copy is kept)."""
    from . import fixes

    root = Path(args.library).resolve()
    plan = fixes.plan_library_pin_types(sorted(root.rglob("*.kicad_sym")))
    return _library_fix(args, root, plan, "pin types", "symbol")


def cmd_waive(args: argparse.Namespace) -> int:
    """A finding a person has judged acceptable, with why: written to the library's
    kicad-library.toml or the project's kicadsanity.toml, so it travels with them. It stays
    visible as a note and no longer counts as a warning or error."""
    from . import fixes, waivers

    folder = Path(args.folder).resolve()
    if folder.is_file():
        folder = folder.parent
    if not args.lift and not args.note:
        print("say why: kcs waive <folder> <check> <target> \"<why it is acceptable>\"")
        return 1
    plan = waivers.plan(folder, args.check, args.target, args.note or "", lift=args.lift)
    for a in plan.actions:
        print(f"  {a.target:45} {a.description}")
    if plan.empty:
        print("nothing to change." if args.lift else "already waived with that note.")
        return 0
    if not args.apply:
        print("\nNothing written: add --apply")
        return 0
    try:
        fixes.apply(plan, label=f"waiver in {folder.name}", undo_is_enough=True)
    except fixes.GateError as e:
        print("NOT WRITTEN:" + "".join(f"\n  - {p}" for p in e.problems))
        return 2
    print("written. The next scan shows the finding as a note.")
    return 0


def cmd_libfix(args: argparse.Namespace) -> int:
    """The one-purpose library improvements that keep a library consistent with what KiCad
    goes back to: footprint types (L-FP-05), symbols' Footprint fields without or under an
    old nickname (L-SYM-01), KiCad's stock footprint on symbols pointing at an imported copy
    (L-SYM-06), standard part-number field names (L-FIELD-01), values and descriptions
    (L-SYM-07, L-SYM-08)."""
    from . import fixes, kicadenv
    from . import manifest as manifest_mod
    from .library import scan_library

    root = Path(args.library).resolve()
    m = manifest_mod.read(root)

    def mine(suffix: str, kind: str) -> list[Path]:
        """The library's files of that kind, leaving out sub-libraries the manifest marks
        keep or later (decision 0: those are not touched until a person says so)."""
        out = []
        for f in sorted(root.rglob(suffix)):
            sub = f.parent.relative_to(root).as_posix() if f.parent != root else f.name
            if m is None or m.home_of(sub, kind) not in (manifest_mod.KEEP, manifest_mod.LATER):
                out.append(f)
        return out

    if args.action == "types":
        plan = fixes.plan_library_types(mine("*.kicad_mod", "footprint"))
        return _library_fix(args, root, plan, "footprint types", "footprint")
    env = kicadenv.discover()
    files = mine("*.kicad_sym", "symbol")
    if args.action == "fpfields":
        plan = fixes.plan_library_footprint_fields(files, scan_library(root, env), env)
        return _library_fix(args, root, plan, "footprint fields", "symbol")
    if args.action == "stockfp":
        plan = fixes.plan_library_swaps(files, env)
        return _library_fix(args, root, plan, "stock footprints", "symbol")
    if args.action == "text":
        from . import config, libtext, standards

        merged = standards.merge(sorted({root, *config.load().libraries}))
        plan = libtext.plan(files, merged)
        return _library_fix(args, root, plan, "values and descriptions", "symbol")
    plan = fixes.plan_library_field_names(files)
    return _library_fix(args, root, plan, "field names", "symbol")


def cmd_link_models(args: argparse.Namespace) -> int:
    """Library footprints whose 3D model is embedded or reached by another path (L-STR-04,
    L-FP-02): put each model as a file in the library's .3dshapes folder and link to it."""
    from . import fixes, kicadenv, manifest

    root = Path(args.library).resolve()
    env = kicadenv.discover()
    m = manifest.read(root)

    def excused(file: Path) -> bool:  # a sub-library the manifest leaves as it is (keep / later)
        sub = file.parent.relative_to(root).as_posix()
        return m is not None and m.home_of(sub, "footprint") in (manifest.KEEP, manifest.LATER)

    files = sorted(f for f in root.rglob("*.kicad_mod") if not excused(f))
    plan = fixes.plan_library_link(files, root, env)
    if plan.files:
        size = sum(len(d) for d in plan.files.values())
        print(f"  {len(plan.files)} model file(s), {size // 1024} KB, into "
              f"{next(iter(plan.files)).parent.name}")  # fmt: skip
    return _library_fix(args, root, plan, "linked 3D models", "footprint")


def cmd_libvar(args: argparse.Namespace) -> int:
    """Define the library's path variable (its manifest's ``variable``) in KiCad's settings."""
    from . import kicadenv, register

    root = Path(args.library).resolve()
    plan = register.plan_variable(kicadenv.discover(), root)
    for p in plan.problems:
        print(f"  PROBLEM {p}")
    if plan.problems:
        return 2
    if not plan.edits:
        print(f"  {plan.variable} already points at {root} here: nothing to do.")
        return 0
    print(f"  KiCad path variable {plan.variable} = {root}")
    if not args.apply:
        print("\nThis edits KiCad's own configuration. Nothing written: add --apply")
        return 0
    try:
        backups = register.apply_registration(plan)
    except RuntimeError as e:
        print(f"  not written: {e}")
        return 2
    print("done" + (f" (backup: {backups[0].name})" if backups else "") + ".")
    return 0


def cmd_courtyards(args: argparse.Namespace) -> int:
    """Library footprints whose courtyard is only a marker, or is on the wrong side (L-FP-04):
    list them; with --apply, draw real ones (an undo copy is kept)."""
    from . import fixes

    root = Path(args.library).resolve()
    plan = fixes.plan_library_courtyards(sorted(root.rglob("*.kicad_mod")))
    return _library_fix(args, root, plan, "real courtyards", "footprint")


def _library_fix(args: argparse.Namespace, root: Path, plan, label: str, what: str) -> int:
    from . import fixes, gitops

    for a in plan.actions:
        print(f"  {a.target:45} {a.description}")
    for a in plan.skipped:
        print(f"  SKIPPED {a.target}: {a.description}")
    if plan.empty:
        print("nothing to do in this library.")
        return 0
    if not args.apply:
        print(
            f"\n{len(plan.edits)} {what} file(s) would be rewritten. Nothing written: add --apply"
        )
        return 0
    branch = None if args.on_default_branch else gitops.shared_default_branch(root)
    if branch:
        print(f"NOT WRITTEN: {root.name} is shared and on its default branch '{branch}': make a "
              "branch first, or pass --on-default-branch")  # fmt: skip
        return 2
    try:
        written = fixes.apply(plan, label=f"{label} in {root.name}")
    except fixes.GateError as e:
        print("NOT WRITTEN:" + "".join(f"\n  - {p}" for p in e.problems))
        return 2
    rewritten = len([p for p in written if p in plan.edits])
    added = f", {len(written) - rewritten} new file(s)" if len(written) > rewritten else ""
    print(f"\n{rewritten} {what} file(s) rewritten{added}. 'kcs undo --last' takes it back.")
    return 0


def cmd_source(args: argparse.Namespace) -> int:
    """Part repositories: git repositories with KiCad parts, cloned into the cache."""
    from .parts import repos

    try:
        if args.action == "add":
            if not args.value:
                print("usage: kcs source add <git url> [--name NAME]")
                return 1
            repo = repos.add(args.value, args.name or "")
            when = f"commit {repo.commit}, {repo.updated}"
            print(f"added '{repo.name}': {repo.symbol_files} symbol libraries, "
                  f"{repo.footprints} footprints ({when})")  # fmt: skip
        elif args.action == "update":
            names = [args.value] if args.value else [r.name for r in repos.listing()]
            for name in names:
                repo = repos.update(name)
                print(f"{repo.name}: now at {repo.commit} ({repo.updated})")
        elif args.action == "remove":
            repos.remove(args.value or "")
            print(f"removed '{args.value}' (its clone in the cache is deleted)")
    except repos.RepoError as e:
        print(f"error: {e}")
        return 1
    if args.action == "list":
        found = repos.listing()
        for r in found:
            state = f"{r.commit} {r.updated}" if r.present else "NOT CLONED (kcs source update)"
            print(f"  {r.name:32} {r.symbol_files:4} symbol libs {r.footprints:6} footprints  "
                  f"{state}\n    {r.url}\n    licence: {r.licence or '-'}")  # fmt: skip
        if not found:
            print("no part repositories yet:  kcs source add <git url>")
    return 0


def cmd_find(args: argparse.Namespace) -> int:
    """Search for a part: your libraries, KiCad's libraries, then LCSC / JLCPCB."""
    from . import config, kicadenv
    from .parts import search

    query = " ".join(args.query)
    hits, problems = search.search(query, kicadenv.discover(), config.load().libraries,
                                   online=not args.offline)  # fmt: skip
    if args.json:
        print(json.dumps([h.to_dict() for h in hits], indent=2))
        return 0
    tier = None
    for h in hits:
        if h.tier != tier:
            tier = h.tier
            print(f"\n{tier.upper()}")
        if h.lcsc and h.tier == search.LCSC:
            stock = "-" if h.stock is None else str(h.stock)
            kind = "basic" if h.basic else "extended"
            print(f"  {h.lcsc:12} {h.name:28} {h.manufacturer[:16]:16} {h.package[:18]:18} "
                  f"stock {stock:>7} {kind:8} {h.detail[:60]}")  # fmt: skip
        else:
            print(f"  {h.library + ':' + h.name:48} {h.footprint[:44]:44} {h.detail[:60]}")
    for problem in problems:
        print(f"\n! {problem}")
    if not hits:
        print("nothing found.")
    elif any(h.tier == search.LCSC for h in hits):
        print("\nadd one with:  kcs part add <library> <LCSC number>")
    return 0


def cmd_part(args: argparse.Namespace) -> int:
    """A downloaded part (vendor zip, folder or file) into a library: look, draw, plan, apply."""
    import re

    from . import config, fixes, gitops, kicadenv
    from .parts import intake, lcsc, repos

    library, download = Path(args.library), Path(args.download)
    picked = re.fullmatch(r"([^/:]+)/([^:]+):(.+)", args.download)
    if not download.exists() and picked and picked.group(1) in config.load().sources:
        try:  # "<repository>/<library>:<symbol>", as `kcs find` prints it
            download = repos.bundle(*picked.groups())
        except repos.RepoError as e:
            print(f"error: {e}")
            return 1
    elif not download.exists() and lcsc.is_part_number(args.download):
        try:  # an LCSC part number: fetched into the cache, then treated like any download
            download = lcsc.fetch(args.download)
        except lcsc.SourceError as e:
            print(f"error: {e}")
            return 1
    if not library.is_dir() or not download.exists():
        print("need an existing library folder, and a download (zip, folder or file) or an "
              "LCSC part number (C12345)")  # fmt: skip
        return 1
    env = kicadenv.discover()
    found = intake.look(download, library, env)
    b = found.bundle
    print(f"{download.name}: from {b.vendor} - {len(b.symbols)} symbol file(s), "
          f"{len(b.footprints)} footprint(s), {len(b.models)} 3D model(s)")  # fmt: skip
    for check in found.record.checks:
        print(f"  {check}")
    for note in found.notes + [f"already in the library: {a}" for a in found.already]:
        print(f"  note: {note}")
    if found.record.blocked:
        print("\nnot possible - see the failed check(s) above.")
        return 2
    for number, p in enumerate(found.placements, start=1):
        print(f"  3D placement {number}. {p.label:40} offset {p.offset}  rotation {p.rotate}")
    if args.pictures:
        pics, problems = intake.pictures(env, found, Path(args.pictures))
        print(
            f"  {len(pics)} picture(s) in {args.pictures}" + "".join(f"\n  ! {p}" for p in problems)
        )
    from . import libtext, standards

    plan = intake.plan(found, args.pick,
                       text=libtext.filler(standards.merge(config.load().libraries)))  # fmt: skip
    print(f"\ninto {found.dest.library_root} as '{found.dest.nickname}':")
    for a in plan.actions:
        print(f"  {a.target:36} {a.description}")
    for a in plan.skipped:
        print(f"  SKIPPED {a.target}: {a.description}")
    problems = fixes.gate_problems(list(plan.edits), force=False)
    branch = gitops.shared_default_branch(library)
    if branch and not args.on_default_branch:
        problems.append(f"the library is shared and on its default branch '{branch}': make a "
                        "branch first, or pass --on-default-branch")  # fmt: skip
    if not args.apply or plan.empty:
        print("\ndry run - nothing written.  safety gate: "
              + ("open" if not problems else "CLOSED: " + "; ".join(problems)))  # fmt: skip
        return 0
    if problems:
        print("\nNOT APPLIED - nothing was written:" + "".join(f"\n  - {p}" for p in problems))
        return 2
    written = fixes.apply(plan)
    print(f"\nwritten: {len(written)} file(s). Review with git diff, then commit.")
    return 0


def cmd_rohs(args: argparse.Namespace) -> int:
    """What the distributor lists for every part on a board: RoHS or not, and replacements."""
    from . import kicadenv, project, rohs

    pro = project.read_project(Path(args.project)).pro

    def progress(done: int, total: int) -> None:
        print(f"\r  asked about {done} of {total} parts", end="", file=sys.stderr)

    try:
        report = rohs.check_project(pro, kicadenv.discover(), args.refresh, progress)
    except RuntimeError as e:
        print(f"not checked: {e}")
        return 1
    print("", file=sys.stderr)
    if args.json:
        print(json.dumps(report.to_dict(), indent=1))
    else:
        print(report.markdown())
    if args.md:
        Path(args.md).write_text(report.markdown(), encoding="utf-8")
    # no_certificate: every part listed, one the library requires a certificate for has none
    # (force U4, 2026-11-09 - this mapping lacked it and the command ended in a KeyError)
    return {"listed": 0, "not_rohs": 2, "incomplete": 3, "no_certificate": 4}[report.verdict]


def cmd_rohs_certificate(args: argparse.Namespace) -> int:
    """A RoHS certificate held for a part no distributor lists: the document copied into the
    library's rohs-certificates/ folder and registered in its rohs-certificates.toml."""
    import re as _re
    from datetime import date

    from . import fixes, rohs

    library, document = Path(args.library).resolve(), Path(args.document)
    if not document.is_file():
        print(f"no such file: {document}")
        return 1
    if not (library / "kicad-library.toml").is_file():
        print(f"not a library on the dashboard (no kicad-library.toml): {library}")
        return 1
    stem = _re.sub(r"[^A-Za-z0-9._-]+", "_", f"{args.mpn}_RoHS")
    target = library / rohs.HELD_FOLDER / f"{stem}{document.suffix.lower()}"
    register = library / rohs.HELD_FILE
    before = register.read_text(encoding="utf-8") if register.is_file() else ""
    entry = {"mpn": args.mpn, "manufacturer": args.manufacturer or "",
             "document": target.relative_to(library).as_posix(), "issued": args.issued or "",
             "note": args.note or "", "added": date.today().isoformat()}  # fmt: skip
    plan = fixes.FixPlan(project=library.name)
    plan.edits[register] = (before, rohs.held_text(before, entry))
    plan.actions.append(fixes.Action("F-ROHS-HELD", args.mpn,
                                     f"certificate {document.name} -> {entry['document']}"))
    print(f"  {args.mpn}: {document.name} -> {entry['document']}, registered in {register.name}")
    if not args.apply:
        print("Nothing written: add --apply")
        return 0
    try:
        fixes.apply(plan, False, f"RoHS certificate for {args.mpn}", undo_is_enough=True)
    except fixes.GateError as e:
        print("not written: " + "; ".join(e.problems))
        return 1
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(document.read_bytes())
    print("written; 'kcs rohs <board>' reads it on the next check")
    return 0


def cmd_replace(args: argparse.Namespace) -> int:
    """Another part in a part's place: planned, proved on a copy, written only with --apply."""
    from . import fixes, kicadenv, project, proof, replace, rohs

    pro = project.read_project(Path(args.project)).pro
    env = kicadenv.discover()
    info = rohs.lookup(args.number)
    if info is None:
        print(f"not known at LCSC / JLCPCB: {args.number}")
        return 1
    refs = [r.strip() for r in args.refs.split(",") if r.strip()]
    new = replace.NewPart(info.code, info.mpn, info.manufacturer, info.datasheet,
                          value=args.value)  # fmt: skip
    plan = replace.plan_replacement(pro, refs, new)
    print(f"{info.code} {info.mpn} ({info.manufacturer}) - {rohs.WORDS[info.status]}")
    for a in plan.actions + plan.skipped:
        print(f"  {a.target}: {a.description}")
    if plan.empty:
        print("nothing to change")
        return 0
    # a new value shows in the BOM and placement files: that change is the point of it
    found = proof.prove(pro, env, plan, fabrication_must_not_change=not args.value,
                        rules=not args.no_rules)  # fmt: skip
    for line in found.lines:
        print(f"  {line}")
    for problem in found.problems:
        print(f"  STANDS IN THE WAY: {problem}")
    if found.problems:
        return 2
    if not args.apply:
        print(f"{len(plan.edits)} file(s) would change. Nothing written: add --apply")
        return 0
    try:
        written = fixes.apply(plan, False, f"{', '.join(refs)}: {info.mpn}")
    except fixes.GateError as e:
        print("not written: " + "; ".join(e.problems))
        return 1
    print(f"{len(written)} file(s) written (undo copy kept)")
    return 0


def cmd_sync(args: argparse.Namespace) -> int:
    """Every part on a board from a shared library, no library of the board's own (PLAN-SYNC):
    status, archive."""
    import json

    from . import config, fixes, kicadenv, sync
    from .project import read_project

    if args.action == "archive":
        if not args.projects:
            print('usage: kcs sync archive <project> ["<reason>"] [--lift] [--apply]')
            return 2
        pro = read_project(Path(args.projects[0])).pro
        plan = sync.plan_archive(pro.parent, not args.lift, " ".join(args.projects[1:]))
        for a in plan.actions:
            print(f"  {a.target}: {a.description}")
        if plan.empty:
            print("already so")
            return 0
        if not args.apply:
            print("Nothing written: add --apply")
            return 0
        try:
            written = fixes.apply(plan, False, f"{plan.project}: sync archive",
                                  undo_is_enough=True)  # fmt: skip
        except fixes.GateError as e:
            print("not written: " + "; ".join(e.problems))
            return 1
        print(f"{len(written) + len(plan.deletes)} file(s) written (undo copy kept)")
        return 0

    env, cfg = kicadenv.discover(), config.load()
    if args.action == "record":
        # F-RECORD: the library version of every part whose board copy equals the library's
        from datetime import date

        if not args.projects:
            print("usage: kcs sync record <project> [--apply]")
            return 2
        project = read_project(Path(args.projects[0]))
        plan, left = sync.record_plan(project, env, date.today().isoformat())
        for a in plan.actions:
            print(f"  {a.target:40} {a.description}")
        for s in left:
            print(f"  NOT RECORDED  {s.kind} {s.lib_id} ({', '.join(s.refs[:6])}): {s.state}"
                  + (f" - {'; '.join(s.words[:2])}" if s.words else ""))  # fmt: skip
        if plan.empty:
            print("the record is up to date")
            return 0
        if not args.apply:
            print(f"{len(plan.actions)} part(s) to record in {sync.LOCK}. Nothing written: "
                  "add --apply")  # fmt: skip
            return 0
        try:
            written = fixes.apply(plan, False, f"{project.name}: sync record",
                                  undo_is_enough=True)  # fmt: skip
        except fixes.GateError as e:
            print("not written: " + "; ".join(e.problems))
            return 1
        print(f"{len(written)} file(s) written (undo copy kept)")
        return 0

    if args.action == "adopt":
        return _sync_adopt(args, env, cfg)

    projects = [Path(p) for p in args.projects] or config.discover_projects(cfg)
    rows = []
    for path in projects:
        try:
            project = read_project(path)
        except Exception as err:  # one unreadable project must not hide the rest
            rows.append({"project": Path(path).stem, "state": f"not read: {err}"})
            continue
        if project.needs_upgrade:
            rows.append({"project": project.name, "path": str(project.pro),
                         "state": "needs upgrade"})  # fmt: skip
            continue
        found = sync.detect(project, env, cfg.home_for(project.dir))
        rows.append({"project": project.name, "path": str(project.pro)} | sync.block(found))
    if args.json:
        print(json.dumps(rows, indent=1))
        return 0
    print(f"{'board':26} {'state':17} {'own libs':>8} {'symbols':>8} {'footprints':>10} "
          f"{'no library':>10} {'models':>6}")  # fmt: skip
    for r in rows:
        if "unsynced" not in r:
            print(f"{r['project']:26} {r['state']}")
            continue
        print(f"{r['project']:26} {r['state']:17} {len(r['libraries']):>8} "
              f"{r['symbols_from_board']:>8} {r['footprints_from_board']:>10} "
              f"{r['embedded_only'] + r['no_library']:>10} {r['project_models']:>6}")  # fmt: skip
        for lib in r["libraries"]:
            print(f"{'':28}{lib['kind']} library '{lib['nickname']}' ({lib['uri']}): "
                  f"{lib['used']} placed")  # fmt: skip
    done = [r for r in rows if "unsynced" in r]
    with_libs = sum(1 for r in done if r["libraries"])
    print(f"\n{len(done)} board(s) read; {with_libs} with libraries of their own; "
          f"{sum(r['symbols_from_board'] for r in done)} symbols and "
          f"{sum(r['footprints_from_board'] for r in done)} footprints from them; "
          f"{sum(r['embedded_only'] for r in done)} symbols with no library; "
          f"{sum(r['project_models'] for r in done)} parts with a 3D model from the project folder")  # noqa: E501
    return 0


def _sync_adopt(args: argparse.Namespace, env, cfg) -> int:
    """F-ADOPT: the board's own libraries emptied into its home library, the board relinked
    and proved on a copy, its libraries removed (PLAN-SYNC §8)."""
    from . import adopt, fixes, gitops, proof
    from .project import read_project

    if not args.projects:
        print("usage: kcs sync adopt <project> [--apply] [--outputs-may-change]")
        return 2
    project = read_project(Path(args.projects[0]))
    home = cfg.home_for(project.dir)
    if home is None:
        print("no home library for this board's folder: 'kcs config set-home' first")
        return 1
    found = adopt.plan(project.pro, env, home)
    print(f"home library: {home} (as {found.dest.nickname})")
    for move in found.moves:
        print(f"  {move.how:9} {move.kind:9} {move.old_id:40} {', '.join(move.refs[:6])}: "
              f"{move.why}")  # fmt: skip
        if move.near:
            print(f"{'':12}near: {', '.join(move.near[:3])} has its pads in the same places, "
                  "sized otherwise - a copper change, so not taken")  # fmt: skip
    for problem in found.problems:
        print(f"  PROBLEM  {problem}")
    library_plan = adopt.plan_library(found)
    board_plan = adopt.plan_board(found, env)
    for a in board_plan.actions:
        if a.target in {lib.label for lib in found.libraries}:
            print(f"  removed   {a.target}")
    for a in board_plan.skipped:
        print(f"  KEPT      {a.target}: {a.description}")
    if library_plan.empty and board_plan.empty:
        print("nothing to adopt")
        return 0
    branch = gitops.shared_default_branch(home)
    if branch and not library_plan.empty and not args.on_default_branch:
        print(f"the home library is on its shared default branch '{branch}': make a branch "
              "there first (or --on-default-branch)")  # fmt: skip
        return 1
    if args.apply:  # the board's half asked first: never write the library's half alone
        blocked = fixes.gate(board_plan)
        if blocked:
            print("nothing written: " + "; ".join(blocked))
            return 1
    if args.apply and not library_plan.empty:
        # the library's additions first: nothing uses them until the board is relinked, and the
        # proof's copy then reads the libraries as they will be
        try:
            fixes.apply(library_plan, False, f"{project.name}: parts moved into "
                        f"{found.dest.nickname}", undo_is_enough=True)  # fmt: skip
        except fixes.GateError as e:
            print("not written: " + "; ".join(e.problems))
            return 1
        print(f"{len(library_plan.edits)} library file(s) written (undo copy kept)")
    found_proof = proof.prove(project.pro, env, board_plan,
                              fabrication_must_not_change=not args.outputs_may_change)  # fmt: skip
    for line in found_proof.lines:
        print(f"  {line}")
    for problem in found_proof.problems:
        print(f"  STANDS IN THE WAY: {problem}")
    if not args.apply:
        note = (" (parts moved into the library are not there yet, so KiCad's library checks "
                "on the copy count them as missing)" if not library_plan.empty else "")
        print(f"{len(library_plan.edits)} library file(s) and {len(board_plan.edits)} board "
              f"file(s) would change, {len(board_plan.deletes)} removed{note}. Nothing "
              "written: add --apply")  # fmt: skip
        return 0
    if found_proof.problems:
        print("the board was not changed; the library's additions stay ('kcs undo --last' "
              "takes them back)")  # fmt: skip
        return 2
    try:
        written = fixes.apply(board_plan, False, f"{project.name}: board libraries adopted")
    except fixes.GateError as e:
        print("not written: " + "; ".join(e.problems))
        return 1
    print(f"{len(written)} board file(s) written or removed (undo copy kept); "
          "'kcs sync record' records the board now")  # fmt: skip
    return 0


def cmd_upgrade(args: argparse.Namespace) -> int:
    """Bring a project's files to the current KiCad format (KiCad's converter, on a copy first)."""
    from . import fixes, kicadenv, upgrade

    plan = upgrade.plan_upgrade(Path(args.project), kicadenv.discover())
    for a in plan.actions:
        print(f"  {a.target}: {a.description}")
    for a in plan.skipped:
        print(f"  {a.target}: {a.description}")
    if plan.empty:
        print("nothing to upgrade")
        return 0
    if not args.apply:
        print(f"{len(plan.edits)} file(s) would be rewritten. Nothing written: add --apply")
        return 0
    try:
        written = fixes.apply(plan, False, f"upgrade {plan.project} to the current KiCad format")
    except fixes.GateError as e:
        print("not written: " + "; ".join(e.problems))
        return 1
    print(f"{len(written)} file(s) rewritten (undo copy kept)")
    return 0


def cmd_parts(args: argparse.Namespace) -> int:
    """One record per component: symbol, footprint, 3D models - and the totals of them."""
    from collections import Counter

    from . import catalogue, components, config, kicadenv

    env = kicadenv.discover()
    cat = stock = None
    if not args.quick:  # where else the same parts are: every library, and KiCad's footprints
        cfg = config.load()
        cat = catalogue.build(env, cfg.libraries, [])
        stock = catalogue.stock_footprints(env)
    records = components.components(Path(args.project), env, cat, stock)
    if args.json:
        print(json.dumps([r.to_dict() for r in records], indent=1))
        return 0
    shown = [r for r in records if not args.ref or r.ref in args.ref]
    for r in shown:
        s, f = r.symbol, r.footprint
        sym = f"{components.library_label(s.link)}: {s.vs_library.state}" if s else "(no symbol)"
        side = " (back)" if f and f.side == "back" else ""
        fp = f"{components.library_label(f.link)}: {f.vs_library.state}{side}" if f else "(none)"
        model = "; ".join(f"{m.where}" + (f", {m.vs_library_model}" if m.vs_library_model !=
                          components.NOT_COMPARED else "") + (f", {m.placement}" if m.placement !=
                          components.NOT_CHECKED else "") for m in r.models)  # fmt: skip
        print(f"{r.ref:7} {r.value[:16]:16} {sym:34} {fp:38} {model}")
        if args.ref or args.detail:
            for label, part in (("symbol", s), ("footprint", f)):
                if part is None:
                    continue
                print(f"          {label}: {part.link.lib_id} -> {part.link.library or '?'}"
                      + (f"  [this board's own table; globally {part.link.shadows_global}]"
                         if part.link.shadows_global else ""))  # fmt: skip
                for d in part.vs_library.differences:
                    print(f"            {d}")
                for e in part.elsewhere:
                    print(f"            also: {e}")
            for m in r.models:
                if m.reference or m.detail:
                    print(f"          3D: {m.reference}  {m.detail}")
        for a in r.anomalies:
            print(f"          ! {a}")
    totals = components.counts(records)
    print(f"\n{len(records)} components")
    for kind in ("symbols", "footprints"):
        by_label: dict[str, Counter] = {}
        for (label, state), n in totals[kind].items():
            by_label.setdefault(label, Counter())[state] = n
        groups = sorted(by_label.items(), key=lambda x: -x[1].total())
        print(f"  {kind:10} " + " | ".join(
            f"{label} {states.total()} ("
            + ", ".join(f"{n} {s}" for s, n in states.most_common()) + ")"
            for label, states in groups))  # fmt: skip
    print("  3D models  " + " | ".join(f"{s} {n}" for s, n in totals["models"].most_common()))
    return 0


def cmd_libview(args: argparse.Namespace) -> int:
    """A library's parts: each symbol with its footprint and 3D model, and who uses them."""
    from . import catalogue, config, kicadenv, libview

    env = kicadenv.discover()
    cfg = config.load()
    root = Path(args.library).resolve()
    cat = catalogue.build(env, list(dict.fromkeys(cfg.libraries + [root])),
                          config.discover_projects(cfg))  # fmt: skip
    found = libview.entries(cat, root, env)
    if args.json:
        print(json.dumps([e.to_dict() for e in found], indent=1))
        return 0
    wanted = [n.lower() for n in args.name]
    shown = [e for e in found if (not args.unused or not e.used)
             and (not wanted or any(n in e.name.lower() for n in wanted))]  # fmt: skip
    for e in shown:
        kind = {"part": "", "footprint": "(footprint only) ", "model": "(3D model only) "}[e.kind]
        where = e.symbol_library or e.footprint_library or Path(e.model_file).parent.name
        print(f"{kind}{e.name}   [{where}]" + (f"   {e.value}" if e.value and e.value != e.name
                                                 else ""))  # fmt: skip
        if e.description:
            print(f"    {e.description[:100]}")
        if e.kind == "part":
            fp = (f"{e.footprint_library}/{Path(e.footprint_file).stem}" if e.footprint
                  else e.footprint_note)  # fmt: skip
            print(f"    footprint: {fp}" + (f"  (shared with {', '.join(e.shared_with)})"
                                            if e.shared_with else ""))  # fmt: skip
            if e.footprint and e.footprint_note:
                print(f"    ! {e.footprint_note}")
        if e.models:
            print(f"    3D: {'; '.join(e.models)}")
        if e.derives_from or e.derived_by:
            print(f"    derives from {e.derives_from}" if e.derives_from else
                  f"    derived by {', '.join(e.derived_by)}")  # fmt: skip
        if e.part_numbers:
            print("    " + " | ".join(f"{k} {v}" for k, v in e.part_numbers.items()))
        users = "; ".join(u for u in (e.symbol_users, e.footprint_users) if u)
        print(f"    used by: {users or 'no board KiCadSanity knows'}")
    parts = sum(1 for e in found if e.kind == "part")
    print(f"\n{len(found)} entries: {parts} parts, "
          f"{sum(1 for e in found if e.kind == 'footprint')} footprints on their own, "
          f"{sum(1 for e in found if e.kind == 'model')} 3D model files on their own; "
          f"{sum(1 for e in found if not e.used)} used by none of the {len(cat.projects)} boards "
          "KiCadSanity knows")  # fmt: skip
    return 0


def cmd_rename_project(args: argparse.Namespace) -> int:
    """Rename a project: its files, its folder, the name inside them; optionally move it."""
    from . import fixes, rename_project

    plan = rename_project.plan_rename(
        Path(args.project), args.name, Path(args.to) if args.to else None, not args.files_only
    )
    print(f"{plan.old_pro}\n  -> {plan.new_pro}")
    for line in plan.changes:
        print(f"  {line}")
    for line in plan.left:
        print(f"  not changed: {line}")
    if plan.problems:
        print("cannot be made yet: " + "; ".join(plan.problems))
        return 1
    if not args.apply:
        print("Nothing written: add --apply")
        return 0
    try:
        rename_project.apply_rename(plan)
    except fixes.GateError as e:
        print("not done: " + "; ".join(e.problems))
        return 1
    print("done ('kcs undo --last' takes it back)")
    return 0


def cmd_gerbers(args: argparse.Namespace) -> int:
    """kcs gerbers <first> <second>: fabrication files from two tools compared as boards."""
    import os
    import subprocess
    import tempfile

    from . import gerbercmp, kicadenv

    first, second = Path(args.first), Path(args.second)
    for p in (first, second):
        if not p.exists():
            print(f"not found: {p}")
            return 2
    board = None
    if second.suffix in (".kicad_pro", ".kicad_pcb"):
        board = second.with_suffix(".kicad_pcb")
    elif second.is_dir() and not any(f.suffix.lower() in (".gbr", ".gtl", ".drl")
                                     for f in second.iterdir()):  # fmt: skip
        board = next(iter(sorted(second.glob("*.kicad_pcb"))), None)
    with tempfile.TemporaryDirectory(prefix="kcs-gerbers-") as tmp:
        if board is not None:
            if not board.is_file():
                print(f"no board: {board}")
                return 2
            cli = kicadenv.discover().install.cli
            for what in ("gerbers", "drill"):
                subprocess.run([str(cli), "pcb", "export", what, "--output", tmp + os.sep,
                                str(board)], capture_output=True, text=True, timeout=600)  # fmt: skip  # noqa: E501
            second_files = Path(tmp)
            label = f"{board} (exported now)"
        else:
            second_files, label = second, str(second)
        result = gerbercmp.compare(first, second_files, args.tolerance)
        print(gerbercmp.report(result, str(first), label))
    return 0 if result.same_board else 1


def cmd_outputs(args: argparse.Namespace) -> int:
    """Fabrication outputs: record them, list recordings, compare two (PLAN-OUTPUTS G1)."""
    from . import config, kicadenv, outputs, project

    pro = project.read_project(Path(args.project)).pro
    if args.action == "record":
        env = kicadenv.discover()
        if args.git:
            try:
                rec = outputs.record_from_git(pro, env, args.git, args.label or "")
            except RuntimeError as e:
                print(f"not recorded: {e}")
                return 1
        else:
            rec = outputs.record(pro, env, args.label or "", "manual")
        outputs.prune(pro, config.load().outputs_keep)
        print(f"recorded {len(rec.files)} files in {rec.seconds} s -> {rec.folder}")
        for p in rec.problems:
            print(f"  problem: {p}")
        return 1 if rec.problems and not rec.files else 0
    if args.action == "list":
        known = outputs.recordings(pro)
        if not known:
            print(f"no recordings yet for {pro.stem}: kcs outputs record {pro}")
            return 0
        for r in known:
            dirty = f", {len(r.dirty)} uncommitted" if r.dirty else ""
            pinned = "  (pinned)" if r.pinned else ""
            print(f"{r.stamp:32} {r.when}  {r.label or r.why:24} {len(r.files)} files  "
                  f"{r.branch}@{r.commit[:8]}{dirty}{pinned}")  # fmt: skip
        return 0
    if args.action in ("pin", "unpin", "forget"):
        rec = outputs.find(pro, args.a or "latest")
        if rec is None:
            print(f"no such recording: {args.a}")
            return 1
        if args.action == "forget":
            outputs.forget(rec)
        else:
            outputs.pin(rec, args.action == "pin")
        print(f"{args.action}: {rec.stamp}")
        return 0
    # compare
    a = outputs.find(pro, args.a or "previous")
    b = outputs.find(pro, args.b or "latest")
    if a is None or b is None:
        known = outputs.recordings(pro)
        print(f"need two recordings ({len(known)} known): kcs outputs record {pro}")
        return 1
    report = outputs.compare(a, b)
    if args.json:
        print(json.dumps(report.to_dict(), indent=1))
    else:
        print(report.markdown(), end="")
    return 0 if report.all_same else 2


def cmd_audit(args: argparse.Namespace) -> int:
    """Compare a library with an earlier git revision: pads, pins, what moved, what is gone."""
    from . import audit, kicadenv

    library = Path(args.library)
    if not library.is_dir():
        print(f"library folder not found: {library}")
        return 1
    result = audit.audit_library(library, kicadenv.discover(), args.base)
    print(f"{library.name}: now, compared with '{result.base}'")
    print(f"  {result.unchanged:5} part(s) with identical pads / pins, in the same place")
    sections = [
        ("moved, pads / pins identical", result.moved, args.verbose),
        ("differ only in graphics count / 3D refs / Footprint field", result.cosmetic, True),
        ("new", result.added, args.verbose),
        ("REMOVED - each needs a reason", result.removed, True),
        ("DIFFERENT PARTS SHARED A NAME, and this one is gone", result.variants_dropped, True),
        ("PADS OR PINS CHANGED", result.changed, True),
        ("could not be read", result.problems, True),
    ]
    for title, rows, listed in sections:
        print(f"  {len(rows):5} {title}")
        for row in rows if listed else []:
            print(f"          {row}")
    if not result.ok:
        print("\nverdict: PADS OR PINS CHANGED - do not merge before these are understood.")
        return 3
    if result.needs_decision:
        print("\nverdict: no surviving part's pads or pins changed; the parts listed as gone "
              "need a person's agreement.")  # fmt: skip
        return 2
    print("\nverdict: no pad or pin changed, nothing lost.")
    return 0


def cmd_tidy(args: argparse.Namespace) -> int:
    """One step of tidying a library folder; meant to become one commit."""
    import subprocess

    from . import fixes, kicadenv, tidy

    library = Path(args.library)
    if not library.is_dir():
        print(f"library folder not found: {library}")
        return 1
    if args.step == "list":
        for name, about in tidy.STEPS.items():
            print(f"  {name:26} {about}")
        return 0
    env = kicadenv.discover()
    plan = tidy.PLANNERS[args.step](library, env)
    print(f"{library.name} - {args.step}: {len(plan.edits)} file(s) changed, "
          f"{len(plan.deletes)} removed")  # fmt: skip
    shown = plan.actions if args.verbose else plan.actions[:25]
    for a in shown:
        print(f"  {a.target:44} {a.description}")
    if len(plan.actions) > len(shown):
        print(f"  ... and {len(plan.actions) - len(shown)} more (use -v)")
    for a in plan.skipped:
        print(f"  SKIPPED {a.target}: {a.description}")
    if args.diff:
        print(plan.diff())
    if plan.empty:
        print("nothing to do.")
        return 0

    def git(*a: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", "-C", str(library), *a], capture_output=True, text=True)

    branch = git("branch", "--show-current").stdout.strip()
    problems = fixes.gate_problems(list(plan.edits) + plan.deletes, force=False)
    if branch in ("main", "master") and not args.on_default_branch:
        problems.append(
            f"the library is on its default branch '{branch}': make a branch first "
            "(git switch -c kicadsanity-tidy), or pass --on-default-branch"
        )
    if not args.apply:
        print("\ndry run - nothing written.")
        print("  safety gate: " + ("open" if not problems else "CLOSED: " + "; ".join(problems)))
        return 0
    if problems:
        print("\nNOT APPLIED - nothing was written:")
        for problem in problems:
            print(f"  - {problem}")
        return 2
    try:
        touched = fixes.apply(plan)
    except fixes.GateError as e:
        print(f"\nFAILED - {e}")
        return 2
    print(f"applied: {len(touched)} file(s) on branch '{branch}'.")
    if args.commit:
        # hundreds of paths do not fit on a Windows command line: hand them to git on stdin
        paths = "\n".join(p.resolve().relative_to(library.resolve()).as_posix() for p in touched)
        added = subprocess.run(
            ["git", "-C", str(library), "add", "-A", "--pathspec-from-file=-"],
            input=paths, capture_output=True, text=True,
        )  # fmt: skip
        message = f"KiCadSanity: {tidy.STEPS[args.step]}"
        done = git("commit", "-m", message) if added.returncode == 0 else added
        if done.returncode == 0:
            print(f"committed: {message}")
        else:
            print(f"applied, but NOT committed: {(done.stderr or done.stdout).strip()}")
            return 3
    else:
        print("review with `git status` / `git diff`, then commit this step on its own.")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    """The import wizard: all fixes + promotion to the home library, as one plan."""
    from . import config, fixes, kicadenv, wizard
    from .project import read_project
    from .scan import scan_project

    env = kicadenv.discover()
    project = Path(args.project)
    chosen = [f.strip().upper() for f in args.only.split(",")] if args.only else None
    allowed = frozenset(t.strip() for t in (args.allow_drc or "").split(",") if t.strip())
    library = Path(args.library) if args.library else config.load().home_for(
        read_project(project).dir
    )  # fmt: skip
    if library is not None and not library.is_dir():
        print(f"library folder not found: {library}")
        return 1

    before = scan_project(project, env, detail=False)
    print("planning (KiCad is run several times on copies; this can take a minute or two)...")
    result = wizard.plan_import(project, env, library, chosen, allowed, args.retry_swaps)
    plan = result.plan
    print(f"\n{plan.project}: {len(plan.actions)} changes in {len(plan.edits)} file(s)")
    if result.destination:
        d = result.destination
        names = (f"'{d.nickname}': {d.symbol_file.name} + {d.footprint_dir.name}"
                 if d.footprint_nickname == d.nickname else
                 f"'{d.nickname}': {d.symbol_file.name}, "
                 f"'{d.footprint_nickname}': {d.footprint_dir.name}")  # fmt: skip
        print(f"home library: {d.library_root}  ({names})")
    from .promote import DESCRIPTIONS as promote_descriptions

    for fixer, n in plan.counts().items():
        about = fixes.DESCRIPTIONS.get(fixer) or promote_descriptions.get(fixer, "")
        print(f"  {fixer:14} x{n:<3} {about}")
    if args.verbose:
        for a in plan.actions:
            print(f"    {a.fixer:14} {a.target:34} {a.description}")
    for a in plan.skipped:
        print(f"  CANNOT BE MADE YET  {fixes.not_done_line(a)}")
    if plan.drc_new:
        print("  WARNING: KiCad's DRC would report MORE of these after the footprint swaps:")
        for kind, (was, now) in plan.drc_new.items():
            print(f"    {kind}: {was} -> {now}")
    for note in result.notes:
        print(f"  note: {note}")
    if result.destination:
        print("\nKiCad configuration:")
        for line in wizard.describe_registration(result.registration, result.destination.nickname):
            print(f"  {line}")
    if args.diff:
        print(plan.diff())
    if result.empty:
        print("\nnothing to do.")
        return 0

    problems = result.problems(args.force, args.on_default_branch)
    if not args.apply:
        print("\ndry run - nothing written.")
        print("  safety gate: " + ("open" if not problems else "CLOSED: " + "; ".join(problems)))
        print("re-run with --apply to make these changes.")
        return 0
    if problems:
        print("\nNOT APPLIED - nothing was written:")
        for problem in problems:
            print(f"  - {problem}")
        return 2
    confirmed = True
    if result.registration and result.registration.edits and not args.yes:
        answer = input(f"\nEdit KiCad's configuration in {env.config_dir} as listed above? [y/N] ")
        confirmed = answer.strip().lower() in ("y", "yes")
        if not confirmed:
            print("declined - nothing was written (the project needs the library registered).")
            return 2
    try:
        written, backups = wizard.apply_import(
            result, confirmed, args.force, args.on_default_branch
        )
    except (fixes.GateError, RuntimeError) as e:
        print(f"\nFAILED - {e}")
        return 2
    if backups:
        print("KiCad configuration updated; backups: " + ", ".join(b.name for b in backups))
    print(f"written: {len(written)} file(s)")
    after = scan_project(project, kicadenv.discover(), detail=False)
    for group in ("symbols", "footprints", "models"):
        print(f"  {group:10} {_sources_line(before['sources'].get(group, {}))}  ->  "
              f"{_sources_line(after['sources'].get(group, {}))}")  # fmt: skip
    print(
        f"  issues     {_severity_line(before['summary'])}  ->  {_severity_line(after['summary'])}"
    )
    print(
        "next, in KiCad: run 'Update PCB from Schematic' once (adopts KiCad's net names and "
        "copies symbol fields to the footprints), then check the 3D view."
    )
    print("review with `git status` / `git diff` in the project AND the library repository.")
    return 0


def cmd_promote(args: argparse.Namespace) -> int:
    """Move a project's library-less parts into its home library and register it in KiCad."""
    from . import config, fixes, kicadenv, promote, register
    from .scan import scan_project

    env = kicadenv.discover()
    project = Path(args.project)
    from .project import read_project

    project_dir = read_project(project).dir
    library = Path(args.library) if args.library else config.load().home_for(project_dir)
    if library is None:
        print("no home library for this project. Either pass --library <folder>, or set one:")
        print("  kcs config set-home <projects folder> <library folder>")
        return 1
    if not library.is_dir():
        print(f"library folder not found: {library}")
        return 1
    dest = promote.default_destination(library, env)
    print(f"home library: {library}")
    print(f"  symbols    -> {dest.symbol_file.name}   (nickname '{dest.nickname}')")
    is_new = "" if dest.footprint_dir.is_dir() else "   (new)"
    print(f"  footprints -> {dest.footprint_dir.name}   (nickname '{dest.footprint_nickname}')"
          f"{is_new}")

    before = scan_project(project, env, detail=False)
    plan = promote.plan_promotion(project, env, dest)
    reg = register.plan_registration(env, dest)
    print(f"\n{plan.project}: {len(plan.actions)} changes in {len(plan.edits)} file(s)")
    for a in plan.actions:
        print(f"  {a.fixer:13} {a.target:34} {a.description}")
    for a in plan.skipped:
        print(f"  SKIPPED {a.target}: {a.description}")

    print("\nKiCad configuration:")
    if reg.problems:
        for problem in reg.problems:
            print(f"  PROBLEM: {problem}")
    elif not reg.edits:
        print(f"  library '{dest.nickname}' is already registered - nothing to change")
    else:
        if reg.variable_is_new:
            print(f"  add path variable  ${{{reg.variable}}} = {reg.library_root}")
        for table, nick, uri in reg.rows:
            print(f"  add to {table:14} '{nick}' -> {uri}")
        print("  nothing is removed or changed; each file is backed up first")
    for row in reg.broken_rows:
        print(f"  note - already broken, left as it is: {row}")

    if args.diff:
        print(plan.diff())
    if plan.empty and not reg.edits:
        print("\nnothing to do.")
        return 0
    gate = fixes.gate_problems(list(plan.edits), args.force)
    from . import gitops

    touches_library = any(dest.library_root in p.parents for p in plan.edits)
    shared = gitops.shared_default_branch(dest.library_root) if touches_library else None
    if shared and not args.on_default_branch:
        gate.append(
            f"the library {dest.library_root.name} is shared (it has a remote) and is on its "
            f"default branch '{shared}': make a branch first, or pass --on-default-branch"
        )
    running = register.kicad_running() if reg.edits else []
    if not args.apply:
        print("\ndry run - nothing written.")
        print("  safety gate: " + ("open" if not gate else "CLOSED: " + "; ".join(gate)))
        if running:
            print(f"  KiCad is running ({', '.join(running)}): it must be closed to register")
        print("re-run with --apply to make these changes.")
        return 0

    if gate or reg.problems or running:
        print("\nNOT APPLIED - nothing was written:")
        for problem in [*gate, *reg.problems]:
            print(f"  - {problem}")
        if running:
            print(f"  - KiCad is running ({', '.join(running)}): close it first")
        return 2
    if reg.edits and not args.yes:
        answer = input(f"\nEdit KiCad's configuration in {env.config_dir} as listed above? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("declined - nothing was written (the project needs the library registered).")
            return 2
    try:
        if reg.edits:
            backups = register.apply_registration(reg)
            print("KiCad configuration updated; backups: " + ", ".join(b.name for b in backups))
        written = fixes.apply(plan, args.force)
    except (fixes.GateError, RuntimeError) as e:
        print(f"\nFAILED: {e}")
        return 2
    print(f"written: {len(written)} file(s)")
    after = scan_project(project, kicadenv.discover(), detail=False)
    for group in ("symbols", "footprints"):
        print(f"  {group:10} {_sources_line(before['sources'].get(group, {}))}  ->  "
              f"{_sources_line(after['sources'].get(group, {}))}")  # fmt: skip
    print("review with `git status` / `git diff` in BOTH the project and the library repository;")
    print("undo with `git restore` (and delete the new library files), keep with `git commit`.")
    return 0


def cmd_ui(args: argparse.Namespace) -> int:
    """Start the dashboard (a local web app) and open it in the browser."""
    from . import ui

    ui.start(port=args.port, show=not args.no_browser)
    return 0


def main(argv: list[str] | None = None) -> int:
    # part values and names hold Ω, µ, ±: a Windows console or a redirect to a file
    # (cp1252) cannot encode them, and a command died part-way through its output
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    parser = argparse.ArgumentParser(prog="kcs", description="KiCadSanity")
    parser.add_argument("--version", action="version", version=f"kcs {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("ui", help="start the dashboard in the browser")
    p.add_argument("--port", type=int, default=8642)
    p.add_argument("--no-browser", action="store_true", help="do not open a browser tab")
    p.set_defaults(func=cmd_ui)

    p = sub.add_parser("overview", help="all configured libraries and projects")
    p.add_argument("--rules", action="store_true", help="also run KiCad ERC/DRC (slower)")
    p.add_argument("--md", metavar="FILE", help="also write a Markdown report")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_overview)

    p = sub.add_parser("scan", help="run all checks on one project")
    p.add_argument("project", help="project folder or .kicad_pro")
    p.add_argument("--rules", action="store_true", help="also run KiCad ERC/DRC")
    p.add_argument("--fresh", action="store_true",
                   help="scan afresh, not from the kept result (it is kept again afterwards)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("fix", help="plan (and with --apply, make) fixes for one project")
    p.add_argument("project", help="project folder or .kicad_pro")
    p.add_argument("--only", help="comma-separated fixers, e.g. F-LINK,F-FPFIELD")
    p.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    p.add_argument("--diff", action="store_true", help="show the full diff")
    # --force is kept for old scripts and does nothing: writes are no longer gated by git
    p.add_argument("--force", action="store_true", help=argparse.SUPPRESS)
    p.add_argument(
        "--allow-drc",
        metavar="TYPES",
        help="comma-separated KiCad DRC violation types a footprint swap may introduce, "
        "e.g. courtyards_overlap on a deliberately dense board",
    )
    p.add_argument("--retry-swaps", action="store_true", help=RETRY_HELP)
    p.add_argument("--library-copy", metavar="REFS",
                   help="take these footprints fresh from their library even where they differ "
                   "in more than rounding (a person's call: the Decisions tab), e.g. Q1,U2")
    p.add_argument("--swap-refs", metavar="PATTERNS",
                   help="footprint swaps for these parts only, e.g. 'R[0-9]*,C[0-9]*,L[0-9]*' "
                   "(not 'C*', which takes CN1 too): a group at a time, so each group's copper "
                   "changes can be checked on their own")
    p.add_argument("-v", "--verbose", action="store_true", help="list every change")
    p.set_defaults(func=cmd_fix)

    p = sub.add_parser(
        "import",
        help="the import wizard: every fix + promotion to the home library, as one plan",
    )
    p.add_argument("project", help="project folder or .kicad_pro")
    p.add_argument("--library", help="home library folder (default: from `kcs config set-home`)")
    p.add_argument("--only", help="comma-separated fixers to include (default: all)")
    p.add_argument("--allow-drc", metavar="TYPES", help="DRC violation types a swap may introduce")
    p.add_argument("--retry-swaps", action="store_true", help=RETRY_HELP)
    p.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    p.add_argument("--yes", action="store_true", help="do not ask before editing KiCad's config")
    p.add_argument(
        "--on-default-branch",
        action="store_true",
        help="allow writing to a shared library that is on its default branch",
    )
    p.add_argument("--diff", action="store_true", help="show the full diff")
    # --force is kept for old scripts and does nothing: writes are no longer gated by git
    p.add_argument("--force", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("-v", "--verbose", action="store_true", help="list every change")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("promote", help="move a project's library-less parts into its home library")
    p.add_argument("project", help="project folder or .kicad_pro")
    p.add_argument("--library", help="home library folder (default: from `kcs config set-home`)")
    p.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    p.add_argument("--yes", action="store_true", help="do not ask before editing KiCad's config")
    p.add_argument(
        "--on-default-branch",
        action="store_true",
        help="allow writing to a shared library that is on its default branch",
    )
    p.add_argument("--diff", action="store_true", help="show the full diff")
    # --force is kept for old scripts and does nothing: writes are no longer gated by git
    p.add_argument("--force", action="store_true", help=argparse.SUPPRESS)
    p.set_defaults(func=cmd_promote)

    p = sub.add_parser("tidy", help="tidy a library folder, one reviewable step at a time")
    p.add_argument("library", help="library root folder")
    p.add_argument(
        "step",
        choices=["list", "upgrade-footprints"],
    )
    p.add_argument("--apply", action="store_true", help="write the changes (default: dry run)")
    p.add_argument("--commit", action="store_true", help="commit the step after applying it")
    p.add_argument("--on-default-branch", action="store_true", help="allow writing on main/master")
    p.add_argument("--diff", action="store_true", help="show the full diff")
    p.add_argument("-v", "--verbose", action="store_true", help="list every change")
    p.set_defaults(func=cmd_tidy)

    p = sub.add_parser("model", help="add a 3D model (STEP) to a library footprint")
    p.add_argument("action", choices=["add"])
    p.add_argument("library", help="library root folder")
    p.add_argument("footprint", help="footprint name (without .kicad_mod)")
    p.add_argument("step", help="the STEP file")
    p.add_argument("--pictures", metavar="DIR", help="draw the candidate placements into DIR")
    p.add_argument("--pick", type=int, help="the candidate to use (1 = first)")
    p.add_argument("--apply", action="store_true", help="write the change (default: dry run)")
    p.add_argument("--on-default-branch", action="store_true",
                   help="allow writing to a shared library on its default branch")  # fmt: skip
    p.set_defaults(func=cmd_model)

    p = sub.add_parser("undo", help="what KiCadSanity wrote lately; --last takes the newest back")
    p.add_argument("--last", action="store_true", help="undo the most recent change")
    p.set_defaults(func=cmd_undo)

    p = sub.add_parser(
        "courtyards", help="library footprints whose courtyard is only an import marker"
    )
    p.add_argument("library", help="the library folder")
    p.add_argument("--apply", action="store_true", help="draw real courtyards (undo copy kept)")
    p.add_argument("--on-default-branch", action="store_true",
                   help="allow writing a shared library on its default branch")  # fmt: skip
    p.set_defaults(func=cmd_courtyards)

    p = sub.add_parser("libop", help="merge duplicates, rename or move a library entity")
    p.add_argument("op", choices=["merge", "rename", "move", "relink"])
    p.add_argument(
        "what",
        nargs="+",
        help="merge: keep other...; rename: entity name; move: entity dest; relink: symbol|footprint Old:Id New:Id",  # noqa: E501,
    )
    p.add_argument("--keep-others", action="store_true", help="merge: relink only, remove nothing")
    p.add_argument("--project", help="relink: this board only (folder or .kicad_pro), not every known board")  # noqa: E501
    p.add_argument("--apply", action="store_true", help="write it (undo copy kept)")
    p.set_defaults(func=cmd_libop)

    p = sub.add_parser("table", help="mend an entry in KiCad's library list")
    p.add_argument("action", choices=["remove", "repoint"])
    p.add_argument("kind", choices=["symbol", "footprint"])
    p.add_argument("nickname")
    p.add_argument("--to", help="repoint: the new path or ${VARIABLE} path")
    p.add_argument("--yes", action="store_true", help="edit KiCad's configuration")
    p.set_defaults(func=cmd_table)

    p = sub.add_parser("override", help="a project's own version of a base-library part")
    p.add_argument("action", choices=["add", "drop", "fold"])
    p.add_argument("project")
    p.add_argument("kind", nargs="?", choices=["symbol", "footprint"], help="add only")
    p.add_argument("lib_id", help="add: Nick:Name of the base part; drop/fold: Local:Name")
    p.add_argument("--why", help="add: the reason, kept with the project")
    p.add_argument("--apply", action="store_true", help="write it (undo copy kept)")
    p.set_defaults(func=cmd_override)

    p = sub.add_parser("manifest", help="a library's policy file (kicad-library.toml)")
    p.add_argument("library")
    p.add_argument("--propose", action="store_true", help="print a draft from what is found")
    p.add_argument("--write", action="store_true", help="write that draft")
    p.set_defaults(func=cmd_manifest)

    p = sub.add_parser("restructure", help="the guided restructure: steps and their state")
    p.add_argument("library")
    p.set_defaults(func=cmd_restructure)

    p = sub.add_parser(
        "legacy", help="fold legacy .lib files into the symbol target, then remove them"
    )  # noqa: E501
    p.add_argument("library")
    p.add_argument("--apply", action="store_true", help="write it (undo copy kept)")
    p.add_argument("--choose", action="append", metavar="NAME=keep|replace|both[:NEW]",
                   help="a part of the same name already there: what to do (default: advised)")
    p.set_defaults(func=cmd_legacy)

    p = sub.add_parser("register", help="register a library's unregistered sub-libraries in KiCad")
    p.add_argument("library")
    p.add_argument("--yes", action="store_true", help="edit KiCad's configuration (KiCad closed)")
    p.set_defaults(func=cmd_register)

    p = sub.add_parser(
        "split", help="a one-file symbol library -> .kicad_symdir, one symbol per file"
    )  # noqa: E501
    p.add_argument("library")
    p.add_argument("source", help="the .kicad_sym file (or plain folder), relative to the library")
    p.add_argument("--apply", action="store_true", help="write the files (undo copy kept)")
    p.add_argument("--yes", action="store_true", help="also repoint KiCad's entry (KiCad closed)")
    p.set_defaults(func=cmd_split)

    p = sub.add_parser("consolidate", help="move a whole sub-library into its manifest target")
    p.add_argument("library")
    p.add_argument("sub_library", help="e.g. Shared_Housings_SOT.pretty")
    p.add_argument("--choose", action="append", metavar="NAME=keep|replace|both[:NEW]",
                   help="a part of the same name already there: what to do (default: advised)")
    p.add_argument("--to", help="destination instead of the manifest's")
    p.add_argument("--apply", action="store_true", help="write it (undo copy kept)")
    p.set_defaults(func=cmd_consolidate)

    p = sub.add_parser("usage", help="what the known boards use from a library, and what none does")
    p.add_argument("library", help="the library folder")
    p.add_argument("--all", action="store_true", help="also list what IS used, and by whom")
    p.set_defaults(func=cmd_usage)

    p = sub.add_parser("link-models", help="make footprints' 3D models files in the library's "
                       ".3dshapes folder, linked through its path variable (not embedded)")
    p.add_argument("library", help="the library folder")
    p.add_argument("--apply", action="store_true", help="write it (undo copy kept)")
    p.add_argument("--on-default-branch", action="store_true",
                   help="allow writing a shared library on its default branch")  # fmt: skip
    p.set_defaults(func=cmd_link_models)

    p = sub.add_parser("libvar", help="define a library's path variable (its manifest's "
                       "'variable') in KiCad's settings")
    p.add_argument("library", help="the library folder")
    p.add_argument("--apply", action="store_true", help="write it (KiCad closed; backup kept)")
    p.set_defaults(func=cmd_libvar)

    p = sub.add_parser("waive", help="a finding judged acceptable, with why: it stays visible "
                       "as a note and no longer counts")  # fmt: skip
    p.add_argument("folder", help="the library or project folder (or its .kicad_pro)")
    p.add_argument("check", help="the check id, as the Issues tab or kcs lib / scan shows it")
    p.add_argument("target", help="the finding's target as shown, or * for every target")
    p.add_argument("note", nargs="?", default="", help="why it is acceptable")
    p.add_argument("--lift", action="store_true", help="take the waiver off again")
    p.add_argument("--apply", action="store_true", help="write it (undo copy kept)")
    p.set_defaults(func=cmd_waive)

    p = sub.add_parser("libfix", help="one-purpose library improvements: footprint types, "
                       "symbols' Footprint fields, stock footprints, field names")  # fmt: skip
    p.add_argument("action", choices=["types", "fpfields", "stockfp", "fieldnames", "text"],
                   help="types: SMD / through-hole on footprints that have none; fpfields: "
                   "Nick:Name on symbols naming a footprint of this library without its "
                   "nickname or under an old one; stockfp: KiCad's stock footprint on symbols "
                   "pointing at an imported copy of it; fieldnames: LCSC Part # / Mouser # / "
                   "Farnell #; text: a passive's value as its Value, and a one-line "
                   "Description, from the standards list and the distributors' "
                   "listings")  # fmt: skip
    p.add_argument("library", help="the library folder")
    p.add_argument("--apply", action="store_true", help="write it (undo copy kept)")
    p.add_argument("--on-default-branch", action="store_true",
                   help="allow writing a shared library on its default branch")  # fmt: skip
    p.set_defaults(func=cmd_libfix)

    p = sub.add_parser("pintypes", help="library symbols with no electrical pin types (imported)")
    p.add_argument("library", help="the library folder")
    p.add_argument("--apply", action="store_true", help="set the types (undo copy kept)")
    p.add_argument("--on-default-branch", action="store_true",
                   help="allow writing a shared library on its default branch")  # fmt: skip
    p.set_defaults(func=cmd_pintypes)

    p = sub.add_parser("source", help="part repositories (git) that are searched like a library")
    p.add_argument("action", choices=["list", "add", "update", "remove"])
    p.add_argument("value", nargs="?", help="add: the git URL - update / remove: the name")
    p.add_argument("--name", help="add: what to call it (default: from the URL)")
    p.set_defaults(func=cmd_source)

    p = sub.add_parser("find", help="search for a part by MPN or keyword, locally and at LCSC")
    p.add_argument("query", nargs="+", help="manufacturer part number, or words")
    p.add_argument("--offline", action="store_true", help="only your and KiCad's libraries")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_find)

    p = sub.add_parser(
        "part", help="add a part to a library: a download (zip / folder / file) or an LCSC number"
    )
    p.add_argument("action", choices=["add"])
    p.add_argument("library", help="library root folder")
    p.add_argument("download", help="the zip, folder or file that was downloaded")
    p.add_argument("--pictures", metavar="DIR", help="draw the 3D placements into DIR")
    p.add_argument("--pick", type=int, default=1, help="the 3D placement to use (default 1)")
    p.add_argument("--apply", action="store_true", help="write the change (default: dry run)")
    p.add_argument("--on-default-branch", action="store_true",
                   help="allow writing to a shared library on its default branch")  # fmt: skip
    p.set_defaults(func=cmd_part)

    p = sub.add_parser("rohs", help="is every part on a board listed as RoHS (asks LCSC)")
    p.add_argument("project", help="project folder or .kicad_pro")
    p.add_argument("--refresh", action="store_true", help="ask again, ignoring kept answers")
    p.add_argument("--md", metavar="FILE", help="also write the report as Markdown")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_rohs)

    p = sub.add_parser("rohs-certificate",
                       help="register a RoHS certificate held for a part no distributor lists")
    p.add_argument("library", help="the library root (with kicad-library.toml)")
    p.add_argument("mpn", help="the maker's part number, as on the symbols")
    p.add_argument("document", help="the certificate (PDF), copied into the library")
    p.add_argument("--manufacturer", help="who issued it")
    p.add_argument("--issued", help="its date")
    p.add_argument("--note", help="anything worth knowing")
    p.add_argument("--apply", action="store_true", help="write it (undo copy kept)")
    p.set_defaults(func=cmd_rohs_certificate)

    p = sub.add_parser("replace", help="put another part in a part's place, proved on a copy")
    p.add_argument("project", help="project folder or .kicad_pro")
    p.add_argument("refs", help="the parts to change, e.g. R5,R6")
    p.add_argument("number", help="the LCSC number of the part to use instead")
    p.add_argument("--value", default="", help="a new value too (a design change: 47R -> 33R)")
    p.add_argument("--apply", action="store_true", help="write it (undo copy kept)")
    p.add_argument("--no-rules", action="store_true", help="skip ERC / DRC (outputs only)")
    p.set_defaults(func=cmd_replace)

    p = sub.add_parser("upgrade", help="rewrite a project's files in the current KiCad format")
    p.add_argument("project", help="project folder or .kicad_pro")
    p.add_argument("--apply", action="store_true", help="write it (undo copy kept)")
    p.set_defaults(func=cmd_upgrade)

    p = sub.add_parser(
        "parts",
        help="every component: symbol, footprint, 3D models - same as the library? - and totals",
    )
    p.add_argument("project", help="project folder or .kicad_pro")
    p.add_argument("ref", nargs="*", help="only these references, in detail")
    p.add_argument("--detail", action="store_true", help="the detail for every component")
    p.add_argument("--json", action="store_true", help="the full records as JSON")
    p.add_argument("--quick", action="store_true",
                   help="skip 'also in' (other libraries, KiCad's footprints)")  # fmt: skip
    p.set_defaults(func=cmd_parts)

    p = sub.add_parser(
        "libview",
        help="a library's parts: symbol, footprint, 3D model together - and who uses them",
    )
    p.add_argument("library", help="the library folder")
    p.add_argument("name", nargs="*", help="only entries whose name contains this")
    p.add_argument("--unused", action="store_true", help="only what no known board uses")
    p.add_argument("--json", action="store_true", help="the entries as JSON")
    p.set_defaults(func=cmd_libview)

    p = sub.add_parser(
        "rename-project",
        help="rename a project - files, folder and the name inside them - and optionally move it",
    )
    p.add_argument("project", help="project folder or .kicad_pro")
    p.add_argument("name", help="the new name")
    p.add_argument("--to", help="move it into this folder (default: where it is)")
    p.add_argument("--files-only", action="store_true", help="leave the folder's name as it is")
    p.add_argument("--apply", action="store_true", help="make it (undo copy kept)")
    p.set_defaults(func=cmd_rename_project)

    p = sub.add_parser(
        "outputs",
        help="fabrication outputs (gerbers, drill, pos, BOM, netlists) recorded before and "
             "after a change, and compared",
    )  # fmt: skip
    p.add_argument("action", choices=["record", "list", "compare", "pin", "unpin", "forget"])
    p.add_argument("project", help="project folder or .kicad_pro")
    p.add_argument("a", nargs="?", help="compare: the earlier recording (default: previous); "
                                       "pin/unpin/forget: which one (default: latest)")  # fmt: skip
    p.add_argument("b", nargs="?", help="compare: the later recording (default: latest)")
    p.add_argument("--label", help="record: a few words to find it by later")
    p.add_argument("--git", metavar="REV", help="record: the project as it was at this commit")
    p.add_argument("--json", action="store_true", help="compare: machine-readable output")
    p.set_defaults(func=cmd_outputs)

    p = sub.add_parser(
        "gerbers",
        help="two sets of fabrication files from different tools (e.g. EasyEDA's and KiCad's) "
             "compared as boards: pads, tracks, holes, outline, paste and mask openings",
    )  # fmt: skip
    p.add_argument("first", help="the reference: a folder or .zip of gerbers and drill files")
    p.add_argument("second", help="the files to prove: a folder or .zip, or a KiCad project / "
                                  "board (its gerbers and drill files are exported first)")  # fmt: skip  # noqa: E501
    p.add_argument("--tolerance", type=float, default=0.005, help="mm (default 0.005)")
    p.set_defaults(func=cmd_gerbers)

    p = sub.add_parser("audit", help="compare a library's pads and pins with an earlier revision")
    p.add_argument("library", help="library root folder")
    p.add_argument("--base", help="git revision to compare with (default: the remote's default)")
    p.add_argument("-v", "--verbose", action="store_true", help="list moved and new parts too")
    p.set_defaults(func=cmd_audit)

    p = sub.add_parser(
        "standards",
        help="the standard-parts list merged from every library, and where a board's parts "
             "stand against it (PLAN-STANDARDS)",
    )  # fmt: skip
    actions = ["list", "check", "fix", "special", "feeders", "candidates", "exempt", "symbols",
               "mark", "redraw"]  # fmt: skip
    p.add_argument("action", nargs="?", default="list", choices=actions)
    p.add_argument("project", nargs="?",
                   help="check / fix / special: a project; symbols / mark: a library")  # fmt: skip
    p.add_argument("rest", nargs="*", help='special: <refs> "<reason>"; feeders: more projects')
    p.add_argument("--all", action="store_true", help="check: also list parts with nothing to say")
    p.add_argument("--apply", action="store_true", help="write the change (undo copy kept)")
    p.add_argument("--no-rules", action="store_true", help="fix: skip ERC / DRC (outputs only)")
    p.add_argument("--lift", action="store_true", help="exempt: take the exemption off again")
    p.add_argument("--outputs-may-change", action="store_true",
                   help="fix: accept a change to the fabrication outputs (a value the board "
                        "showed differently from the schematic)")  # fmt: skip
    p.add_argument("--offline", action="store_true",
                   help="symbols: do not ask LCSC for the makers' names")  # fmt: skip
    p.add_argument("--on-default-branch", action="store_true",
                   help="allow writing a shared library on its default branch")  # fmt: skip
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_standards)

    p = sub.add_parser(
        "sync",
        help="every part on a board from a shared library, no library of the board's own "
             "(PLAN-SYNC)",
    )  # fmt: skip
    p.add_argument("action", nargs="?", default="status",
                   choices=["status", "archive", "record", "adopt"])  # fmt: skip
    p.add_argument("projects", nargs="*",
                   help='status: boards (default: every known board); archive: <project> '
                        '["<reason>"]')  # fmt: skip
    p.add_argument("--lift", action="store_true", help="archive: take it off again")
    p.add_argument("--outputs-may-change", action="store_true",
                   help="adopt: accept a change to the fabrication outputs (a part renamed)")
    p.add_argument("--on-default-branch", action="store_true",
                   help="adopt: allow writing the home library on its shared default branch")
    p.add_argument("--apply", action="store_true", help="write the change (undo copy kept)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("lib", help="scan one library folder")
    p.add_argument("library", help="library root folder")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_lib)

    p = sub.add_parser("config", help="machine-local configuration")
    p.add_argument(
        "action",
        choices=["show", "add-library", "add-root", "add-project", "hide", "set-home"],
    )
    p.add_argument("path", nargs="?", default=".")
    p.add_argument("library", nargs="?", help="set-home: the home library folder")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("settings", help="carry KiCadSanity's settings to another computer")
    p.add_argument("action", choices=["export", "import"])
    p.add_argument("bundle", help="the .zip to write (export) or read (import)")
    p.add_argument("--with-records", action="store_true",
                   help="export: include the recorded fabrication outputs (large)")
    p.add_argument("--to", help="import: the folder that takes the old machine's common folder "
                   "(e.g. D:/work/rdev); default: the same path")
    p.add_argument("--kicad", action="store_true",
                   help="import: also add the KiCad library rows and path variables")
    p.add_argument("--apply", action="store_true", help="import: write it (default: dry run)")
    p.set_defaults(func=cmd_settings)

    p = sub.add_parser("env", help="show the KiCad install, variables and libraries in use")
    p.set_defaults(func=cmd_env)

    p = sub.add_parser("setup", help="first run: the libraries and projects KiCad knows, "
                       "and the KiCad to use; then the setup check")  # fmt: skip
    p.add_argument("--library", action="append", default=[], metavar="DIR",
                   help="a folder holding your libraries (repeatable)")
    p.add_argument("--root", action="append", default=[], metavar="DIR",
                   help="a folder holding your projects (repeatable)")
    p.add_argument("--project", action="append", default=[], metavar="PRO",
                   help="one project outside those folders (repeatable)")
    p.add_argument("--kicad", metavar="DIR",
                   help="the KiCad to use, when several are installed: its folder or KiCad.app")
    p.add_argument("--apply", action="store_true", help="save it (default: show what it would)")
    p.set_defaults(func=cmd_setup)

    p = sub.add_parser("doctor", help="check the KiCad setup: install, path variables, "
                       "library tables, fonts - what makes results differ between computers")
    p.add_argument("--quick", action="store_true",
                   help="skip running kicad-cli and KiCad's Python and listing fonts")
    p.add_argument("-v", "--verbose", action="store_true", help="also list what is fine")
    p.add_argument("--fingerprint", action="store_true",
                   help="print the setup fingerprint and what it covers (compare two computers)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.set_defaults(func=cmd_doctor)

    dev = sub.add_parser("dev", help="development and diagnostic commands")
    dev_sub = dev.add_subparsers(dest="dev_command", required=True)
    p = dev_sub.add_parser("roundtrip", help="check lossless parse/serialise of KiCad files")
    p.add_argument("paths", nargs="+")
    p.set_defaults(func=cmd_roundtrip)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
