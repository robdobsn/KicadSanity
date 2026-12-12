"""Phase 0 spike: confirm the embedded-file checksum algorithm against KiCad's own demo files.

uv run python spikes/embed_checksum.py
"""

from collections import Counter
from pathlib import Path

from kicadsanity import embed, sexpr

DEMO = Path(r"C:\Program Files\KiCad\10.0\share\kicad\demos")

kinds: Counter = Counter()
for mod in sorted(DEMO.rglob("*.kicad_mod")):
    try:
        root = sexpr.load(mod).root
    except sexpr.SexprError as e:
        print("PARSE ERROR", mod.name, e)
        continue
    for f in embed.read_embedded(root):
        kinds[(f.checksum_kind, "len%16==0" if len(f.data) % 16 == 0 else "has tail")] += 1
        if f.checksum_kind == "bad":
            print("UNEXPLAINED", mod.name, f.name, len(f.data))
for key, n in sorted(kinds.items()):
    print(f"{n:4}  {key}")
