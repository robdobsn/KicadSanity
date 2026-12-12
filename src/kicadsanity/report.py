"""Markdown report of an overview scan."""

from __future__ import annotations

from datetime import datetime

_LAMP = {"green": "🟢", "amber": "🟠", "red": "🔴", "grey": "⚪"}
_SOURCE_ORDER = ("library", "stock", "embedded", "local", "external", "missing", "none")


def _pct(value: int | None) -> str:
    return "–" if value is None else f"{value}%"


def _sources(counts: dict[str, int]) -> str:
    return ", ".join(f"{k} {counts[k]}" for k in _SOURCE_ORDER if counts.get(k)) or "–"


def _severities(summary: dict) -> str:
    s = summary.get("by_severity", {})
    return f"{s.get('error', 0)} / {s.get('warning', 0)} / {s.get('info', 0)}"


def _issue_table(issues: list[dict], limit: int = 6) -> list[str]:
    groups: dict[str, list[dict]] = {}
    for issue in issues:
        groups.setdefault(issue["check"], []).append(issue)
    if not groups:
        return ["No issues.", ""]
    lines = ["| Check | Severity | Count | Finding | Affected | Fix |", "|---|---|---|---|---|---|"]
    for check, group in sorted(groups.items()):
        first = group[0]
        targets = ", ".join(i["target"] for i in group[:limit]) + (
            " …" if len(group) > limit else ""
        )
        message = first["message"].replace("|", "\\|")
        lines.append(
            f"| {check} | {first['severity']} | {len(group)} | {message} | "
            f"{targets.replace('|', chr(92) + '|')} | {', '.join(first['fixers']) or '–'} |"
        )
    return lines + [""]


def markdown(data: dict) -> str:
    out = [
        "# KiCadSanity report",
        "",
        f"Generated {datetime.now():%Y-%m-%d %H:%M} · KiCad {data['kicad']['version']}",
        "",
        "## Libraries",
        "",
        "| Library | Git | Registered | Symbols | Footprints | Symbols with footprint | "
        "Footprints with 3D | Issues (E / W / I) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for lib in data["libraries"]:
        if not lib["present"]:
            out.append(
                f"| {lib['library']} | – | – | – | – | – | – | **folder missing or empty** |"
            )
            continue
        c, comp, git = lib["counts"], lib["completeness"], lib["git"]
        out.append(
            f"| {lib['library']} | {_LAMP[git['lamp']]} {git['summary']} | "
            f"{c['registered']}/{c['sub_libraries']} | {c['symbols']} | {c['footprints']} | "
            f"{_pct(comp['symbols_pct'])} | {_pct(comp['footprints_pct'])} | "
            f"{_severities(lib['summary'])} |"
        )
    out += [
        "",
        "## Projects",
        "",
        "| Project | Git | Parts | Symbols | Footprints | 3D models | ERC | DRC (parity) | "
        "Issues (E / W / I) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for p in data["projects"]:
        if "error" in p:
            out.append(f"| {p['project']} | – | – | – | – | – | – | – | **{p['error']}** |")
            continue
        git = f"{_LAMP[p['git']['lamp']]} {p['git']['summary']}"
        if p["needs_upgrade"]:
            out.append(
                f"| {p['project']} | {git} | – | – | – | – | – | – | **needs KiCad upgrade** |"
            )
            continue
        erc = str(p["erc"]["total"]) if "erc" in p and p["erc"]["ok"] else "–"
        drc = (
            f"{p['drc']['total']} ({p['drc']['parity_total']})"
            if "drc" in p and p["drc"]["ok"]
            else "–"
        )
        s = p["sources"]
        out.append(
            f"| {p['project']} | {git} | {p['part_count']} | {_sources(s.get('symbols', {}))} | "
            f"{_sources(s.get('footprints', {}))} | {_sources(s.get('models', {}))} | {erc} | "
            f"{drc} | {_severities(p['summary'])} |"
        )
    out.append("")

    if data.get("cross_library_issues"):
        out += ["## Across libraries", ""] + _issue_table(data["cross_library_issues"])
    for lib in data["libraries"]:
        if lib["present"]:
            out += [f"## Library: {lib['library']}", "", f"`{lib['path']}`", ""]
            out += ["| Sub-library | Kind | Items | KiCad nickname |", "|---|---|---|---|"]
            for sub in lib["sub_libraries"]:
                nick = ", ".join(sub["nicknames"]) or "**not registered**"
                out.append(f"| {sub['name']} | {sub['kind']} | {sub['items']} | {nick} |")
            out += [""] + _issue_table(lib["issues"])
    for p in data["projects"]:
        if "error" not in p and not p["needs_upgrade"]:
            out += [f"## Project: {p['project']}", "", f"`{p['path']}`", ""]
            out += _issue_table(p["issues"])
    return "\n".join(out)
