"""Phase 0 spike: library conventions, tested against real KiCad via a scratch config.

Questions:
  a) are user path variables (``${KICAD_LIB_1}``) honoured in library-table URIs?
  b) can two nicknames point at the same library (legacy aliases, PLAN D15)?
  c) does a folder-style symbol library (one symbol per file) resolve?
  d) does KICAD_CONFIG_HOME get the version folder appended?

Method: point three schematic symbols at  New:<sym>,  Old:<sym>  and  Bogus:<sym>,
run `kicad-cli sch erc` under the scratch config, read its lib_symbol_issues messages.

    uv run python spikes/lib_alias.py <work-dir> <project.kicad_sch> <folder-style-symbol-lib> <symbol-name>
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from kicadsanity import kicadenv, sexpr

work, sch_src, lib_dir, sym_name = (
    Path(sys.argv[1]),
    Path(sys.argv[2]),
    Path(sys.argv[3]),
    sys.argv[4],
)
env = kicadenv.discover()
shutil.rmtree(work, ignore_errors=True)
cfg = work / "cfg" / env.install.version
cfg.mkdir(parents=True)

(cfg / "kicad_common.json").write_text(
    json.dumps({"environment": {"vars": {"KICAD_LIB_1": str(lib_dir.parent)}}}), encoding="utf-8"
)
uri = "${KICAD_LIB_1}/" + lib_dir.name
(cfg / "sym-lib-table").write_text(
    "(sym_lib_table\n\t(version 7)\n"
    f'\t(lib (name "New") (type "KiCad") (uri "{uri}") (options "") (descr ""))\n'
    f'\t(lib (name "Old") (type "KiCad") (uri "{uri}") (options "") (descr "legacy alias"))\n'
    ")\n",
    encoding="utf-8",
)

doc = sexpr.load(sch_src)
targets = [
    s for s in doc.root.find_all("symbol") if not (s.prop("Reference") or "#").startswith("#")
][:3]
plan = {}
embedded = {s.arg(0): s for s in doc.root.find("lib_symbols").find_all("symbol")}
for sym, nick in zip(targets, ("New", "Old", "Bogus"), strict=True):
    old_id = sym.get("lib_id")
    sym.find("lib_id").set_arg(0, f"{nick}:{sym_name}")
    # keep the embedded copy consistent, or KiCad treats the symbol as broken and skips it:
    # top-level entry is "Nick:Name", its unit sub-symbols are "Name_<unit>_<style>"
    copy = embedded[old_id]
    copy.set_arg(0, f"{nick}:{sym_name}")
    old_name = old_id.split(":")[-1]
    for unit in copy.find_all("symbol"):
        unit.set_arg(0, sym_name + unit.arg(0)[len(old_name) :])
    plan[sym.prop("Reference")] = nick
sch = work / "proj" / "alias_test.kicad_sch"
sch.parent.mkdir(parents=True)
sexpr.save(doc, sch)
print("symbols repointed:", plan)

run_env = dict(os.environ, KICAD_CONFIG_HOME=str(work / "cfg"))
report = work / "erc.json"
subprocess.run(
    [
        str(env.install.cli),
        "sch",
        "erc",
        "--severity-all",
        "--format",
        "json",
        "-o",
        str(report),
        str(sch),
    ],
    env=run_env,
    capture_output=True,
    text=True,
    timeout=300,
)
data = json.loads(report.read_text(encoding="utf-8"))
for sheet in data.get("sheets", []):
    for v in sheet.get("violations", []):
        if v["type"] == "lib_symbol_issues":
            who = ", ".join(i["description"] for i in v["items"])
            print(f"  {v['description']}   <- {who}")
print("our own reading of the same config:")
os.environ["KICAD_CONFIG_HOME"] = str(work / "cfg")
mine = kicadenv.discover()
for nick, row in mine.global_tables().symbols.items():
    print(f"  {nick}: {row.uri} -> {row.path} exists={row.exists}")
