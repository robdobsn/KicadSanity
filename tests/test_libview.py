"""A library's parts as entries: symbol + footprint + 3D model, and who uses them
(PLAN-LIBVIEW §3)."""
# ruff: noqa: E501

from pathlib import Path

from kicadsanity import libview
from kicadsanity.catalogue import Catalogue, Entity, Use


def _sym(root, name, footprint, extends=""):
    return Entity("symbol", name, str(root), "Lib.kicad_symdir",
                  f"{root}/Lib.kicad_symdir/{name}.kicad_sym", footprint=footprint,
                  extends=extends, nicknames=["Lib"])  # fmt: skip


def _fp(root, name, models=(), sub="Lib.pretty", nicks=("Lib",)):
    return Entity("footprint", name, str(root), sub, f"{root}/{sub}/{name}.kicad_mod",
                  models=list(models), nicknames=list(nicks))  # fmt: skip


def test_parts_footprints_on_their_own_and_loose_models(tmp_path, monkeypatch):
    monkeypatch.setattr(libview, "_props", lambda e: {"Value": e.name, "LCSC Part #": "C25804"})
    root = tmp_path / "Lib"
    cat = Catalogue(
        entities=[
            _sym(root, "R1K", "Lib:R0603"), _sym(root, "R10K", "Lib:R0603"),  # one footprint
            _sym(root, "LED", "Old_Opto:LED_4492"),  # a nickname KiCad no longer knows
            _sym(root, "RES_V2", "", extends="R1K"),
            _fp(root, "R0603", ["kicad-embed://R0603.step"]),
            _fp(root, "LED_4492"),
            _fp(root, "LEFT_BEHIND"),
            Entity("model", "loose.step", str(root), "3D", f"{root}/3D/loose.step"),
            Entity("model", "R0603.step", str(root), "3D", f"{root}/3D/R0603.step"),
        ],
        uses=[Use("symbol", "p", "Board", "s", "R1", "Lib:R1K", entity=f"symbol|{root}/Lib.kicad_symdir/R1K.kicad_sym|R1K")],
        projects=["p"],
    )  # fmt: skip
    class Env:  # KiCad's list: 'Lib' only - 'Old_Opto' is gone
        def global_tables(self):
            return type("T", (), {"footprints": {"Lib": None}})()

    found = {e.name: e for e in libview.entries(cat, root, Env())}
    r1k = found["R1K"]
    assert (r1k.kind, Path(r1k.footprint_file).name) == ("part", "R0603.kicad_mod")
    assert r1k.shared_with == ["R10K"] and r1k.models == ["kicad-embed://R0603.step"]
    assert r1k.symbol_users == "Board (R1)" and r1k.used and r1k.derived_by == ["RES_V2"]
    assert r1k.part_numbers == {"LCSC Part #": "C25804"}
    assert not found["R10K"].used  # the same footprint, but no board uses this symbol
    led = found["LED"]
    assert led.footprint and "KiCad knows no library 'Old_Opto'" in led.footprint_note
    assert found["RES_V2"].derives_from == "R1K" and found["RES_V2"].footprint_note
    assert found["LEFT_BEHIND"].kind == "footprint"  # no symbol names it
    assert "R0603" not in [e.name for e in found.values() if e.kind == "footprint"]
    assert found["loose.step"].kind == "model"  # no footprint refers to it
    assert "R0603.step" not in found  # embedded in R0603 by that name: not loose


def test_removing_chosen_parts_and_what_stays(tmp_path, monkeypatch):
    """PLAN-LIBVIEW §6: a shared footprint stays, a used part stays unless asked, a footprint
    only the chosen symbol names goes with it - and undo puts every file back."""
    from kicadsanity import fixes, undo

    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setattr(libview, "_props", lambda e: {})
    root = tmp_path / "Lib"
    files = {}
    for rel in ("Lib.kicad_symdir/LED.kicad_sym", "Lib.kicad_symdir/R1K.kicad_sym",
                "Lib.kicad_symdir/R10K.kicad_sym", "Lib.pretty/LED_0603.kicad_mod",
                "Lib.pretty/R0603.kicad_mod", "Lib.pretty/OLD.kicad_mod", "3D/old.step"):  # fmt: skip
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"({rel})", encoding="utf-8")
        files[rel] = path
    cat = Catalogue(entities=[
        _sym(root, "LED", "Lib:LED_0603"), _sym(root, "R1K", "Lib:R0603"),
        _sym(root, "R10K", "Lib:R0603"),
        _fp(root, "LED_0603"), _fp(root, "R0603"), _fp(root, "OLD", ["../3D/old.step"]),
        Entity("model", "old.step", str(root), "3D", str(files["3D/old.step"])),
    ], uses=[Use("symbol", "p", "Board", "s", "R9", "Lib:R10K",
                 entity=f"symbol|{root}/Lib.kicad_symdir/R10K.kicad_sym|R10K")],
        projects=["p"])  # fmt: skip
    found = {e.name: e for e in libview.entries(cat, root)}
    chosen = [found["LED"], found["R1K"], found["R10K"], found["OLD"]]

    plan = libview.plan_delete(cat, root, chosen)
    gone = {p.name for p in plan.deletes}
    assert gone == {"LED.kicad_sym", "LED_0603.kicad_mod", "R1K.kicad_sym",
                    "OLD.kicad_mod", "old.step"}  # fmt: skip
    said = {a.target: a.description for a in plan.skipped}
    assert "used by Board (R9)" in said["R10K"]  # used: left unless asked
    assert "also the footprint of R10K" in said["R1K"]  # shared with what stays: kept

    with_boards = libview.plan_delete(cat, root, chosen, boards_too=True)
    assert {"R10K.kicad_sym", "R0603.kicad_mod"} <= {p.name for p in with_boards.deletes}

    before = {rel: p.read_bytes() for rel, p in files.items()}
    fixes.apply(plan, label="remove parts", undo_is_enough=True)  # uncommitted: undo is enough
    assert not files["Lib.pretty/LED_0603.kicad_mod"].exists()
    assert files["Lib.pretty/R0603.kicad_mod"].exists()
    assert undo.undo_last()[1] == []
    assert {rel: p.read_bytes() for rel, p in files.items()} == before
