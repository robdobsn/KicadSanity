"""Project checks (read-only). Ids and meanings: devdocs/CHECKS-AND-FIXES.md."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field

from . import classify, fieldnames, holesym, partfields
from .classify import ProjectSources
from .project import Project, duplicate_groups

ERROR, WARNING, INFO = "error", "warning", "info"

_IMPORT_HELPER_LAYERS = {"User.3", "User.4"}  # EasyEDA ComponentShapeLayer / LeadShapeLayer


@dataclass
class Issue:
    check: str
    severity: str
    target: str  # reference designator, symbol name, file ...
    message: str
    fixers: list[str] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


def _part_number(fields: dict[str, str]) -> str:
    """The maker's number if there is one, else the distributor's (see ``partfields``)."""
    return partfields.mpn(fields) or partfields.lcsc(fields)


def flags_disagree(attrs: list[str], s) -> bool:
    """The flags KiCad's schematic parity compares, symbol against footprint."""
    return (
        s.in_bom == ("exclude_from_bom" in attrs)
        or getattr(s, "in_pos", True) == ("exclude_from_pos_files" in attrs)
        or s.dnp != ("dnp" in attrs)
    )


def check_project(project: Project, sources: ProjectSources) -> list[Issue]:
    issues: list[Issue] = []
    add = issues.append
    sch, board = project.schematic, project.board

    if project.needs_upgrade:
        return [
            Issue(
                "P-VER-01",
                WARNING,
                project.name,
                "pre-KiCad-10 file format: not analysed until upgraded by KiCad",
                ["F-UPGRADE"],
            )
        ]

    parts = [s for s in sch.symbols if not s.is_power and s.on_board] if sch else []
    footprints = board.footprints if board else []
    symbol_by_uuid = {s.uuid: s for s in parts}
    parts_by_ref: dict[str, list] = defaultdict(list)
    for s in parts:
        parts_by_ref[s.ref].append(s)
    fp_refs = Counter(fp.ref for fp in footprints)

    # -- linking -----------------------------------------------------------------------
    for fp in footprints:
        linked = fp.path and fp.path.rsplit("/", 1)[-1] in symbol_by_uuid
        if linked:
            continue
        if fp.ref in parts_by_ref:
            add(
                Issue(
                    "P-LINK-01",
                    ERROR,
                    fp.ref,
                    "board footprint is not linked to its schematic symbol"
                    + (" (stale path)" if fp.path else " (no path)"),
                    ["F-LINK"],
                    {"fpid": fp.fpid, "path": fp.path},
                )
            )
        elif not fp.board_only:
            add(
                Issue(
                    "P-LINK-04",
                    ERROR,
                    fp.ref,
                    "footprint has no schematic symbol and is not marked 'not in schematic'; "
                    "Update PCB from Schematic would delete it",
                    ["F-BOARDONLY"],
                    {"fpid": fp.fpid},
                )
            )
        if fp.ref not in parts_by_ref and sch and holesym.is_mounting_hole(fp):
            plated = any(p.kind == "thru_hole" for p in fp.pads)
            add(
                Issue(
                    "P-LINK-09",
                    INFO,
                    fp.ref,
                    "mounting hole is on the board only: the schematic does not show it"
                    + (", and nothing says what its plated copper is connected to" * plated),
                    ["F-HOLESYM"],
                )
            )
    seen_refs: set[str] = set()
    for s in parts:
        if s.ref in seen_refs:
            continue  # multi-unit symbols share one reference
        seen_refs.add(s.ref)
        fp = next((f for f in footprints if f.ref == s.ref), None)
        if fp is None:  # linked by uuid, but called something else on the board (TP1 / LPN)
            fp = next((f for f in footprints if f.path and f.path.rsplit("/", 1)[-1] == s.uuid),
                      None)  # fmt: skip
            if fp is not None:
                add(
                    Issue(
                        "P-LINK-13",
                        WARNING,
                        s.ref,
                        f"the board calls this part '{fp.ref}': the footprint is linked to the "
                        "symbol, and KiCad's Update PCB from Schematic renames it",
                    )
                )
        if not s.footprint:
            add(
                Issue(
                    "P-LINK-02",
                    ERROR,
                    s.ref,
                    "symbol has no footprint assigned",
                    ["F-FPFIELD"],
                    {"board_fpid": fp.fpid if fp else None},
                )
            )
        elif fp is not None and s.footprint != fp.fpid:
            add(
                Issue(
                    "P-LINK-03",
                    WARNING,
                    s.ref,
                    f"symbol footprint '{s.footprint}' differs from board footprint '{fp.fpid}': "
                    "KiCad's Update PCB from Schematic would put the symbol's on the board, "
                    "with no copper check",
                    ["F-HOLESYM"] if holesym.is_mounting_hole(fp) else ["F-FPFIELD", "F-SWAP"],
                )
            )
        if board is not None and fp is None:
            add(Issue("P-LINK-05", ERROR, s.ref, "symbol has no footprint on the board"))
        if fp is not None and fp.board_only and flags_disagree(fp.attrs, s):
            # KiCad compares BOM, position-file and DNP flags, not 'not in schematic' itself:
            # its own MouseBite symbol sits on a board-only Panelization footprint, and the
            # schematic parity is clean (photogate B1/B2, 2026-10-17)
            hole = holesym.is_mounting_hole(fp)
            add(
                Issue(
                    "P-LINK-10",
                    WARNING,
                    s.ref,
                    "footprint is marked 'not in schematic' although it has a symbol, and its "
                    "BOM / position-file / DNP flags differ from the symbol's: KiCad reports "
                    "its attributes as not matching",
                    ["F-HOLESYM"] * hole,
                )
            )
        if (
            fp is not None
            and not fp.board_only
            and not holesym.is_mounting_hole(fp)  # P-LINK-12's
            and flags_disagree(fp.attrs, s)
        ):
            # KiCad's schematic parity does not report these, but Update PCB from Schematic
            # sets the board's flags to the symbol's: thermocouple's test points were
            # out of the placement file on the board and in it by their symbols, so the update
            # would have asked the assembler to place six bare pads (2026-10-19)
            words = []
            if s.in_bom == ("exclude_from_bom" in fp.attrs):
                words.append("in the BOM" if s.in_bom else "out of the BOM")
            if getattr(s, "in_pos", True) == ("exclude_from_pos_files" in fp.attrs):
                words.append("in the position files" if s.in_pos else "out of the position files")
            if s.dnp != ("dnp" in fp.attrs):
                words.append("do-not-populate" if s.dnp else "populated")
            add(
                Issue(
                    "P-LINK-14",
                    WARNING,
                    s.ref,
                    "the symbol and the board disagree: the symbol says "
                    + ", ".join(words) + f" (on the board: {', '.join(fp.attrs) or 'no attributes'})"  # noqa: E501
                    " - Update PCB from Schematic will make the board follow the symbol; set "
                    "the side that is wrong",
                    [],
                    {"symbol": {"in_bom": s.in_bom, "in_pos": getattr(s, "in_pos", True),
                                "dnp": s.dnp}, "board": list(fp.attrs)},
                )
            )
        if (
            fp is not None
            and holesym.is_mounting_hole(fp)
            and not fp.board_only
            and holesym.flags_differ(fp.attrs, s.in_bom, s.dnp, getattr(s, "in_pos", False))
        ):
            add(
                Issue(
                    "P-LINK-12",
                    WARNING,
                    s.ref,
                    "mounting hole is not kept out of the BOM and the position files, or is "
                    "marked 'do not populate' (on the board: "
                    f"{', '.join(fp.attrs) or 'no attributes'}) - KiCad reports symbol and "
                    "footprint attributes as not matching",
                    ["F-HOLESYM"],
                )
            )
        if fp is not None and holesym.is_mounting_hole(fp) and not s.pins:
            if any(p.number for p in fp.pads):
                add(
                    Issue(
                        "P-LINK-11",
                        WARNING,
                        s.ref,
                        f"mounting-hole symbol '{s.lib_id}' has no pin, but the footprint has "
                        "a plated pad: nothing can be connected to it, and Update PCB from "
                        "Schematic warns 'no pin 1 in symbol'",
                        ["F-HOLESYM"],
                    )
                )
        if fp is not None and s.pins:
            pad_numbers = {p.number for p in fp.pads}
            missing = sorted(set(s.pins) - pad_numbers)
            if missing:
                add(
                    Issue(
                        "P-LINK-08",
                        ERROR,
                        s.ref,
                        f"symbol pins with no matching footprint pad: {', '.join(missing)}",
                        ["F-SWAP"],
                    )
                )
    for ref, n in fp_refs.items():
        if n > 1 and ref:
            add(Issue("P-LINK-06", WARNING, ref, f"reference used by {n} footprints on the board"))

    # -- symbols -----------------------------------------------------------------------
    for use, src in sources.symbols.values():
        if use.is_power or use.ref in ("",):
            continue
        if not use.nickname:
            add(
                Issue(
                    "P-SYM-01",
                    WARNING,
                    use.ref,
                    f"symbol '{use.name}' is embedded only (no library)",
                    ["F-RELINK-SYM", "F-PROMOTE", "F-SWAP"],
                )
            )
        elif src.kind == classify.LOCAL:
            add(Issue("P-SYM-02", WARNING, use.ref, src.detail, ["F-REGISTER", "F-RELINK-SYM"]))
        elif src.kind == classify.MISSING:
            add(Issue("P-SYM-03", WARNING, use.ref, src.detail, ["F-RELINK-SYM", "F-PROMOTE"]))
    if sch:
        # part number fields under other names than the standard ones (fieldnames.STANDARD)
        renames: dict[str, list[str]] = {}
        clashes: dict[str, list[str]] = {}
        for s in sch.symbols:
            if s.is_power or not s.ref or s.ref.startswith("#"):
                continue
            ops = fieldnames.plan(s.fields)
            if not ops.empty:
                renames.setdefault(fieldnames.issue_text(ops), []).append(s.ref)
            for c in ops.conflicts:
                clashes.setdefault(c, []).append(s.ref)
        for text, refs in renames.items():
            add(Issue("P-FIELD-01", WARNING, ", ".join(sorted(set(refs))), text,
                      ["F-FIELDNAMES"]))  # fmt: skip
        for text, refs in clashes.items():
            add(Issue("P-FIELD-02", WARNING, ", ".join(sorted(set(refs))),
                      f"two part number fields disagree: {text}"))  # fmt: skip
        blanks = {s.ref: len(fieldnames.blank_fields(s.fields)) for s in sch.symbols
                  if s.ref and not s.ref.startswith("#")}  # fmt: skip
        blanks = {r: n for r, n in blanks.items() if n}
        if blanks:
            add(Issue("P-FIELD-03", WARNING, ", ".join(sorted(blanks)),
                      f"{sum(blanks.values())} empty fields named Field1, Field2 ... (up to "
                      f"{max(blanks.values())} on one part): KiCad's names for fields nobody "
                      "named - they bloat the files, and KiCad's schematic parity reports any "
                      "a footprint lacks", ["F-BLANKFIELDS"]))  # fmt: skip
    if sch:
        users: dict[str, list[str]] = {}
        for s in sch.symbols:
            if s.ref and not s.ref.startswith("#"):
                users.setdefault(s.lib_id, []).append(s.ref)
        # KiCad's own symbols are typed as KiCad means them: MountingHole_Pad's pin is an
        # input, and a passive copy would only differ from the library (sound-main,
        # 2026-11-13: H1-H4 were offered a retyping that ERC never asked for)
        stock = {u.lib_id for u, src in sources.symbols.values() if src.kind == "stock"}
        seen: set[str] = set(stock)
        for sheet, wrong in sch.untyped.items():
            for name, what in wrong.items():
                if what and name not in seen:
                    seen.add(name)
                    add(
                        Issue(
                            "P-SYM-06",
                            WARNING,
                            ", ".join(sorted(users.get(name, [name]))),
                            f"symbol {name}: {what} - ERC cannot check its connections and "
                            "warns about every one of them",
                            ["F-PINTYPES"],
                            {"symbol": name, "sheet": sheet.name},
                        )
                    )
        if sch.power_nets and not sch.has_power_source:
            add(
                Issue(
                    "P-ERC-02",
                    WARNING,
                    ", ".join(sch.power_nets),
                    "power nets with nothing ERC counts as their source (a power-output pin or "
                    "a PWR_FLAG): ERC reports 'Input Power pin not driven'",
                    ["F-PWRFLAG"],
                    {"nets": sch.power_nets},
                )
            )
        for sheet, prints in sch.fingerprints.items():
            for names in duplicate_groups(prints):
                if len(names) > 1:
                    keep, *extra = names
                    for name in extra:
                        add(
                            Issue(
                                "P-SYM-05",
                                INFO,
                                name,
                                f"embedded symbol is a duplicate of '{keep}'",
                                ["F-DEDUPE"],
                                {"sheet": sheet.name, "keep": keep},
                            )
                        )

    # -- footprints --------------------------------------------------------------------
    for fp, src in sources.footprints.values():
        # board-only items (mounting pads, logos) have no symbol: nothing asks for their library
        if src.kind in (classify.LOCAL, classify.MISSING) and not fp.board_only:
            message = src.detail if fp.nickname else f"footprint '{fp.name}' has no library"
            add(Issue("P-FP-01", WARNING, fp.ref, message, ["F-PROMOTE", "F-SWAP", "F-RELINK-FP"]))
        kinds = {"smd", "through_hole"} & set(fp.attrs)
        # the type only matters for position files and the BOM: a footprint kept out of both
        # (KiCad's own mounting holes are) needs none
        unlisted = {"exclude_from_pos_files", "exclude_from_bom"} <= set(fp.attrs)
        unlisted = unlisted or holesym.is_mounting_hole(fp)  # never a placed part, whatever
        if fp.pads and not kinds and not fp.board_only and not unlisted:
            add(
                Issue(
                    "P-FP-03",
                    WARNING,
                    fp.ref,
                    "footprint type (SMD / through-hole) not set; affects position files and BOM",
                    ["F-ATTR"],
                )
            )
        disabled = [p.number for p in fp.pads if p.kind == "smd" and p.paste_disabled]
        if disabled:
            add(
                Issue(
                    "P-FP-04",
                    WARNING,
                    fp.ref,
                    "solder paste disabled by a large negative margin on pad(s) "
                    + ", ".join(disabled),
                    ["F-SWAP", "F-PASTE"],
                    {"pads": disabled},
                )
            )
        tech_zones = [z for z in fp.zone_layers if z.endswith((".Paste", ".Mask"))]
        if tech_zones:
            add(
                Issue(
                    "P-FP-05",
                    WARNING,
                    fp.ref,
                    f"zone(s) on {', '.join(sorted(set(tech_zones)))} inside the footprint",
                    ["F-SWAP", "F-PASTE"],
                )
            )
        if fp.courtyard_problem:
            add(
                Issue(
                    "P-FP-13",
                    WARNING,
                    fp.ref,
                    f"{fp.courtyard_problem}: KiCad's 'courtyards overlap' is wrong for this "
                    "part - false alarms against parts on the other side, silence about "
                    "real collisions",
                    ["F-SWAP", "F-COURTYARD"],
                )
            )
        smd_paste = [p for p in fp.pads if p.kind == "smd" and p.has_paste]
        if len(fp.pads) == 1 and smd_paste:
            add(Issue("P-FP-06", WARNING, fp.ref, "single bare pad has solder paste", ["F-SWAP"]))
        helpers = sorted(_IMPORT_HELPER_LAYERS & set(fp.graphic_layers))
        if helpers:
            add(
                Issue(
                    "P-FP-08",
                    INFO,
                    fp.ref,
                    f"importer helper graphics on {', '.join(helpers)}",
                    ["F-SWAP"],
                )
            )

        # -- 3D models -----------------------------------------------------------------
        # (GUIDELINES section 2: a model is a file in the footprint's library, linked through
        # the library's path variable - never embedded, never a path to one computer's folder)
        recoverable = bool(fp.fields.get("JLC_3DModel") or fp.fields.get("LCSC"))
        for model in sources.models.get(fp.uuid, []):
            if model.kind == classify.MISSING:
                add(
                    Issue(
                        "P-3D-01",
                        WARNING,
                        fp.ref,
                        f"3D model not found: {model.detail}",
                        ["F-MODEL-FETCH"] * recoverable + ["F-REFRESH", "F-SWAP"],
                        {"jlc_3d_model": fp.fields.get("JLC_3DModel")},
                    )
                )
            elif model.kind == classify.EXTERNAL:
                add(
                    Issue(
                        "P-3D-03",
                        WARNING,
                        fp.ref,
                        "3D model is reached by a path that works on this computer only, not "
                        f"through a library's path variable: {model.detail}",
                        ["F-REFRESH"],
                    )
                )
            elif model.kind == classify.EMBEDDED:
                add(
                    Issue(
                        "P-3D-09",
                        WARNING,
                        fp.ref,
                        f"3D model is embedded in the board: {model.detail} - the board file "
                        "carries the model's data, which makes it big and slow to save; link "
                        "the library's file instead",
                        ["F-REFRESH"],
                    )
                )
            elif model.kind == classify.NONE:  # (parts that need no model are EXEMPT, not NONE)
                add(
                    Issue(
                        "P-3D-02",
                        WARNING,
                        fp.ref,
                        "footprint has no 3D model",
                        ["F-MODEL-FETCH"] * recoverable + ["F-REFRESH"],
                    )
                )
    if board is not None and board.unused_models:
        add(
            Issue(
                "P-3D-10",
                WARNING,
                board.file.name,
                f"{len(board.unused_models)} embedded 3D model(s) still in the board that no "
                "footprint uses (" + ", ".join(board.unused_models[:4])
                + (" ..." if len(board.unused_models) > 4 else "") + "): KiCad keeps them and "
                "saves them again every time",
                ["F-EMBED-PRUNE"],
                {"models": board.unused_models},
            )
        )

    # -- the same part on different footprints ---------------------------------------------
    by_part: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for fp in footprints:
        # the schematic is where part numbers live; a freshly imported board has none yet
        holders = [s.fields for s in parts_by_ref.get(fp.ref, [])] + [fp.fields]
        part = next((_part_number(f) for f in holders if _part_number(f)), "")
        if part:
            by_part[part][fp.fpid].append(fp.ref)
    for part, by_fpid in sorted(by_part.items()):
        if len(by_fpid) > 1:
            detail = "; ".join(
                f"{fpid}: {', '.join(refs)}" for fpid, refs in sorted(by_fpid.items())
            )
            add(
                Issue(
                    "P-FP-09",
                    WARNING,
                    ", ".join(sorted(r for refs in by_fpid.values() for r in refs)),
                    f"the same part ({part}) is on different footprints - {detail}. Usually a "
                    "swap to the stock footprint that KiCad's DRC refused for some of them",
                    ["F-SWAP"],
                    {
                        # a person decides this one; the key changes when the situation does
                        "decision": f"P-FP-09|{part}|{'|'.join(sorted(by_fpid))}",
                        "part": part,
                        "footprints": {k: sorted(v) for k, v in sorted(by_fpid.items())},
                        # the footprints among them that are KiCad's own: the ones to aim for
                        "standard": sorted(
                            {
                                fp.fpid
                                for fp, src in sources.footprints.values()
                                if src.kind == classify.STOCK and fp.fpid in by_fpid
                            }
                        ),  # fmt: skip
                    },
                )
            )
    return issues


def summarise(issues: list[Issue]) -> dict[str, dict[str, int]]:
    """Counts by check and by severity. A waived finding (``waivers``) is counted as
    ``waived``, not under its severity: it is explained, so it is not open."""
    by_check = Counter(i.check for i in issues)
    by_severity = Counter(i.severity for i in issues if not i.evidence.get("waived"))
    waived = sum(1 for i in issues if i.evidence.get("waived"))
    if waived:
        by_severity["waived"] = waived
    return {"by_check": dict(sorted(by_check.items())), "by_severity": dict(by_severity)}
