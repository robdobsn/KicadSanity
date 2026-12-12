# KiCad 10: notes from building KiCadSanity

What KiCad 10, kicad-cli, its bundled Python and the tools around them do that is not
obvious from their documentation, found while building and using KiCadSanity. How the
file formats behave is in [PHASE0-RESULTS.md](PHASE0-RESULTS.md).

## KiCad 10 and tooling pitfalls

**Editing a board with KiCad's bundled Python** (`C:\Program Files\KiCad\10.0\bin\python.exe`
+ pcbnew):

- `board.Remove(item)`, then letting Python drop the wrapper, frees the C++ object; later
  `GetTracks()` / `GetFootprints()` return bare SwigPyObjects. Set `item.thisown = 0` after
  Remove, and after `board.Add(new_item)` too.
- `FindFootprintByReference` is unreliable: build `{fp.GetReference(): fp}` from
  `GetFootprints()` before editing.
- `PCB_VIA.GetWidth()` without a layer argument raises a wxASSERT, which kills a script whose
  output is piped.
- `pcbnew.SaveBoard` writes CRLF on Windows; normalise when the repository stores LF
  (autocrlf=input).
- `pcbnew.LoadBoard(x.kicad_pcb)` reads net classes and rules from `x.kicad_pro` with the same
  stem. Load a copy under another name and it gets defaults, and `SaveBoard` to the real name
  then overwrites the real `.kicad_pro` with them (net classes gone). Load and save a board by
  its own name, in its own folder.
- `fp.SetField(k, v)` makes a *visible* field on silkscreen: `fp.GetField(k).SetVisible(False)`.
- `LSET(layer)` won't take one layer: `ls = b.GetEnabledLayers(); ls.AddLayer(pcbnew.In1_Cu)`.
- `PCB_TEXTBOX.SetCornerRadius` and `PCB_SHAPE` knockout are not saved. For a round-cornered
  knockout legend, give the text box a thick border (width = 2 x radius); strokes have round
  ends. The border is centred on the box edge and the letters are not knocked out of it.
  Vertical centring ignores the margins: top-align and set the top margin.
- Footprint saved from a board: `PCB_IO_KICAD_SEXPR().FootprintSave` normalises it (origin,
  unrotated, front side).

**Rules and checks:**

- **An invalid `.kicad_dru` is ignored silently by kicad-cli** (DRC runs as if there were no
  file); the GUI shows the errors. Every value needs units (`0.3mm`), and `A.Parent.Reference`
  is not a property (use `memberOfFootprint('J1')`). Check custom rules in the GUI.
- Board-setup minimums (copper to edge, hole clearance) are floors: a `.kicad_dru` rule cannot
  go below them. Set them low and put the real limits in the `.kicad_dru`.
- A `.kicad_dru` clearance rule does not lower a net class's clearance ("Local override");
  only lowering the net class works.
- **Hand-written `erc_exclusions` in a `.kicad_pro` are not honoured by `kicad-cli sch erc`**:
  32 encodings were tried (2026-11-01). Exclude the item in KiCad's ERC dialog instead, which
  writes the entry and its comment.
- A board saved in KiCad may carry stale or no zone fills: use
  `kicad-cli pcb drc --refill-zones` (add `--save-board` to keep the refill), or GND shows as
  unconnected or a new track as a clearance error.
- `kicad-cli sch erc --format json` puts violations from every sheet under the root sheet path
  `/`. Find which sheet a position belongs to by looking in each sheet.
- A local label on the root sheet makes net `/NAME`; no-connect pins get nets
  `unconnected-(REF-PIN-PadN)`. Generate board pad nets from `kicad-cli sch export netlist` so
  parity is clean.
- KiCad 9+ treats a zone with a `(placement ...)` block as a rule area even without
  `(keepout ...)`. EasyEDA footprints carry such zones on User.4 ("lead shapes"); strip both
  blocks to make plain outline zones.
- Derived library symbols (`extends`, for example Relay:G6A) must be flattened into
  `lib_symbols` when a schematic is written as text.

**Models and routing:**

- **A STEP that loads as a valid solid can still render with missing faces in KiCad 10** (the
  LCSC SolidWorks STEP of the DOIT ESPC5-32E-H4). Round-trip it through OpenCascade's
  `STEPCAFControl_Reader` (colour mode on) and `STEPCAFControl_Writer` (AP214):
  `uvx --with cadquery python -I fix.py in.step out.step`. Colours are kept;
  `cq.exporters.export` fixes the geometry but drops them. This is a candidate step for
  `kcs part add` / `kcs model add`.
- The EasyEDA OBJ export shows the board as 2.54 mm thick: an export default, not the board.
- **Freerouting-cli 2.5's native exe crashes** (GraalVM serialisation) on keepouts, footprint
  outlines and between passes: strip those from the DSN and run one pass per call. Fan out
  dense GND pads (a locked track and via) before autorouting. `--router.neck_width_um=200`
  limits necks. Route order matters in dense areas: route the hard net first.

## Production files (Fabrication Toolkit)

- **The part-number field is `LCSC Part #`** (since 2026-10-27, replacing `LCSC #`). The toolkit
  reads `LCSC Part #`, `LCSC`, `JLC` or `MPN`, never `LCSC #`. With `LCSC #` the production
  BOM had an empty LCSC column, and JLCPCB matched parts by value (the wrong inductor, on
  one board). `fieldnames.STANDARD["lcsc"]` is the one place it is defined.
- **What the toolkit does with each setting** (its `process.py`, checked 2026-11-14):

  | Setting | Position file | BOM |
  |---|---|---|
  | Do not populate (DNP) | always left out | left out only with the option *Exclude DNP* |
  | Exclude from position files | left out | listed |
  | Exclude from BOM | listed | left out |
  | Exclude from board | the footprint is deleted by *Update PCB*, pads and holes too | — |

  For a part soldered by hand after assembly, use **DNP on the symbol** and tick *Exclude DNP*
  in the toolkit; see GUIDELINES section 3. On one board, *Exclude from board* was
  ticked by mistake, and Update PCB removed the footprint and its holes.
- The toolkit lists fiducials in the position file unless they are excluded on their symbol.
