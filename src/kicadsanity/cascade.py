"""Changes tried on a copy first, and what they cause fixed along with them.

A planned change can bring findings of its own: F-ATTR left the four wire pads of the mic
board (sound-mic, since removed) out of the BOM, as their library copy is, while their
symbols put them in - and the scan after the change said 'P-LINK-14: 0 before, 4 now' (the user,
2026-10-19: "try each change first and assess the problems caused, then see if the resulting
problem can also be fixed and offer to make both the change and the later fix(es)").

So a plan is made on a copy of the project before it is shown: the copy is scanned, the
changes written to it, the copy scanned again. A finding the changes brought that a fixer can
settle gets that fix planned on the copy as well (a FOLLOW-UP), and the copy scanned again -
a few rounds at most. What comes back is ONE plan: the change and its follow-ups, each file
from as it is now to as it would end, and the new findings nothing here can settle
(``plan.consequences``), named before anything is written.

Files outside the project (a library's footprint) are written by the plan as usual, but the
copy sees the libraries as they are now; ``plan.cascade['outside']`` names them.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path

from . import fixes
from .fixes import Action, FixPlan

ROUNDS = 3
# a new finding of this check, after a change: the fixer that settles it, as follow-up. The
# change set the board's side on purpose, so the symbol follows (the board's flags and the
# symbol's: P-LINK-14)
FOLLOW_UPS = {"P-LINK-14": "F-SYMFLAGS"}
# never as follow-up: slow (KiCad on a copy, downloads) or a decision of their own
NOT_AS_FOLLOW_UP = {"F-SWAP", "F-REFRESH", "F-MODEL-FETCH", "F-GITIGNORE"}
# findings that follow ANY change (or only what a preview learned): not the change's doing
IGNORED = fixes.FOLLOWS_ANY_CHANGE | fixes.LEARNED_BY_PREVIEW


def _scan(pro: Path, env) -> dict:
    from .scan import scan_project

    return scan_project(pro, env, rules=False, detail=False)


def _inside(path: Path, folder: Path) -> Path | None:
    try:
        return Path(path).resolve().relative_to(folder.resolve())
    except ValueError:
        return None


def _write(plan: FixPlan, real_dir: Path, copy_dir: Path) -> list[str]:
    """``plan`` written to the copy; the names of files outside the project (not written)."""
    outside = []
    for path, (_before, after) in plan.edits.items():
        rel = _inside(path, real_dir) or _inside(path, copy_dir)
        if rel is None:
            outside.append(Path(path).name)
            continue
        target = copy_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="") as f:
            f.write(after)
    for path in plan.deletes:
        rel = _inside(path, real_dir) or _inside(path, copy_dir)
        if rel is None:
            outside.append(Path(path).name)
        else:
            (copy_dir / rel).unlink(missing_ok=True)
    return outside


def _follow_up_fixers(found: list[dict], allowed) -> dict[str, set[str]]:
    """fixer -> the parts it is to settle, for the new findings ``found``."""
    out: dict[str, set[str]] = {}
    for issue in found:
        named = [FOLLOW_UPS[issue["check"]]] if issue["check"] in FOLLOW_UPS else []
        for fixer in named + list(issue.get("fixers") or []):
            if fixer in NOT_AS_FOLLOW_UP or fixer not in fixes.ALL_FIXERS:
                continue
            if allowed is not None and fixer not in allowed:
                continue
            out.setdefault(fixer, set()).update(fixes.finding_parts(issue.get("target", "")))
            break
    return out


def plan(pro: Path, env, fixers: list[str] | None = None, *, follow_ups=None, scan=None,
         **kwargs) -> FixPlan:  # fmt: skip
    """``fixes.plan_project``, tried on a copy, with the follow-ups its changes need.

    ``follow_ups``: the fixers that may make a follow-up (None: any) - the dashboard passes
    the ticked ones, so unticking one leaves its finding to be named instead.
    ``scan``: how a project is scanned (tests)."""
    scan = scan or _scan
    main = fixes.plan_project(pro, env, fixers, **kwargs)
    if main.empty:
        return main
    from .project import read_project

    real = read_project(pro)
    allowed = None if follow_ups is None else set(follow_ups)
    with tempfile.TemporaryDirectory(prefix="kcs-try-") as tmp:
        copy_dir = Path(tmp) / real.dir.name
        shutil.copytree(real.dir, copy_dir, ignore=_skip)
        copy_pro = copy_dir / real.pro.name
        before = scan(copy_pro, env)
        outside = _write(main, real.dir, copy_dir)
        after = scan(copy_pro, env)
        settled: set[tuple[str, str]] = set()  # (fixer, part) already tried
        too_wide: dict[str, tuple[list[str], int]] = {}  # fixer -> (its parts, others it changes)
        rounds = 0
        for attempt in range(1, ROUNDS + 1):
            rounds = attempt
            found = [i for i in fixes.new_findings(before, after) if i["check"] not in IGNORED]
            wanted = {f: refs - {r for (g, r) in settled if g == f}
                      for f, refs in _follow_up_fixers(found, allowed).items()}  # fmt: skip
            wanted = {f: refs for f, refs in wanted.items() if refs}
            if not wanted:
                break
            settled |= {(f, r) for f, refs in wanted.items() for r in refs}
            caused = {part: i for i in found for part in fixes.finding_parts(i["target"])}
            took = False
            for fixer, refs in wanted.items():  # one at a time: each is judged by its reach
                extra = {"symbol_flags_for": refs} if fixer == "F-SYMFLAGS" else {}
                more = fixes.plan_project(copy_pro, env, [fixer], **extra)
                if more.empty:
                    continue
                touched = {p for a in more.actions for p in fixes.finding_parts(a.target)}
                if not touched <= refs:  # it would change parts the change never touched
                    too_wide[fixer] = (sorted(refs), len(touched - refs))
                    continue
                for action in more.actions:
                    why = next((caused[p] for p in fixes.finding_parts(action.target)
                                if p in caused), None)  # fmt: skip
                    because = (f"{why['check']}: {why['message']}" if why else
                               "a finding the other changes brought")  # fmt: skip
                    main.followups.append((action, because))
                _merge(main, more, real.dir, copy_dir)
                outside += _write(more, real.dir, copy_dir)
                took = True
            if not took:
                break
            after = scan(copy_pro, env)
        main.consequences = [i for i in fixes.new_findings(before, after)
                             if i["check"] not in IGNORED]  # fmt: skip
        main.cascade = {"rounds": rounds, "outside": sorted(set(outside)),
                        "followups": len(main.followups), "too_wide": too_wide}  # fmt: skip
    return main


def _skip(folder, names):
    from .proof import SKIP

    return SKIP(folder, names)


def _merge(main: FixPlan, more: FixPlan, real_dir: Path, copy_dir: Path) -> None:
    """The follow-up plan's edits (made on the copy) folded into ``main``: each real file goes
    from as it is now to as the follow-up leaves it."""
    for path, (before, after) in more.edits.items():
        rel = _inside(path, copy_dir)
        if rel is None:  # a library file: the follow-up read it as it is now
            if path in main.edits:
                main.skipped.append(Action(
                    "cascade", Path(path).name,
                    "a follow-up would change this library file too, after the change itself "
                    "does: make the change first, then work the follow-up out again"))  # fmt: skip
                continue
            main.edits[path] = (before, after)
            continue
        target = real_dir / rel
        was = next((b for p, (b, _a) in main.edits.items()
                    if Path(p).resolve() == target.resolve()), None)  # fmt: skip
        if was is None:
            try:
                with open(target, encoding="utf-8", newline="") as f:
                    was = f.read()
            except OSError:
                was = ""  # a file the follow-up creates
        main.edits = {p: e for p, e in main.edits.items() if Path(p).resolve() != target.resolve()}
        main.edits[target] = (was, after)
    for path in more.deletes:
        rel = _inside(path, copy_dir)
        main.deletes.append(real_dir / rel if rel is not None else path)
    main.actions += more.actions
    main.skipped += more.skipped


def lines(plan: FixPlan) -> tuple[list[str], list[str]]:
    """(the follow-ups and why each is needed, the new findings nothing here settles) - in
    plain words, for the dashboard and the command line alike."""
    alike: dict[tuple[str, str], list[str]] = {}
    for a, because in plan.followups:
        because = re.sub(r"\s*\(on the board: [^)]*\)", "", because)
        alike.setdefault((a.description, because), []).append(a.target)
    follow = [f"{', '.join(sorted(refs))}: {what} - needed because the other changes bring "
              f"{because}" for (what, because), refs in alike.items()]  # fmt: skip
    left = []
    by_check: dict[str, list[dict]] = {}
    for issue in plan.consequences:
        by_check.setdefault(issue["check"], []).append(issue)
    for check, found in by_check.items():
        left.append(f"{len(found)} new {check} finding(s) - {fixes.describe_findings(found)}")
    for fixer, (refs, others) in ((plan.cascade or {}).get("too_wide") or {}).items():
        left.append(f"{fixer} would settle {', '.join(refs[:6])}, but it would change "
                    f"{others} other part(s) as well - not made with this change; make it on "
                    "its own if it is wanted")  # fmt: skip
    return follow, left


def tried_line(plan: FixPlan) -> str:
    """One line on how the plan was tried, or '' when it was not."""
    if plan.cascade is None:
        return ""
    quiet = not plan.followups and not plan.consequences
    text = "Tried on a copy of the project first: " + (
        "nothing new comes of these changes." if quiet else
        f"{len(plan.followups)} follow-up change(s) needed, "
        f"{len(plan.consequences)} new finding(s) nothing here can settle.")  # fmt: skip
    if plan.cascade.get("outside"):
        text += (" Files outside the project (" + ", ".join(plan.cascade["outside"][:3])
                 + ") are changed too; the copy saw the libraries as they are now.")  # fmt: skip
    return text
