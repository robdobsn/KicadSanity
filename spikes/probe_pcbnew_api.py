"""Phase 0 probe: what does KiCad's bundled pcbnew Python expose for embedding and swapping?

Run with KiCad's own interpreter:
    "C:/Program Files/KiCad/10.0/bin/python.exe" spikes/probe_pcbnew_api.py
"""

import pcbnew

print("pcbnew", pcbnew.Version())
for cls_name in ("EMBEDDED_FILES", "EMBEDDED_FILE", "FOOTPRINT", "FP_3DMODEL", "BOARD"):
    cls = getattr(pcbnew, cls_name, None)
    if cls is None:
        print(f"-- {cls_name}: NOT EXPOSED")
        continue
    names = [n for n in dir(cls) if not n.startswith("_")]
    wanted = [n for n in names if any(k in n.lower() for k in ("embed", "file", "model", "font"))]
    print(f"-- {cls_name}: {len(names)} members; relevant: {wanted}")

print(
    "-- module-level:",
    [
        n
        for n in dir(pcbnew)
        if "embed" in n.lower() or "FootprintLoad" in n or "FootprintSave" in n
    ],
)
