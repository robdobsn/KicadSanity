"""Pictures of library parts, drawn by KiCad and kept by what they show (PLAN-LIBVIEW §4)."""
# ruff: noqa: E501

from kicadsanity import kicadenv, pictures, sexpr
from test_catalogue import footprint, symbol


def test_a_picture_is_named_by_what_it_shows(tmp_path):
    fp = tmp_path / "X.pretty" / "C_0603.kicad_mod"
    fp.parent.mkdir()
    fp.write_text(footprint(), encoding="utf-8")
    first = pictures.footprint_wanted(fp)
    assert pictures.footprint_wanted(fp).key == first.key  # unchanged: the same picture
    fp.write_text(footprint(silk=(-1.6, 1.6)), encoding="utf-8")
    assert pictures.footprint_wanted(fp).key != first.key  # changed: drawn again
    node = sexpr.parse(symbol("CAP")).root
    assert pictures.symbol_wanted(node, "CAP").key.startswith("S")
    assert pictures.model_wanted(fp, kicadenv.discover()) is None  # no 3D model: no 3D picture


def test_kicad_draws_a_symbol_and_a_footprint(tmp_path, monkeypatch):
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path / "cache"))
    env = kicadenv.discover()
    fp = tmp_path / "X.pretty" / "C_0603.kicad_mod"
    fp.parent.mkdir()
    fp.write_text(footprint(), encoding="utf-8")
    w_fp = pictures.footprint_wanted(fp)
    # a name KiCad could not use as a file name is no trouble: each is drawn under its key
    w_sym = pictures.symbol_wanted(sexpr.parse(symbol("+3V3/~{RESET}")).root, "+3V3/~{RESET}")
    pictures.make_symbols(env, [w_sym])
    pictures.make_footprints(env, [w_fp])
    assert w_sym.state == "ready" and w_sym.path.read_text(encoding="utf-8").lstrip().startswith("<?xml")
    assert w_fp.state == "ready" and w_fp.path.stat().st_size > 500
