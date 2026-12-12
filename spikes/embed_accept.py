"""Phase 0 spike: which embedded-file checksum does the installed KiCad accept and write?

Step 1 (KiCadSanity Python): build three footprints with the same embedded payload but a
current, legacy and deliberately wrong checksum.
Step 2 (KiCad's Python): load each with pcbnew and save it again.
Step 3: read back what KiCad kept.

    uv run python spikes/embed_accept.py <work-dir> <payload-file>
"""

import shutil
import subprocess
import sys
from pathlib import Path

from kicadsanity import embed, kicadenv, sexpr

work = Path(sys.argv[1])
payload = Path(sys.argv[2]).read_bytes()
if len(payload) % 16 == 0:
    payload = payload[:-3]  # make sure there is a partial final block, where the variants differ
print(f"payload {len(payload)} bytes, len % 16 = {len(payload) % 16}")

env = kicadenv.discover()
stock = env.install.share / "footprints" / "Capacitor_SMD.pretty" / "C_0603_1608Metric.kicad_mod"
src_lib, out_lib = work / "in.pretty", work / "out.pretty"
for d in (src_lib, out_lib):
    shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)

for variant in ("current", "legacy", "wrong"):
    doc = sexpr.load(stock)
    old_ref = doc.root.find("model").arg(0)
    embed.embed_model(
        doc.root, "part.step", payload, replace_ref=old_ref, legacy_v1=variant == "legacy"
    )
    if variant == "wrong":
        doc.root.find("embedded_files").find("file").find("checksum").set_arg(0, "0" * 32)
    doc.root.set_arg(0, f"test_{variant}")
    sexpr.save(doc, src_lib / f"test_{variant}.kicad_mod")
    again = sexpr.load(src_lib / f"test_{variant}.kicad_mod").root
    print(
        f"  wrote test_{variant}: model={again.find('model').arg(0)} "
        f"readback={embed.read_embedded(again)[0].checksum_kind}"
    )

worker = (
    "import pcbnew, sys\n"
    "src, out = sys.argv[1], sys.argv[2]\n"
    "io = pcbnew.PCB_IO_MGR.FindPlugin(pcbnew.PCB_IO_MGR.KICAD_SEXP)\n"
    "for v in ('current', 'legacy', 'wrong'):\n"
    "    fp = io.FootprintLoad(src, 'test_' + v)\n"
    "    io.FootprintSave(out, fp)\n"
    "    print('kicad saved', v, [m.m_Filename for m in fp.Models()])\n"
)
result = subprocess.run(
    [str(env.install.python), "-c", worker, str(src_lib), str(out_lib)],
    capture_output=True,
    text=True,
    timeout=300,
)
print(result.stdout.strip() or result.stderr.strip()[-600:])

for variant in ("current", "legacy", "wrong"):
    out = out_lib / f"test_{variant}.kicad_mod"
    if not out.is_file():
        print(f"  {variant:8} -> KiCad wrote nothing")
        continue
    files = embed.read_embedded(sexpr.load(out).root)
    if not files:
        print(f"  {variant:8} -> embedded file DROPPED by KiCad")
        continue
    f = files[0]
    print(
        f"  {variant:8} -> kept {len(f.data)} bytes (intact={f.data == payload}), "
        f"KiCad wrote a '{f.checksum_kind}' checksum"
    )
