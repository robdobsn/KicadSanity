"""Phase 0 spike: how does a saved board store embedded models of placed footprints?

uv run python spikes/inspect_board_embeds.py <board.kicad_pcb> [ref ...]
"""

import sys
from pathlib import Path

from kicadsanity import embed, sexpr

root = sexpr.load(Path(sys.argv[1])).root
refs = set(sys.argv[2:])


def show(label, node):
    block = node.find("embedded_files")
    if block is None:
        print(f"  {label}: no embedded_files")
        return
    for f in block.find_all("file"):
        data = f.find("data")
        size = len(data.items[1].raw) if data is not None and len(data.items) > 1 else 0
        print(
            f"  {label}: file {f.get('name')!r} type={f.get('type')} data={'%d chars' % size if size else 'NONE'} "
            f"checksum={f.get('checksum')}"
        )


show("BOARD", root)
for fp in root.find_all("footprint"):
    ref = fp.prop("Reference")
    if not refs or ref in refs:
        layers = sorted(
            {
                g.get("layer")
                for g in fp.lists()
                if (g.head or "").startswith("fp_") and g.get("layer")
            }
        )
        print(
            f"{ref}: {fp.arg(0)} layer={fp.get('layer')} path={fp.get('path')} models={[m.arg(0) for m in fp.find_all('model')]}"
        )
        print(f"  graphics on {layers}")
        show(ref, fp)
        for f in embed.read_embedded(fp):
            print(f"  {ref}: decoded {len(f.data)} bytes, checksum {f.checksum_kind}")
