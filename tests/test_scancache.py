"""Scan results kept while nothing they depend on has changed (2026-10-19)."""

import os
import time

from kicadsanity import kicadenv, scancache


def _touch(path, text="x"):
    path.write_text(text, encoding="utf-8")
    later = time.time() + 5  # a new modification time even on a coarse clock
    os.utime(path, (later, later))


def test_a_board_is_scanned_again_only_when_something_it_depends_on_changed(tmp_path, monkeypatch):
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    board, lib = tmp_path / "B", tmp_path / "Lib"
    board.mkdir()
    lib.mkdir()
    pro = board / "B.kicad_pro"
    _touch(pro, "{}")
    _touch(board / "B.kicad_pcb", "(kicad_pcb)")
    _touch(lib / "R.kicad_sym", "(kicad_symbol_lib)")
    scans = []

    def fake_scan(path, env, rules, detail, cat=None, stock=None):
        scans.append(path)
        return {"project": "B", "n": len(scans)}

    monkeypatch.setattr("kicadsanity.scan.scan_project", fake_scan)
    env = kicadenv.discover()

    def run(**kw):
        return scancache.scan(pro, env, False, True, libraries=[lib], **kw)

    assert run()["n"] == 1
    assert run()["n"] == 1 and len(scans) == 1  # nothing changed: the kept result
    _touch(board / "B.kicad_pcb", "(kicad_pcb (moved))")
    assert run()["n"] == 2  # the board changed
    assert run()["n"] == 2
    _touch(lib / "R.kicad_sym", "(kicad_symbol_lib (changed))")
    assert run()["n"] == 3  # a library changed
    (board / ".history").mkdir()
    _touch(board / ".history" / "B-2026.zip")
    assert run()["n"] == 3  # KiCad's own backups change no scan
    assert run(fresh=True)["n"] == 4  # asked for afresh
    assert scancache.scan(pro, env, True, True, libraries=[lib])["n"] == 5  # with ERC/DRC
    assert scancache.clear() >= 1 and run()["n"] == 6


def test_the_catalogue_reads_a_library_and_a_board_only_when_they_changed(tmp_path, monkeypatch):
    """The catalogue took 57 s of an 80 s dashboard scan with every board already kept."""
    from kicadsanity import catalogue

    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    board, lib = tmp_path / "B", tmp_path / "Lib"
    board.mkdir()
    lib.mkdir()
    pro = board / "B.kicad_pro"
    _touch(pro, "{}")
    _touch(lib / "R.kicad_sym", "(kicad_symbol_lib)")
    reads = {"library": 0, "uses": 0}

    def fake_library(root, env, problems):
        reads["library"] += 1
        return [f"entity of {root.name}"]

    def fake_uses(path, env, cat):
        reads["uses"] += 1
        return [f"use in {path.stem}"]

    monkeypatch.setattr(catalogue, "read_library", fake_library)
    monkeypatch.setattr(catalogue, "read_uses", fake_uses)
    env = kicadenv.discover()
    first = catalogue.build(env, [lib], [pro], cached=True)
    again = catalogue.build(env, [lib], [pro], cached=True)
    assert reads == {"library": 1, "uses": 1}
    assert again.entities == first.entities == ["entity of Lib"] and again.uses == ["use in B"]
    _touch(board / "B.kicad_sch", "(kicad_sch)")
    catalogue.build(env, [lib], [pro], cached=True)
    assert reads == {"library": 1, "uses": 2}  # the board changed: its uses read again
    _touch(lib / "R.kicad_sym", "(kicad_symbol_lib (changed))")
    catalogue.build(env, [lib], [pro], cached=True)
    assert reads == {"library": 2, "uses": 3}  # a library changed: it, and the uses, again
    catalogue.build(env, [lib], [pro])  # not asked to: read afresh, nothing kept
    assert reads == {"library": 3, "uses": 4}
