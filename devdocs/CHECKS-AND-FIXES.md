# KiCadSanity — Checks and Fixes Catalogue

Companion to [PLAN.md](PLAN.md). Check ids are stable; they appear in reports, waivers
and tests. Severity: **E** error (will break a KiCad workflow or manufacturing output),
**W** warning, **I** info.

"Seen" = observed during the investigation of the EasyEDA-imported
*Sound Sensor Main Board V1.1* (Main) and *Sound Sensor Mic Board V1.1* (Mic).

## 1. Background: what the EasyEDA Standard import leaves behind

Root cause of "all components disappear on *Update PCB from Schematic*":

- Every schematic symbol has an **empty `Footprint` field** and a `lib_id` with **no
  library nickname** (e.g. `"CL10B104KO8NNNC"`).
- Every board footprint has **no `(path "/<symbol-uuid>")`**, no sheet name/file, and
  an FPID with no library nickname (e.g. `"C0603"`).
- KiCad matches footprints to symbols by that UUID path → nothing matches → every
  symbol "has no footprint assigned", every footprint is an orphan → with *Delete
  footprints with no symbols* ticked they are all removed.
- Reference designators **do** match on both boards, so re-linking by reference is
  reliable. The exported netlist is correct.

Other artefacts: per-instance duplicate embedded symbols (`FDV301N`, `FDV301N_1`);
EasyEDA net names on the board (`U1_9`, `R5_2`) differing from KiCad-derived names;
free pads as symbol-less footprints (`Pad_gge2061` …); custom paste apertures turned
into **zones on F.Paste inside the footprint** with pad paste disabled via
`solder_paste_margin -100`; placeholder 0.5 mm courtyards left on `F.CrtYd` even for
bottom-side parts; no footprint type attribute; EasyEDA helper layers (`User.3`
ComponentShapeLayer, `User.4` LeadShapeLayer); 3D model paths pointing at a
non-existent `${KIPRJMOD}/EASYEDA_MODELS/` folder while the model UUID survives in a
`JLC_3DModel` property (STEP download by UUID verified working).

## 2. Project checks

### Linking (schematic ↔ board)

| Id | Sev | Check | Seen | Fixers |
|---|---|---|---|---|
| P-LINK-01 | E | Board footprint has no symbol path, or path matches no symbol | Main 19, Mic 7 | F-LINK |
| P-LINK-02 | E | Symbol (on board, not power) has empty `Footprint` field | all | F-FPFIELD |
| P-LINK-03 | W | Symbol `Footprint` ≠ board footprint FPID | all | F-FPFIELD, F-SWAP |
| P-LINK-04 | E | Reference on board but not in schematic, not marked board-only | Main 4 | F-BOARDONLY |
| P-LINK-05 | E | Reference in schematic but not on board | – | (guided: Update PCB) |
| P-LINK-06 | W | Duplicate reference designators on either side | – | – |
| P-LINK-07 | W | Pad net name differs from schematic net | Main 13 | (resolved by KiCad update; verify zones after) |
| P-LINK-08 | E | Symbol pin numbers not all present as footprint pads | – | F-SWAP (pin map) |

### Symbols

| Id | Sev | Check | Seen | Fixers |
|---|---|---|---|---|
| P-SYM-01 | W | `lib_id` has no library nickname (embedded only) | all | F-RELINK-SYM, F-PROMOTE, F-SWAP |
| P-SYM-02 | W | Nickname not in any lib table | – | F-REGISTER, F-RELINK-SYM |
| P-SYM-03 | W | Library registered but symbol not in it | – | F-RELINK-SYM, F-PROMOTE |
| P-SYM-04 | I | Embedded copy differs from library symbol | – | (guided: Update symbols from library) |
| P-SYM-05 | I | Duplicate embedded symbols identical apart from name (`X`, `X_1`) | Main 7, Mic 3 | F-DEDUPE |
| P-SYM-06 | I | Common part could use a stock generic (policy D4) | R, C, Q, CN, TP | F-SWAP |
| P-SYM-07 | I | Missing policy fields (MPN / LCSC), or non-canonical field names | `Manufacturer Part`, `Supplier Part` | F-FIELDS |

### Footprints

| Id | Sev | Check | Seen | Fixers |
|---|---|---|---|---|
| P-FP-01 | W | Board FPID has no library nickname / unresolvable | all | F-PROMOTE, F-SWAP, F-RELINK-FP |
| P-FP-02 | I | Board footprint differs from library footprint | – | (guided: Update footprints from library) |
| P-FP-03 | W | No footprint type attribute (smd / through_hole) → wrong pos/BOM output | all | F-ATTR |
| P-FP-04 | W | SMD pad paste disabled by large negative margin | Main 12 pads (R0603) | F-SWAP, F-PASTE |
| P-FP-05 | W | Zone on a paste/mask layer inside a footprint | Main 6× R0603 | F-SWAP, F-PASTE |
| P-FP-06 | W | Paste on a test-point / bare pad | Mic TP1–4 | F-SWAP |
| P-FP-07 | W | Courtyard missing, placeholder-sized, or on the wrong side | most | F-SWAP |
| P-FP-08 | I | Importer helper layers present in footprint (`User.3`, `User.4`) | most | F-SWAP |
| P-FP-09 | W | The same part (same MPN / supplier number, read from the schematic) sits on different footprints — usually F-SWAP accepted for some instances and refused by KiCad's DRC for others. **A decision** (see below) | Main R5/R6, Q1/Q2 | chosen F-SWAP, either direction |

| P-FP-10 | W / I | A part could not be moved to its standard (stock) footprint. **W** = KiCad's DRC refused it (the board can be changed to make room): names the part, KiCad's reason, both pad sizes. **I** = the pads do not line up (no standard footprint fits; nothing to do). Built from the remembered refusals in `state.json`, as long as the part still has the footprint it had | Main Q1 (W), U3–U5 (I) | make room on the board, then retry (chosen F-SWAP) |

| P-FP-11 | W | A loose drilled pad that an importer wrapped in a one-off footprint named after an internal id (`Pad_gge2061`), where a stock `MountingHole` matches. Only footprints with no schematic symbol, one `thru_hole`/`np_thru_hole` pad, round drill ≥ 1.5 mm | Main: 4 × 2.7 mm | F-SWAP (`swap.mounting_holes`): same plating, drill within 0.05 mm, nearest land size among the ONE-pad stock variants (Main: `MountingHole_2.7mm_M2.5_ISO7380_Pad`, identical 4.5 mm land); reference → `H1…` by position (row, then x) when the old one is not a designator; stays "not in schematic"; usual pad-position + DRC judging |

| P-LINK-09 | I | A mounting hole (`MountingHole:` footprint) exists on the board only: the schematic does not show it and, if plated, nothing says what its copper connects to | Main H1–H4 | F-HOLESYM |

**F-HOLESYM** (`holesym.py`) — the only fixer that ADDS to a schematic. For each symbol-less
mounting hole: KiCad's stock `Mechanical:MountingHole_Pad` (or `MountingHole` when the pad has no
number) is copied into `lib_symbols`, a symbol instance is written in a free row of the ROOT
sheet (below the drawing, else above; none free → skipped, "place by hand") under a "Mounting
holes" caption, with the hole's reference, the footprint id, `in_bom no`, `in_pos_files no`, and
Value/Description equal to the board footprint's (KiCad's parity check compares them). The pin
gets a **no-connect flag**: ground / chassis / isolated is a design decision, the flag records
"isolated on purpose" until someone wires it. Board side: `path`/`sheetname`/`sheetfile`,
`board_only` removed, pads get `net "unconnected-(H1-Pad1)"` + `pinfunction` + `pintype
"input+no_connect"` — exactly what *Update PCB from Schematic* would write, so ERC, DRC and
parity are unchanged/clean immediately (verified with kicad-cli on the Main board). Left to a
person: holes already on a net (e.g. grounded on the board), references that are not
designators. Footprints excluded from both BOM and position files need no SMD/through-hole
type (P-FP-03 / F-ATTR exempt them — KiCad's own mounting holes set none).

**F-HOLESYM also repairs** mounting-hole symbols that exist but disagree with the board (seen
for real: placed by hand as pinless `Mechanical:MountingHole` with the dialog's default
`MountingHole_2.2mm_M2`, on locked 2.7 mm plated holes still flagged "not in schematic" — KiCad
then warns "cannot change footprint (locked)", "no pin 1 in symbol", "attributes don't match").
The BOARD is taken as right for the footprint (the hole is physical); text fields follow the
schematic. Symbol Footprint → board's id; pinless symbol on a padded footprint → `MountingHole_Pad`
in place (position kept, pin + no-connect flag exactly on the pin end, pad net written; rotated
or mirrored symbols are left to a person); board Value/Description ← symbol; `board_only`
cleared. Checks: P-LINK-03 (footprint differs), **P-LINK-10** W (linked footprint still marked
"not in schematic"), **P-LINK-11** W (mounting-hole symbol has no pin for the footprint's pad).
Result on the Main board copy: parity 12 → 0, ERC/DRC unchanged.

| P-FP-12 | W | KiCad's DRC reports `lib_footprint_mismatch` ("does not match copy in library"). Needs an ERC/DRC scan. Sorted by `swap.library_difference` into **only rounding** (≤ 0.002 mm; a rotated placement costs a digit; no decision) and **really different** (says which pad / graphic / model differs; a decision: *Use the library's version* / *Keep the board's version*). Parts on the back are never called "rounding" | Main U2 (rounding) | F-REFRESH |

**F-REFRESH** — take a fresh copy of a footprint from its library ("Update footprint from
library"), through the F-SWAP machinery with the SAME footprint id as target: pads must line
up, KiCad's DRC judges on a copy, position / nets / reference are kept — and, new for all
swaps, the part's **fields** (MPN, supplier number …) are carried across by the worker
(`GetFieldsText` / `SetField`), so schematic parity is unchanged. Automatic only for
"rounding" cases; a real difference is skipped with "your call" and becomes a Decisions card
(the chosen path is `plan_project(swap_targets={ref: its own fpid})`). KiCad's DRC is the
detector (run once on a copy and shared with the swap judging). Known: straight after an
import, siblings of the part a library footprint was exported from can mismatch (no pad
differs) — a second *Preview fixes* refreshes them, because only then does the library exist.

**Policy (2026-09-18): the same standard footprint across boards is the aim.** So a
blocked part's card leads with the way TO the standard footprint — why KiCad refused, *1. make
room (Open board) 2. save, close, commit 3. Retry the standard footprint* — and folds the
"same part, different footprints" finding it explains into the same card. Keeping the present
footprint for all, or leaving it, are under *Other options*. A P-FP-09 group with no known
obstacle recommends its standard footprint.

**Decisions.** Some findings have no single right fix; their `evidence` carries a `decision`
key (built from the situation, so it changes when the situation does). The dashboard shows them
in a project's *Decisions* tab ("Your call" column on the dashboard) with the real options:

- *Use footprint X for all* — plans exactly those swaps (`plan_project(swap_targets=…)`: any
  library footprint, either direction, no rules). Pads must line up, KiCad's DRC judges on a
  copy, then the usual preview → safety gate → apply.
- If KiCad refuses: the card says why, and offers *open the board* (make room, commit, plan
  again), *choose the other footprint*, or *plan it anyway accepting `<types>`* — never offered
  for `shorting_items`, `tracks_crossing`, `hole_clearance`.
- *Leave as it is* — remembered per project in `state.json` (`accepted`); the finding stays
  visible as info and is asked again only if its key changes.

### 3D models

| Id | Sev | Check | Seen | Fixers |
|---|---|---|---|---|
| P-3D-01 | W | Model reference does not resolve (file path missing, or `kicad-embed://` names a file that is not embedded) | every model ref (7 distinct files) | F-MODEL-FETCH, F-REFRESH, F-SWAP |
| P-3D-02 | W | Footprint has no model (and is not a test point / hole / fiducial / graphic) | XIAO, mag connector | F-MODEL-FETCH, F-REFRESH |
| P-3D-03 | W | Model works but is reached by a path that works on one computer only (`${KIPRJMOD}`, absolute or relative path), not through a library's path variable (GUIDELINES section 2; INFO until 2026-10-27) | – | F-REFRESH |
| P-3D-09 | W | Model is embedded in the board: works, but the board file carries the data and is big and slow to save (2026-10-27) | plant-growth: 28 models, 12 MB of 13.8 MB | F-REFRESH (when the library copy links a library file), then F-EMBED-PRUNE |
| P-3D-10 | W | Embedded model data at board level that no footprint uses: KiCad keeps it and saves it again every time | a board relinked to library files stayed 13.8 MB | F-EMBED-PRUNE |
| P-3D-04 | I | Recoverable: `JLC_3DModel` UUID or LCSC number available | all LCSC parts | F-MODEL-FETCH |
| P-3D-05 | I | Embedded model unusually large (threshold configurable) | – | – |
| P-3D-08 | W | Model is displaced from its footprint: the model's bounding-box centre is far from the footprint body outline (EasyEDA's per-part model origin is lost on import). Seen: JST connector ~1.5 mm off; 0603 capacitor fine | Mic CN5 | F-MODEL-ALIGN |
| P-3D-06 | E | Embedded file's checksum would be rejected by the installed KiCad (it will silently vanish on the next save) — see PHASE0-RESULTS §7 | – | F-MODEL-LINK (take it out into a library file) |
| P-3D-07 | W | Footprint stub names an embedded file that has no data at board level | – | F-MODEL-FETCH, F-REFRESH |

### Project health

| Id | Sev | Check | Seen | Fixers |
|---|---|---|---|---|
| P-ERC-01 | – | `kicad-cli sch erc` counts by type (JSON) | Main 99, Mic 33 | – |
| P-DRC-01 | – | `kicad-cli pcb drc --schematic-parity` counts by type | Main 21 + 54 parity, Mic 4 + 10 | – |
| P-VER-01 | W | File format older than KiCad 10 → **project not analysed**, shown as "needs KiCad upgrade" | – | F-UPGRADE |
| P-VER-02 | W | File format newer than KiCadSanity supports → fixes disabled | – | – |
| P-LOCK-01 | I | KiCad lock file present → writes refused | – | – |
| P-FONT-01 | I | A font used by the project is not installed; KiCad substitutes another (reported by `kicad-cli` while running ERC/DRC). EasyEDA imports use `NotoSerifCJKsc-Medium` | Main | (guided: change the text's font in KiCad, or install the font) |
| P-PARSE-01 | E | A KiCad file does not parse (reported; never edited) | one stock demo footprint | – |
| P-GIT-01 | W | `.history/` (KiCad local history) not git-ignored | old-pcbs ×3 | F-GITIGNORE |
| P-TBL-01 | W | Project lib table entry unresolvable or clashing with a global nickname | – | F-REGISTER |

## 3. Library checks

| Id | Sev | Check | Seen | Fixers |
|---|---|---|---|---|
| L-PRES-01 | E | Library folder missing or empty | – | F-CLONE |
| L-GIT-01 | W | Behind / diverged from upstream | – | F-PULL |
| L-GIT-02 | I | Uncommitted or unpushed changes | – | F-COMMIT, F-PUSH |
| L-GIT-03 | W | Not a git repository, or a repository with no baseline commit / untracked library files → fixes unavailable (git gate) | personal library | F-COMMIT (initial) |
| L-REG-01 | W | Not registered in KiCad global tables (or only partly) | `Shared.kicad_sym` not in KiCad 10 global table | F-REGISTER |
| L-REG-02 | I | Registered with an absolute path instead of the machine-local `KICAD_LIB_n` variable | 3 rows on the development machine | F-REGISTER |
| L-REG-03 | W | Path variable undefined or pointing elsewhere | – | F-REGISTER |
| L-REG-04 | I | Legacy nickname alias still used by N projects / references (alias can be retired when N = 0) | – | F-RELINK-SYM, F-RELINK-FP, F-RETIRE-ALIAS |
| L-MAN-01 | I | No `kicad-library.toml` manifest | all existing | F-MANIFEST |
| L-LAY-01 | I | Does not follow the standard layout (PLAN §3.8) | both existing libraries | F-CONSOLIDATE |
| L-SYM-01 | W | Symbol `Footprint` field does not resolve | – | F-SET-FP |
| L-SYM-02 | W | Symbol `Footprint` field empty (completeness rule D11; exempt: power/graphic symbols, symbols with footprint filters marked generic) | – | F-SET-FP |
| L-SYM-04 | E | A pin number is used by pins with different names - on a board they are one pad, so the signals would be shorted (the same name on one number is normal: stacked pins) | work library: `ESP32-WROVER` pin 39 = GND_PAD **and** IO18; `ESP32-D2WD` pin 24 = GPIO4 **and** GPIO5 | (guided: fix in the Symbol Editor) |
| L-SYM-03 | I | Missing policy fields (`MPN` / `LCSC` / datasheet) | – | F-FIELDS |
| L-FP-01 | W | Footprint model reference does not resolve | – | F-MODEL-FETCH, F-MODEL-LINK (a loose file of that name) |
| L-FP-02 | W | Model is not a file in the library's `<Nick>.3dshapes` linked through its own path variable: embedded, a path, or another library's variable (reversed 2026-10-27: until then an external file was the finding and embedding the fix); stock-model references are fine | Shared: 72 footprints embedded | F-MODEL-LINK |
| L-FP-03 | W | Footprint has no model (completeness rule D11; exempt: test points, holes, fiducials, graphics, net ties, or marked exempt) | – | F-MODEL-FETCH, F-MODEL-BORROW, `kcs model add` |
| L-CMP-01 | – | Completeness scores: symbols-with-footprint %, footprints-with-model % | – | – |
| L-ORPH-01 | I | Footprint referenced by no symbol in any registered library and no project | – | – |
| L-ORPH-02 | I | 3D model file referenced by no footprint in the library (outside `<Nick>.3dshapes`: left over once its footprints link the copy there) | – | F-MODEL-PRUNE |
| L-ORPH-03 | I | Loose 3D model file still needed: a board footprint in a known project references it by path | – | F-REFRESH (on that board), then F-MODEL-PRUNE |
| L-DUP-01 | W | Same symbol / footprint name in more than one registered library | – | – |
| L-DUP-02 | E | Same nickname used by two registered sub-libraries | – | F-CONSOLIDATE |
| L-LEG-01 | W | Legacy or pre-KiCad-10 files (`.lib`, `.dcm`, `.mod`, old `.kicad_sym`): not analysed; flagged redundant when a converted library of the same name exists | work library (6 `.lib`) | F-UPGRADE-LIB, F-CONSOLIDATE |
| L-USE-01 | I | Used-by index (which projects/refs use each symbol and footprint) | – | – |

## 4. Fixers

All fixers implement `plan() → EditPlan`, `apply()`, `verify()`; all obey the git gate,
lock detection and preview (PLAN D2).

| Id | What it does | Mechanism |
|---|---|---|
| F-LINK | Match board footprints to symbols by reference; write `(path)`, `(sheetname)`, `(sheetfile)` | text edit (pcb) |
| F-FPFIELD | Set symbol `Footprint` from the board FPID (after it has a valid `Lib:Name`) | text edit (sch) |
| F-BOARDONLY | Mark symbol-less footprints (mounting holes, logos) `board_only`, excluded from BOM/pos | text edit (pcb) |
| F-ATTR | Set `smd` / `through_hole` from pad types | text edit (pcb) |
| F-SYMFLAGS | Symbol `in_bom` / `in_pos_files` / `dnp` follow the board footprint's attributes (P-LINK-14). Opt-in: made only when named, or as a follow-up (below) | text edit (sch) |
| F-DEDUPE | Collapse identical embedded symbols; repoint instances | text edit (sch) |
| F-PROMOTE | Copy symbol + footprint (with its embedded model) into the home library (duplicate check first); set symbol's Footprint; then F-RELINK | text edit (libs) |
| F-RELINK-SYM | Repoint `lib_id` to `Nickname:Symbol` (bulk "Edit Symbol Library Links") | text edit (sch) |
| F-RELINK-FP | Repoint board FPID to `Nickname:Footprint` without changing geometry | text edit (pcb) |
| F-SWAP | Replace with stock equivalent: symbol (with pin map), footprint (placement preserved), fields carried, stock 3D model | sch text edit + **pcbnew worker** |
| F-PASTE | Remove in-footprint paste zone, restore pad paste margin (when not swapping) | text edit (pcb) |
| F-FIELDS | Rename/add fields to the canonical set (`MPN`, `Manufacturer`, `LCSC`) | text edit |
| F-MODEL-FETCH | Download STEP by `JLC_3DModel` UUID or LCSC number (cached) into the footprint's library (`<Nick>.3dshapes`, through `modellink.Placer`) and link the board copy and the library copy to it; a footprint not in one of your libraries is left with a reason (2026-10-27; it used to embed the model in the board) | network + file |
| F-MODEL-LINK | Make a library footprint's model a file in `<Nick>.3dshapes` linked as `${VAR}/<Nick>.3dshapes/<file>` (VAR: the manifest's `variable`): embedded data taken out, a file reached another way copied in, a dead reference matched by name to a loose file; offset/scale/rotation kept; the same bytes stored once, another model of a taken name gets `_2`. Refused, with the reason, while the manifest names no variable or this computer has not defined it. Replaces F-MODEL-EMBED (2026-10-27) | `fixes.plan_library_link`; new files through `FixPlan.files` |
| F-EMBED-PRUNE | Drop embedded model data a board carries that no footprint uses, and footprint stubs their own models do not name (`embed.prune_unused_models`); runs last, after F-REFRESH | text edit (pcb) |
| F-LIBVAR | Define the library's path variable (manifest `variable`) in KiCad's settings (`kcs libvar`); an OS environment variable of that name pointing elsewhere is reported, not overridden | KiCad config edit |
| F-SET-FP | Set a library symbol's `Footprint` field | text edit (lib) |
| F-LCSC-REGEN | Regenerate symbol + footprint + model from an LCSC number via `easyeda2kicad` into a library | subprocess + file |
| F-REGISTER | Add/repair library rows (current nicknames **and legacy aliases**) in KiCad global tables and the machine-local `KICAD_LIB_n` variables; never removes rows or variables it did not create (KiCad closed; config backed up) | KiCad config edit |
| F-MODEL-ALIGN | Set a model's XY offset so its bounding-box centre (read from the STEP geometry, after the model's rotation and the footprint's side are applied) sits on the centre of the footprint body outline - the importer's `ComponentShapeLayer` zone when present, else the pad bounding box. Proposed offsets are previewed; verified by render. **Built** (`modelalign.py`, `stepgeom.py`). Why it works: EasyEDA places the *centre of the model's bounding box* at its placement point, KiCad places the *model's origin* there, and the importer copies the point without compensating. Correct offset = outline centre (in the footprint's 3D frame) − rotated model centre; SMD parts also get z = −(model underside) so they sit on the board. Refuses when the model and outline sizes disagree (rotation suspect), when there is no outline, or when the model is scaled. Validated by render on both boards, top and bottom, footprint angles 0/90/180; *not yet seen:* a back-side part at 90°/270° | text edit (pcb) |
| F-MODEL-PRUNE | Delete loose model files that pass the "no longer needed" rule (git-tracked and unmodified only; alternate formats and emptied folders included); preview lists each file and why it is safe | file delete (git-gated) |
| F-MODEL-BORROW | For a footprint that is a copy of a stock footprint, reference the stock 3D model | text edit |
| F-MANIFEST | Create `kicad-library.toml` (id, name, nicknames, legacy nicknames, exemptions) | file |
| F-RETIRE-ALIAS | Remove a legacy nickname row from KiCad's tables and the manifest — only offered when no project uses it | KiCad config edit |
| F-SPLIT / F-FOLD | Split a library into category sub-libraries, or fold categories back into the single nickname; old nicknames become legacy aliases | multi-repo plan |
| F-UPGRADE | **Built 2026-09-28** (`upgrade.py`, `kcs upgrade <project> [--apply]`, button on the project page). `kicad-cli pcb upgrade` + `sch upgrade` on every sheet, run on a COPY in a temp folder (they only write in place); what they wrote becomes edits (before, after) per file -> `fixes.apply` with the git gate and an undo copy; the dialog is the evaluate / Can be made / Done flow. Then the project is scanned like any other | kicad-cli on a copy + text edit |
| F-UPGRADE-LIB | Run `kicad-cli sym upgrade` / `fp upgrade` on legacy libraries | kicad-cli |
| F-CONSOLIDATE | Guided migration of a library to the standard layout (PLAN §3.8), including relink edits for every affected project | multi-repo plan |
| F-GITIGNORE | Add `.history/` to the repo's `.gitignore` | text edit |
| F-CLONE / F-PULL / F-COMMIT / F-PUSH | Git operations, each confirmed | git CLI |

### Judging library changes: `kcs audit <library> [--base REV]`

Every change to a library must be checkable by someone who does not trust the tool that made
it. `audit.py` shares no code with the fixers: it reads the library as it was at a git revision
(default: the remote's default branch) and as it is now, and compares by part NAME, wherever
the part lives: every pad (number, type, shape, position, size, drill, layers) and every pin
(number, name, type, position, length). Legacy `.lib` files are read through KiCad's own
converter. Output: identical / moved / cosmetic / new / removed / "different parts shared a
name and one is gone" / pads-or-pins changed. Exit code 0 = nothing changed or lost,
2 = parts are gone and a person must agree, 3 = a pad or pin changed.

Rules that came out of its first run on a real library:

- a same-named symbol whose pins differ in ANY way (number, name, type, position) is a
  different part: tidy never drops it, the source file stays until a person picks one
  (the older copy can be the correct one);
- a format upgrade is refused for a footprint if any pad's type, shape, drill or layers
  change, not only its number, position and size;
- `kcs promote` / `kcs import` refuse to write into a library that has a remote and is on its
  default branch (`--on-default-branch` overrides), as `kcs tidy` already did.

## 5. Import wizard sequence

Order matters: later steps rely on earlier ones.

1. `F-GITIGNORE`; confirm git gate is clean.
2. `F-DEDUPE` embedded symbols.
3. Decide sourcing per part (defaults from policy D4 / D6):
   common → `F-SWAP`; unique with LCSC number → `F-LCSC-REGEN` or `F-PROMOTE`;
   unique without → `F-PROMOTE`.
4. `F-RELINK-SYM`, `F-RELINK-FP`, `F-FPFIELD`, `F-FIELDS`.
5. `F-LINK`, `F-BOARDONLY`, `F-ATTR`.
6. `F-MODEL-FETCH` / `F-REFRESH` for anything still without a model (parts
   swapped to stock footprints already have stock models).
7. Verify: re-scan; `kicad-cli` ERC + DRC with schematic parity; expect zero P-LINK
   errors, zero P-3D-01, parity issues limited to net renames.
8. Guided step in KiCad: *Update PCB from Schematic* (now safe with default options)
   to adopt KiCad net names; re-fill zones; visual check in 3D viewer.
9. Optional `F-COMMIT` / `F-PUSH`.

## 6. Stock equivalents seed rules (from the Sound Sensor boards)

| Imported | Stock symbol | Stock footprint | Pin/pad map |
|---|---|---|---|
| `R0603` resistors | `Device:R` | `Resistor_SMD:R_0603_1608Metric` | 1→1, 2→2 |
| `C0603` capacitors | `Device:C` | `Capacitor_SMD:C_0603_1608Metric` | 1→1, 2→2 |
| FDV301N (SOT-23) | `Transistor_FET:Q_NMOS_GSD` | `Package_TO_SOT_SMD:SOT-23` | 1 G, 2 S, 3 D — verify per part |
| SM04B-SRSS-TB | `Connector_Generic_MountingPin:Conn_01x04_MountingPin` | `Connector_JST:JST_SH_SM04B-SRSS-TB_1x04-1MP_P1.00mm_Horizontal` | mounting pads → `MP`; signal order to be verified |
| BM04B-SRSS-TB | same symbol | `Connector_JST:JST_SH_BM04B-SRSS-TB_1x04-1MP_P1.00mm_Vertical` | as above |
| 1 mm test point | `Connector:TestPoint` | `TestPoint:TestPoint_Pad_D1.0mm` | `P$1`→`1` |
| 2.7 mm plated hole | `Mechanical:MountingHole_Pad` | `MountingHole:MountingHole_2.7mm_M2.5_Pad` | 2→1 |
| ESD5341N (DFN1006-2) | `Device:D_TVS` | `Diode_SMD:D_SOD-882` | geometry comparison required before offering |

No stock equivalent → promote to home library: SPK0641HT4H-1 (stock
`SPH0641LU4H-1` is a different part), XIAO RP2350 SMD, magnetic 4-pin connector.

## Courtyards that are only an import marker (2026-09-21)

Seen on the Sound Sensor Mic board: KiCad's EasyEDA importer makes a proper courtyard (pads +
0.25 mm) for parts on the FRONT, but leaves parts on the BACK with EasyEDA's 0.5 mm origin marker
on `F.CrtYd` - the wrong side. KiCad's DRC then reports `courtyards_overlap` against parts on the
other side of the board (false) and cannot see real collisions. Promoted to a library (always
front-side up) the marker lands on `B.CrtYd`.

| id | where | finding | fixer |
|---|---|---|---|
| P-FP-13 | board | courtyard is only a marker and/or on the wrong side of the part | F-COURTYARD, F-SWAP |
| L-FP-04 | library | the same, in a library footprint | F-COURTYARD (`kcs courtyards <library>`, or the button on the library's Footprints tab) |

- "Marker" = narrower AND shorter than the pads' extent, with under a third of its area. A
  courtyard a person drew (a connector whose shield tabs stick out) is never touched: on the real
  shared library the first, looser test flagged 12 hand-made footprints; the final one flags
  exactly the 3 imported ones.
- F-COURTYARD draws the importer's own rectangle: pads (+ a fabrication-layer body outline if
  there is one) + 0.25 mm, 0.01 mm grid, on the part's side; silkscreen is not counted. A single
  bare pad with nothing drawn (a test pad) gets the pad itself: nothing is mounted there.
- The preview runs KiCad's DRC on a copy and SAYS which parts then really overlap
  (`FixPlan.courtyard_overlaps`, `fixes.courtyard_note`). It does not refuse: on a dense board
  they are usually meant (Mic board: 4, all test pads placed on the connector's pins), and the
  way to record that is KiCad's own 'Exclude this violation'.

## What an EasyEDA import leaves in the schematic (2026-09-22)

Seen on both Sound Sensor boards: ERC reported 2 errors + 15 warnings, none about the circuit.

| id | where | finding | fixer |
|---|---|---|---|
| P-SYM-06 | project | embedded symbol has no electrical pin types (every pin Unspecified, as imported) | F-PINTYPES |
| L-SYM-05 | library | the same in a library symbol | F-PINTYPES (`kcs pintypes <library>`, or the button on the library's Symbols tab) |
| P-ERC-02 | project | power nets with nothing ERC counts as their source | F-PWRFLAG |

- **Pin types** (`pintypes.py`): passive-prefix parts (R, C, L, D, Q, J, CN, TP, H, SW ...) get
  passive pins whatever the import said (a capacitor arrived with "input"). Other parts are
  touched only when EVERY pin is Unspecified, and get types from their pin names (VDD/GND ->
  power input, VOUT -> power output, CLK/EN/CS -> input, DATA/TX/INT -> output, SDA/GPIO/D+ ->
  bidirectional, NC -> no connect); an active-low mark, a stacked-pin suffix (`SW_1`) and a
  prefix (`SPI_CLK`) are seen through. Names that say nothing are listed and left for the
  person. The library copy the symbol came from gets the same change (unless its repo is on
  its default branch), so schematic and library still match - KiCad's `lib_symbol_mismatch`
  stays quiet. Never touches power symbols or derived (`extends`) symbols.
- **PWR_FLAG** (`pwrflag.py`): KiCad's ERC counts only a *power output* pin as a power net's
  source (checked in erc.cpp and reproduced with KiCad's own VCC/C/GND: it is by design, not
  an import fault). A board fed through a connector has none. The fixer runs ERC + the netlist
  on a temp copy with every other edit applied, reads which nets ERC calls undriven, and puts
  one `power:PWR_FLAG` on each, at the net's first power symbol on the root sheet.
- Both are in DEFAULT_FIXERS. Real result on the Mic board: ERC clean.

## Findings from the catalogue (L2, 2026-09-23)

All from `catchecks.py` over `catalogue.py` (every entity in the configured libraries with a
*logical* and a *style* signature, and every use by every known board). Every one of these
REPORTS; none names a fixer. "Used by no known board" always means the boards the app knows
about - other boards exist, so nothing is removed on that basis (a person's decision, later).

| id | where | finding |
|---|---|---|
| L-DUP-01 | across | the same symbol / footprint / model kept in several places (no logical difference; says if style differs); who uses which copy |
| L-DUP-03 | across | two DIFFERENT things share a name - the pin/pad-level difference spelled out (`signatures.compare`); a board gets one or the other by nickname |
| L-DUP-04 | across | the same thing under different names; for imported one-symbol-per-part-number libraries it says so and points at KiCad's one-symbol-with-a-value way |
| L-DUP-05 | across | a footprint of yours identical (pads, courtyard, type) to one of KiCad's own (stock signatures cached per folder, ~20 s once) |
| L-DUP-02 | across | a project's own library table registers a nickname that hides the global entry |
| L-REG-03 | across | a KiCad library-table entry whose path is missing, variable undefined or disabled; ERROR when a known board uses it |
| L-ORPH-03 | library | per sub-library: N of M used by no known board (with the number of boards known) |
| L-EMPTY-01 | library | nothing in the sub-library is used by a known board and every entity exists identically elsewhere - a retirement candidate, later, by decision |
| L-STOCKCOPY-01 | library | a .pretty that is a copy of an old KiCad stock library (KiCad-5 model paths and/or identical-to-stock footprints in at least a third of a folder of 5+); lists the stock equivalents and what known boards use |

Identity (decision 1 in PLAN-LIBRARIES.md): logical = pins (number, name, type) + named
footprint; pads, keepouts/zones, courtyard, type attributes, net-tie groups; model geometry. A
footprint with no pads (a logo) or a symbol with no pins is its drawing. Everything else is
style. The old name-only L-DUP-01 (`libchecks.check_duplicates`) is gone.

## Project overrides (L4, 2026-09-24)

| id | where | finding | fixer |
|---|---|---|---|
| P-OVR-01 | project | this project holds its own version (`Local:X`) of base part `Nick:X`: identical now (could be dropped) / differs (style or logical, spelled out) / WARNING the base has changed since the override was taken; the recorded reason is shown | F-FOLD-BACK, F-DROP-OVERRIDE |

Fixers: F-OVERRIDE (take one), F-FOLD-BACK (make it the base's version for every board),
F-DROP-OVERRIDE (return to the base). Ledger: `<project>/lib/kcs-overrides.toml`.

## Policy (L5, 2026-09-24) - read from `kicad-library.toml`

| id | where | finding | fixer |
|---|---|---|---|
| L-MAN-01 | library | no manifest | F-MANIFEST (propose, edit, write) |
| L-LAY-01 | library | a sub-library whose entities belong in a manifest target | F-CONSOLIDATE (one plan per sub-library) |
| L-DEP-01 | library | a known board uses a lib id the manifest deprecates | (relink, via Resolve) |
| L-USE-01 | across | a board uses a personal library's part when a base library holds the same thing | F-MERGE into the base (Resolve) |

## RoHS: what is listed for the parts of a board (2026-09-29)

The user asked for a check that every component on a board is RoHS compliant, and if possible a
suggestion of what could replace one that is not. Built as `rohs.py`, `partfields.py`,
`ui_rohs.py` (project page, tab **RoHS**), `kcs rohs <project> [--refresh] [--md F] [--json]`
(exit 0 every part listed, 2 some not, 3 some could not be checked).

**What the tool can know.** It asks LCSC's shop for each different part number (no account),
and JLCPCB's assembly parts list for a number LCSC does not sell. "Listed as RoHS" is the
supplier's declaration, "certificate on file" means the distributor holds one. The tool says
what is listed; it never says a board *is* compliant.

| Result | Meaning |
|---|---|
| listed as RoHS, certificate on file | the distributor flags it RoHS and holds a certificate |
| listed as RoHS, no certificate on file | flagged RoHS; nothing to download as proof |
| NOT listed as RoHS | the distributor knows the part and does not flag it RoHS -> replacements are looked for |
| neither LCSC nor JLCPCB knows this number | the number on the symbol is not theirs (or is mistyped) |
| no part number on the symbol | cannot be checked - give the part a number |
| could not be reached | network; nothing recent kept on disk |

- **Part numbers** are read from whatever the field is called (`partfields`): names are
  compared without case, spaces or punctuation. On the user's boards this took "no number" from 441
  of 756 parts to a handful ("JLCPCB Part #", "LCSC Part No", "Mfr Part #", "MFP", "MFN").
- A part with only a maker's number is looked up by an **exact** match of that number.
- **Left out and named**: test points, bare solder pads, mounting holes, fiducials, copper
  jumpers, net ties, logos, anything kept out of the BOM, anything on the board with no symbol.
- **Replacements** (only for a part not listed as RoHS): the same category and package,
  listed as RoHS, in stock, and the same in everything that decides fit and function - pin
  count, rows, positions, pitch, channels, and the value (resistance, capacitance, inductance,
  frequency). What else differs is said ("Tolerance: +-5% (was +-1%)"). Candidates for a person
  to check against the datasheet, never a drop-in promise. Nothing is changed on the board.
- **Kept on disk**: every answer for 30 days (`<cache>/rohs/<number>.json`, only the fields
  used), and the last report of each project, shown with the day it was asked.
- First run over 11 boards, 273 different parts: 246 listed as RoHS, none listed as not RoHS.

Not covered: REACH, halogen-free, RoHS exemptions, the PCB and solder themselves, and parts
bought elsewhere than LCSC / JLCPCB (DigiKey, Mouser and Nexar need an account and a key).

### RoHS: a certificate is required; the dashboard shows it (2026-09-29, later)

The user: "we are going to need to have components with certificates". So:

- **Policy** `[rohs] certificate_required = true` in the local config (default on; a switch in
  Settings). With it, "listed as RoHS, no certificate on file" is a finding, the verdict is
  "no certificate" (amber), and such a part is offered replacements that DO have one.
- **Dashboard**: a **RoHS** column on the projects table - green "all certified", amber
  "n no certificate / n unchecked / out of date", red "n not RoHS", grey "not checked". It is
  read from the last check kept on disk; nobody is asked anything during a scan.
- **Issues** (from the last check): P-ROHS-01 error *not listed as RoHS*; P-ROHS-02 warning
  *listed, no certificate on file*; P-ROHS-03 warning *cannot be checked* (no number, or a
  number neither distributor knows); P-ROHS-04 info *not checked yet* / *the parts changed
  since it was checked* (`rohs.parts_key`: the bought parts and their numbers).
- Today's policy is applied to a kept report, not the policy of the day it was asked.
- First run with the policy, 11 boards: 245 different parts listed, 189 with a certificate,
  56 without; 37 of those 56 have a certified candidate of the same kind, package and value.

## One name for each distributor's part number (2026-09-29, name changed 2026-10-27)

The user: standardise on **`LCSC Part #`**; **`Mouser #`**, **`Farnell #`** where LCSC does not supply.
`fieldnames.py`; the numbers themselves are never changed. The standard was `LCSC #` until
2026-10-27: a counter board's first JLCPCB order went out with an empty LCSC column, because
the Fabrication Toolkit plugin reads board fields called `LCSC Part #` (then `LCSC`, `JLC`,
`MPN`) and never `LCSC #` - JLCPCB's own BOM header is `LCSC Part #`, so that is the name now.

| Id | Sev | What | Fix |
|---|---|---|---|
| P-FIELD-01 | W | a part number field under another name than the standard | F-FIELDNAMES |
| P-FIELD-02 | W | two part number fields of one part disagree (`LCSC Part #` says one number, `LCSC #` another) - a person decides | - |
| L-FIELD-01 | W | the same in a library symbol | F-FIELDNAMES (library card) |

**F-FIELDNAMES** renames the field in the schematic's symbols, in their embedded library
copies, and on the board's footprints (so *Update PCB* finds nothing to change); for a library,
in every symbol file, a `.kicad_symdir` included. It is one of the default improvements.

- Names are matched without case, spaces or punctuation: "LCSC Part No", "LCSC #",
  "JLCPCB Part #", "LCSC", "Mouser Part Number", "element14" ...
- EasyEDA's pair **"Supplier Part" + "Supplier"** is read by who the supplier is: LCSC ->
  `LCSC Part #`, Mouser -> `Mouser #`, Farnell / element14 / Newark -> `Farnell #`; the "Supplier"
  field is then removed, because the field's name says it. An unknown supplier is left alone.
- A field named like an LCSC field that does not hold an LCSC number (C + digits) is left alone.
- The same number twice (standard name and another): the other goes. Different numbers: both
  stay and P-FIELD-02 says so.
- The maker's number and name ("MPN", "Manufacturer Part", "MFP" ...) are read under any name
  but NOT renamed: the user asked for the distributor fields. Easy to add if wanted.
- Dry run on the user's boards: six spellings in use, 715 parts to rename over 11 boards and 23
  library symbols, nothing in conflict.

### RoHS: Mouser as a third source (2026-09-30)

The user got a Mouser Search API key. `parts/mouser.py` asks `search/partnumber` (exact match, a
Mouser number or a maker's number); `rohs.lookup_mouser` keeps the answer 30 days.

- **Who is asked, until one knows the part:** LCSC / JLCPCB by the LCSC number; Mouser by the
  Mouser number; LCSC by the maker's number; Mouser by the maker's number.
- **The key** is read from `KCS_MOUSER_API_KEY`, else `[mouser] api_key` in the machine-local
  config, else a hand-written `config.local.toml` (in the config folder or beside the tool;
  `name = "value"` and `name: value` are both read). It travels in the request only: never in
  the cache, a report, a log or an error message. Settings says where it was found and its
  last four characters. Tests cannot see the user's key (`KCS_SECRETS_FILE`).
- Mouser's limit is 30 calls a minute and 1000 a day: calls are spaced 2.1 s apart.
- Mouser's API states a RoHS status ("RoHS Compliant", "... By Exemption", "Not ...") and
  says nothing of certificates, so a Mouser answer is *listed as RoHS, no certificate on
  file (Mouser states: RoHS Compliant)*. A part the distributor knows but states nothing
  about is its own result, *states nothing about RoHS*, not "not RoHS".
- Replacement candidates still come from LCSC only (Mouser's answer has no parameters to
  match on).

## Another part in a part's place, proved before it is made (2026-09-30)

The user: "When an alternative is suggested it would be great if the change can be automated and
checked all the way through the ERC / DRC and to the gerber generation check".

**F-REPLACE** (`replace.py`): for the chosen references, in the schematic and on the board,
the distributor's number, the maker's number, the maker and the datasheet become the new
part's. The symbol, footprint, value and wiring are not touched. The number goes in the field
that held it, whatever that field is called (renaming is F-FIELDNAMES' job); a missing field is
added hidden, laid out like the Datasheet field. A number of ANOTHER distributor on the part
described the old part: it is removed, and the plan says so.

**The proof** (`proof.py`, usable for any plan): the project is copied to a temp folder, the
plan's edits are written to the copy, and then

| What | How | Stands in the way when |
|---|---|---|
| ERC | `kicad-cli sch erc` on the project and on the copy | the copy has more ERRORS |
| DRC | `kicad-cli pcb drc` with schematic parity, both | more errors, or more parity findings |
| What is manufactured | the outputs recorder (G1) on both, compared file by file (G2) | a gerber, drill, placement or board-netlist file differs (for a change that must not alter the board) |
| What else changed | the same comparison | never - it is shown: "R3: Manufacturer Part: X -> Y" |

The real project is only read; the copy and its recordings are deleted; the project's own
recording history is not touched (`outputs.record(home=...)`).

**In the dashboard**: on the RoHS tab every suggested part has *Use this instead...*. It is a
job like every improvement: worked out and proved in the server, then *Can be made* with the
proof listed, or *Cannot be made yet* with what stands in the way; *Make it* writes with an
undo copy and checks RoHS again. `kcs replace <project> <refs> <LCSC number> [--apply]`.

Trial on the real sound-main, R3 (100k, no certificate) -> YAGEO RC0603FR-07100KL:
ERC 56 = 56, DRC 1 = 1, parity 0, all 12 manufactured files the same, the netlist names the
four changed fields; 12 s.

## What KiCad's "Update Symbols from Library" undoes (2026-10-08)

Seen on sound-main: after F-SWAP (board footprints to KiCad's stock ones) and F-STD
(the standard parts' numbers on the instances), the user ran *Update Symbols from Library* in the
schematic and *Update PCB from Schematic*. Every instance was still LINKED to the old part's
library symbol, so KiCad copied that symbol's fields back onto it - the old part numbers, and
its `Shared:C0603` Footprint field, which the PCB update then put back on the board. On the
same day, F-ATTR gave the USB-C receptacle `through_hole` on the board while its library copy
had no type at all; KiCad's DRC compares the type too, and reported the board's copy as not
matching its library (`lib_footprint_mismatch`).

The rule: **a board carries copies; the library is what KiCad goes back to. An improvement
that leaves the two disagreeing is undone by the next update.** So:

| id | where | finding | fixer |
|---|---|---|---|
| L-FP-05 | library | footprint has no SMD / through-hole type | F-ATTR (button on the library's Footprints tab, `fixes.plan_library_types`) |
| L-SYM-06 | library | symbol's Footprint is an imported copy of one of KiCad's stock footprints (the F-SWAP rules), and every pad carries the same number at the same place | F-SWAP on the symbol's Footprint field (button on the Symbols tab, `fixes.plan_library_swaps`); pads numbered differently: INFO only, swap on each board |

- **F-ATTR on a board** now follows the library: the library copy's type when it has one; a
  type set in the library file too (the plan edits it, the undo copy covers it) when the
  library copy is one of the user's and has none; the library's "left out of the BOM and the
  placement file" flags when that is what it says (KiCad's own test points); and a skip when
  KiCad's read-only library copy has no type. A part with any SMD pad is SMD, even with
  through-hole tabs (a USB-C shell) - as KiCad's own library and the user's mark such hybrids.
- **F-STD** now RELINKS each instance to the standard's library symbol: `lib_id`, the
  schematic's embedded copy (the old one pruned when nothing uses it), and the fields the
  library symbol carries (Footprint, Manufacturer Part, Manufacturer, LCSC Part #, Standard,
  Description) - exactly what *Update Symbols from Library* would leave, so it then changes
  nothing. Reference and Value (the board's spelling of the value) stay the instance's own.
  Only when the library symbol's pin numbers cover the instance's; otherwise, and when no
  library symbol exists yet, the fields-only change is made and the plan SAYS the update
  would undo it.
- **F-STDMARK** (`kcs standards mark`) also puts the list's footprint in the symbol's
  Footprint field: ESD5341N-ES pointed at `Shared:DFN1006-2L-RD`, SK6805-EC15 at an
  unregistered `Shared_Opto:` nickname.
- The proof cannot apply library edits to its copy (they are outside the project): its line
  says so, and the copy's DRC sees the libraries as they are now.

### ... and what a relink must check first (2026-10-11)

The user ran the relinking F-STD on sound-main. The standards' new symbols had been cloned
from siblings "of the same kind": the 100nF and 4.7uF ones had pins 10.16 mm apart where the
parts they replaced had 7.62; the 10k and 100k ones lay horizontal where the old ones were
vertical; the 0R one had pins 1 and 2 the other way round. Relinked, 39 pins came off their
wires (ERC `pin_not_connected`), two 0R links swapped their nets, and KiCad's clean-up on the
next save merged the now-unbroken wires (121 -> 109) and dropped 22 junctions - so putting the
drawing right afterwards did NOT reconnect them: the junctions were gone. Repair: the sheets
from the undo copy (the state before the run), the five symbols redrawn, the run again.

- **`same_drawing`**: a relink happens only when every pin of the instance's own symbol is at
  the same place, pointing the same way, under the same number, in the standard's symbol.
  Otherwise the fields are set and the plan SAYS the symbol is drawn differently.
- **`template_for` prefers the predecessor**: the symbol of the part a standard replaced
  (`previous = [...]` on the entry, or a retired part naming it as successor) is cloned first;
  footprint / package / kind matches come after. The list now records `previous` for the
  eight passives that replaced the user's UNI-ROYAL and Samsung parts.
- **`kcs standards redraw <library>`** (`plan_redraw`): a standard's symbol redrawn from its
  predecessor's when the two are drawn differently; name, numbers, maker, description and
  mark kept. Used once, on the five.
- **F-FPFIELD** also follows a board footprint that F-SWAP moved to KiCad's stock one when the
  schematic field still names the imported copy (C13/C14 after the user's Update Symbols); and
  F-STD puts the library symbol's fields (Standard, Description, ...) on the board footprint
  too, so KiCad's schematic parity has nothing to say about them.

## Stage 1: the libraries made sound before any board (2026-10-17)

PLAN.md §6.4: libraries and tools first, then one board at a time. Found and built on the
way:

- **L-SYM-01 reported every stock footprint as "does not resolve"** - 43 of Kicad-Libs' 74:
  the check's branch for state `stock` fell through to the failure case. Fixed, with a test.
  The resolver now also says what is really wrong: state `bare` (the field names a footprint
  of this library without its nickname - 23 symbols in Kicad-Libs, unplaceable in KiCad) and
  `renamed` (an old nickname of a sub-library since consolidated: `Shared_Mechanical:X`).
  Both are cleared by **F-FPFIELD on a library** (`fixes.plan_library_footprint_fields`,
  `kcs libfix fpfields`): `Nick:Name` from the one registered `.pretty` that holds it.
- **`kcs libfix types | fpfields | stockfp | fieldnames`**: the library-side planners that
  only had dashboard buttons (`plan_library_types`, `plan_library_swaps`,
  `plan_library_field_names`) from the command line, leaving `keep` / `later` sub-libraries
  alone; `plan_library_types` now skips unlisted footprints (exclude from BOM and placement),
  as L-FP-05 does.
- **L-STD-01..07** (`standards.library_issues`, on every library scan): every standard the
  library's list names is a sound library part - 01 no symbol anywhere (F-STDSYM); 02 not
  marked, or fields disagree with the list (F-STDMARK); 03 its footprint does not resolve in
  KiCad; 04 drawn differently from the symbol of the part it replaced (the 2026-10-11 lesson,
  before a board is relinked; `kcs standards redraw`); 05 a symbol wearing the mark that no
  list names (F-STDMARK takes it off); 06 its own footprint has no 3D model; 07 the list
  conflicts with another library's or cannot be read. Kicad-Libs: 0 findings on 34 standards.
- **Waivers** (`waivers.py`, `kcs waive`): `[waived]` in `kicad-library.toml` or
  `kicadsanity.toml`, `"CHECK target" = "why"` (`*` = every target). A waived finding stays in
  the list as a note (`evidence.waived`, `evidence.was`), is counted as `waived` in the summary
  rather than under its severity, and travels with the library or project in git.
- Dropped from the fixer lists: F-SET-FP (never existed). L-SYM-02 has no fixer.
- Real libraries: MyKiCadLibrary restructured (manifest, split to `Symbols.kicad_symdir`,
  models embedded, footprint type, field names, footprint nickname); Kicad-Libs: 23 Footprint
  fields completed, 2 car footprints given their 3D model (`kcs model add` from the loose
  files in `Shared_Housings_Misc.pretty`). The DRB8_1P6X2P4 STEP renders standing on edge
  in every candidate placement - left for a person. On the user's decision: the vendor download
  folder in MyKiCadLibrary, three empty one-file stubs and the two old stock-copy folders
  (Connectors.pretty, TestPoint.pretty) in Kicad-Libs deleted through git; ESP32-D2WD's
  GPIO5 pin renumbered 24 -> 34 (ESP32 datasheet, QFN48 pin definitions). Both libraries
  scan as canonical with no error. Then the 157 footprints no symbol and no board uses, via
  `libview.plan_delete` (the dashboard's *Delete chosen*): Kicad-Libs 395 -> 56 footprints,
  footprints with a model 14 % -> 85 %, 4 symbol-less footprints kept because boards use them.
## Stage 3, first board: VL53L5CX-module (2026-10-17)

The first board run one at a time, with the outputs recorded before and compared after.
The comparison caught two regressions the scan's verification did not, and the board found
six tool faults in all - which is what one board at a time is for:

- **A schematic symbol's reference is in its `instances` block, not its `Reference`
  property.** Four resistors all carried `Reference "R4"` in the property (a copy-paste
  leaves the last-saved value); KiCad shows, and the netlist carries, the instances' R1..R4.
  Everything keyed on the property saw one part: F-STD moved R1 and skipped R2-R4, and
  F-BOARDONLY, finding no symbol called R1, R2, R3, C1 ..., marked nine linked parts 'not in
  schematic' - **they left the placement file** (pos.csv: "C1: removed"). Now
  `project.instance_reference(node, project_name)` everywhere a reference is read from a
  schematic node (`SymbolUse.ref`, F-STD, F-SPECIAL, F-REPLACE, F-FPFIELD, F-SWAP's pin
  renumbering, mounting-hole repair, field names), and F-BOARDONLY never touches a footprint
  linked to a symbol by uuid, whatever the references say.
- **P-LINK-13**: a footprint linked to a symbol by uuid but called something else on the
  board (TP1 / LPN): KiCad's *Update PCB from Schematic* renames it. Was reported as
  P-LINK-05 "symbol has no footprint on the board".
- **A model reference is compared by the model's own name** (`swap._model_name`): KiCad's
  libraries moved from `.wrl` to `.step`, and a library embeds what a board names by path
  (`kicad-embed://X.stp` vs `../lib/X.stp`) - six 0603 parts were held back from a refresh
  by the extension alone. A different model (R_0805 for R_0603) is still a difference.
- **F-REFRESH also for a footprint whose 3D model is missing** when the library's copy has
  one: KiCad's DRC does not compare models, so IC1 (library copy with the model embedded,
  board copy with a dead file reference) was never offered a fresh copy.
- **F-PWRFLAG found nothing** while ERC reported two undriven power nets: KiCad 10 words the
  item "Symbol #PWR01 Hidden pin 1 [...]", the pattern expected "Pin".
- **The outputs comparison called every layer changed** after a board was re-saved by
  KiCad: the same objects in another order (aperture codes renumbered, footprints listed
  anew). `outputs_detail.EQUIVALENT`: a file whose read content is identical counts as
  `same`. What was left on this board was real: part-number fields in the BOM and netlist,
  the logo leaving the placement file (board-only), values spelt with the ohm sign, and the
  GND zone refilled by the worker (one filled region fewer on F.Cu - for a person to look at).
- **P-GIT-01 / F-GITIGNORE, made real** (2026-10-17: the KiCad 5 conversions had
  committed `.history/` - a nested git repository, recorded as a submodule pointer - and the
  backup zips). The check now runs on every project in git, whatever KiCad has made so far:
  `.history/`, `*-backups/`, `*.kicad_prl` (each person's editor state) and `fp-info-cache`
  must be in the repository's `.gitignore` (`gitops.KICAD_IGNORE`,
  `gitops.kicad_ignore_missing`); WARNING when any of it is already committed, with the
  `git rm -r --cached` to take it out. F-GITIGNORE (`fixes.plan_gitignore`, in the default
  improvements) adds the missing lines, keeping what is there. The upgrade script untracks
  what was committed before each commit, and the four repositories whose kicadsanity-tidy
  commits carried the folders were rewritten with `git filter-branch` so they never did
  (CTL-Foot-Distance force-pushed, on the user's say-so).
- **A chosen refresh cannot follow a library that dropped a pad.** VL53L5CXV0GC1 lost its
  duplicate A1 pad in the library (decision); the board's copy had 18 pads, the
  library 17, and the swap worker's rule - every board pad lands on a library pad - refused
  the fresh copy even as a chosen target. The board's pad was removed directly instead. The
  rule should let a *chosen* refresh drop pads the library no longer has, saying which.
- **The placement-file comparison keys rows by reference**, and a board with two `G***`
  graphics pairs them wrongly ("G***: moved 20.6 mm, package Shared_Logo_Small ->
  CTL_Foot_IR" on CTL-Foot, 2026-10-17, where nothing moved). Rows that share a reference
  should be paired by package and position before being called moved.
- Relinking an old nickname (`Shared_Housings_Misc:X` -> `Shared:X`) is `kcs libop
  relink`, which touches every known board; for one board at a time the plan's edits were
  filtered to that project (a `--project` option is the obvious next step).

## Stage 3, second board: photogate (2026-10-17)

Fifty-seven parts, KiCad 10 already. The default improvements (fields, pin types, mounting
hole symbols, PWR_FLAGs, standards' spelling, one part number, refreshes) and four one-board
relinks took it from 2 errors + 37 warnings to 0 + 13, ERC 27 -> 16, DRC 52 -> 44; what is
left is the design's own (isolated labels, silkscreen overlaps). Found on the way:

- **Stage 1 had deleted 42 footprints boards still use.** The "unused" verdict came from the
  catalogue, which resolves a board's `Nick:Name` through KiCad's tables; the boards say
  `Shared_Opto:SK6812Side`, `Shared_Connectors:Lead_Tack_01X04_Round`, nicknames KiCad
  never had, whose folders Stage 1 had folded into `Shared.pretty`. Every such use resolved
  to nothing, 42 footprints read as unused and went in commit 9021301 "Tidied unused
  footprints" (and 3 car symbols the same way in 68301db, which still had copies elsewhere).
  Restored from git; `catalogue.read_uses` now resolves a nickname KiCad does not know by the
  part's name when exactly one known library part has it (two of a name: nothing is guessed,
  and both still read as unused). The deletion followed the user's decision; the evidence it was
  shown was wrong - the same blind spot the 'Used by' column had on 2026-10-02 for a folder
  KiCad knew under another nickname.
- **F-PINTYPES made an addressable LED passive** (reference D: all pins passive, DIN/VDD/
  DOUT/GND alike), and would have retyped the gate of KiCad's own Q_NMOS_GSD (input beside two
  passive pins = typed by a person). `pintypes.plan`: a passive-prefix part is passive only
  when every pin is untyped alike; one with a supply pin AND a signal pin by name is an
  active part in disguise and is typed from its names (connectors, crystals with GND pads and
  TVS arrays with IO pins stay passive, as KiCad draws them); all-passive counts as untyped
  for such a part (Kicad-Libs' four SK68xx LEDs were typed that way).
- **P-STD-07**: the standard part, on its own copy of the symbol (R2, R10: the standard 100R
  on an embedded-only `0402WGF1000TCE_2`, a name that says the wrong package). Only for a
  private symbol - embedded only, or under a nickname KiCad lacks; the standard on KiCad's
  Device:R is accepted (PLAN.md stage 3). F-STD relinks it when `same_drawing` holds; here
  the list's symbol has pins 1 and 2 the other way round, so it is 'cannot be made yet' and
  the finding stays until the symbol is redrawn or the instance changed by hand.
- **L-SYM-02 with a fixer**: a symbol with an empty Footprint field whose library holds a
  footprint of the symbol's own name (SK6812Side, ESP32-WROVER, VCNL4200) -> F-FPFIELD fills
  it in (`kcs libfix fpfields`).
- **`kcs libop relink --project <board>`**: the relink held to one board (the others keep
  their copies until their turn); the library symbols' Footprint fields are always put right.
- **F-REFRESH offered J1/J2 after every refresh**: the missing-model trigger saw the board's
  dead `.step` reference and a library copy with a model - the same dead reference (KiCad
  ships no JST ZH model). The trigger now wants a library model that resolves.
- **"NOT AS HOPED" over P-ROHS-04**: F-STD changed a part number and the 'parts changed since
  RoHS was checked' note appeared; `fixes.FOLLOWS_ANY_CHANGE` keeps such notes out of the
  before/after verdict.
- The second pass (the user: "best guesses, flag the rest") took it to 0 errors + 5 warnings
  (only missing 3D models), ERC 11, DRC 42 with schematic parity clean. Tool faults it found:
  - **A standard symbol drawn the other way round is relinked turned half round**
    (`standards.same_drawing_turned`, `turn_half`): R2/R10's own symbol had pin 1 left, the
    standard's right; 180 degrees commutes with a mirror, so it is always safe. Netlist
    checked pin by pin before and after: identical.
  - **F-PWRFLAG on a net with no power symbol** (`pwrflag.pin_point`): the flag goes on the
    end of one of the net's pins, a power-input pin first (Net-(U1-VDDA) behind FB1). The
    transform (library y up, turn counter-clockwise, then mirror) put 188 of 191 pins on a
    wire end, label or junction.
  - **P-LINK-10 only when the flags differ**: KiCad's own MouseBite symbol sits on a
    board-only Panelization footprint with clean parity; the check now compares what KiCad's
    parity compares (BOM, position files, DNP - `checks.flags_disagree`, `SymbolUse.in_pos`).
  - **P-FIELD-03 / F-BLANKFIELDS**: 358 empty Field1..Field358 on every part, schematic and
    board (the files went from 3.9 + 5.4 MB to 0.3 + 0.8 MB). Also on current-voltage-power
    (42,362) and mini-board (359). Only empty fields of that name go.
  - **Refresh for an external model the library embeds** (J5), with library models judged
    against the library's own embedded files - the first version of the missing-model
    trigger called every embedded library model missing. Model names compare spaces and
    underscores alike (an embedded copy's name has underscores).
  - **The swap worker on a pad-less footprint** (a logo) crashed computing a pad centre; it
    now takes the old one's place and angle. **It also dropped empty fields**, which KiCad's
    parity then reported one at a time (J5: JLCPCB Mfr, LCSC, LCSC #, Sim.Type,
    Supplier Part); it now carries every field across.
  - **A merge in a symbol folder deletes the merged symbol's file** instead of leaving an
    empty library (`libops._remove`).
  - **The outputs comparison**: copper under a renamed net is "net X renamed Y (same
    copper)", not tracks added and removed (KiCad's Update PCB renamed 17 nets); a filled
    outline is the same wherever it starts; empty fields removed by the hundred are one line.
- Library: SK6182Side (typo twin, no board) removed; the 1.2k 0805 on R1/R4 promoted as
  `Shared:RC0805FR-071K2L` with its own numbers (the import had left the 0402 part's);
  every pad-less logo in Shared_Graphics.pretty made board-only and out of BOM and position
  files, as boards place them; KiCad's footprint table row 'Graphics' renamed
  'Shared_Graphics', the name 23 of 24 uses give it (VL53L5CX-module's one logo relinked).
- Left for a person: 3D models for J1/J2 (KiCad ships no JST ZH S4B-ZR-SM4A model), D11/D12
  (SK6812 side LED) and J4 (lead tack); 11 labels on unused MCU pins (ERC isolated_pin_label);
  mouse bites B1/B2 inside H3/H4's courtyards (4 npth + 2 overlap); thermal reliefs on the
  GND pads of D11, D12 and C2 with too few spokes; 33 silkscreen overlaps, mostly between
  the ESD diode pairs D5/D6, D15/D16, D8-D10.

## Stage 3, third board: thermocouple (2026-10-18)

Sixty-two parts, KiCad 10, its standard parts already in (the review of the same day). The
first computer change: the work had moved to another machine that morning.

- **KiCad's own global symbol table was KiCad 9's.** On the new computer KiCad 10.0.0 had
  carried over a table naming `${KICAD9_SYMBOL_DIR}/Device.kicad_sym` and 221 others, where
  KiCad 10 ships folders (`Device.kicad_symdir`). Every stock symbol library was missing in
  KiCad itself: ERC 103 `lib_symbol_issues` on this board alone, 182 on current-voltage-power,
  and 59 P-SYM-02 here. Rewritten from KiCad 10's own template (yes; My Symbols and
  Shared kept; the 7 KiCad 9 libraries KiCad 10 merged - Driver_*, MCU_WCH_CH32* - used by
  no board). ERC 108 -> 5. *Worth a check of its own*: a global table whose stock rows
  name files that do not exist, said once, not per part.
- **F-PWRFLAG and F-HOLESYM read only one-file libraries**: KiCad 10.0.0 on this machine
  ships `power.kicad_symdir` and `Mechanical.kicad_symdir` - "KiCad's power library could
  not be read". `libindex.library_symbol` reads a symbol from either form and
  `libindex.stock_symbol_library` finds the stock one; the PWR_FLAG test, which had skipped
  here, brings its own library in both forms. The four tests that "already failed" on this
  machine (catalogue, three holesym) were this and the table above: 263 pass, none fail.
- **`kcs fix --library-copy REFS`**: the Decisions tab's "take the library's copy" from the
  command line. Seven stock footprints (SOT-23 x4, SOT-23-5, TSSOP-14, LQFP-32) differed from
  KiCad 10's in courtyard and silkscreen only; taken, pads unmoved, DRC unchanged, F.Silkscreen
  the only output changed.
- **`libop relink` of a symbol drawn differently** replaced the board's embedded drawing by
  the library's: Library:SK6805-EC15 -> Shared:SK6805-EC15 would have taken U4's and U5's
  pins off their wires (15.24 mm against 10.16 / 11.43). It now skips such a board ("cannot
  be made yet") with `same_drawing`, as F-STD does. U4/U5 stay on the project library symbol.
- **`libop relink` of a footprint left the board's own library naming the old one**:
  the project's `Library.kicad_sym` still gave SK6805-EC15 `Library:LED_4492`, so KiCad's
  *Update Symbols from Library* would undo the relink. A project-scope symbol library is now
  put right with the board.
- **Not built: a project library's parts are not in the catalogue**, so `libop move` cannot
  promote one; J2's footprint (CONN2x1_YK4410203000G_AMP, pads identical) was copied into
  Shared.pretty by hand, with a provenance entry, then relinked.
- Outputs, before -> after: drill, mask, paste, back silkscreen and every copper outline the
  same; GND fill on both layers equal to a plain refill of the original (937.0298 / 943.5523
  mm2; the saved fill was stale by 0.002 mm2); F.Silkscreen from the seven stock footprints;
  the logo out of the position file (board-only); BOM and netlist: field names and the
  Shared footprint ids. External 3D models now embedded (J3, J4, U4, U5).
- **Finished the same evening, after the user's *Update PCB from Schematic*:**
  - **Update PCB from Schematic took GND off J5's and J6's mounting pads**: the QW/ST JST SH
    footprints have MP pads the board had on GND by hand; the symbol (Conn_01x04) has no MP
    pin, so KiCad's update stripped the net and the GND fill went round them (the IPC netlist
    said it: "net GND: lost J5.MP, J6.MP"). Fixed in the design: `Conn_01x04_MountingPin`
    (pins 1-4 where they were) with MP on GND, the pads back on GND, zones refilled - the GND
    copper equal to the original's. *A check belongs here*: a board pad on a net whose
    symbol has no such pin - *Update PCB* will take the net off - said BEFORE a person runs it.
  - **Fonts**: a KiCad save on a computer without the board's font (Lato) stores the
    substitute's outline, and kicad-cli re-draws such text with whatever font is installed,
    choosing the substitute differently between runs - outputs comparisons cannot be trusted for
    it until the font is installed. With Lato installed the back silkscreen is the original's
    again. *A check belongs here too*: a font the board uses that this computer lacks.
  - Logos: two `G***` references made `G1` / `G2` (hidden, board-only), so the back one could
    be refreshed; U5's DOUT (end of the LED chain) a no-connect - ERC 0.
  - J3 / J4 (magnetic connectors) at the board edge by design (the user): a custom DRC rule in the
    project's `.kicad_dru` lets their pads come to 0.15 mm (they are at 0.2 mm) - KiCad's own
    mechanism, readable, and it still fails if they move closer. DRC exclusions were tried
    first: KiCad keys them by its marker's own position, which no kicad-cli report gives, and
    KiCad's Python cannot run DRC outside the application (an assert in `Pgm()`, then a hang).
  - RoHS: MG0422F-RA's maker's drawing ("RoHS Reach CP65 compliant") held in the library as
    its certificate (`rohs-certificates.toml`, `kcs rohs-certificate`). J2 (HB9500-9.5-02P,
    listed without a certificate) left as it is: Shared holds none.
  - Left: J2's pin-1 circle over J1's pad (silk clipped by the board house). Merged to main
    with the library, 2026-10-18.
  - **Scans kept while nothing changed** (2026-10-19, the user: "bring the scan time down when
    very little has changed"): `scancache.py` keeps each board's scan result, each library's
    catalogue entries and each board's part uses on disk, keyed by a fingerprint of what they
    depend on - sizes and modification times only (no file is read): the board's folder (not
    .history / backups), its git state, every configured library, KiCad's tables and
    variables, KiCadSanity's settings, state and the board's RoHS report, KiCadSanity's own
    code, and whether ERC / DRC were asked for. The dashboard's full scan of 23 boards: 325 s
    -> 18 s when nothing changed (the catalogue alone had been 57 s of it); a changed board is
    the only one read again. `kcs scan --fresh` scans afresh. Library operations that write
    (merge, relink, move ...) still build their catalogue afresh. The dashboard now prints a
    failed scan's traceback in its console window.
  - **Finding a 3D model, from a board's part** (2026-10-19, the user: from SK6812Side on a board
    to the library, "it doesn't sync the list, then I don't know which part I am actually
    finding a 3D model for"): `modelfind.py` and a "3D model for <footprint>" workspace on the
    library page - the part it is for (maker's number, maker, LCSC Part #, gathered from the
    library's symbols and every board's placed parts; SK6812Side: SK6812SIDE-A-S, OPSCO,
    C5378737 from photogate's D11/D12), the footprint list filtered to it, and the sources:
    LCSC's model by LCSC or maker's number (no download, straight to the placement pictures),
    KiCad's own model of the footprint's name, searches on SnapMagic / Ultra Librarian /
    Component Search Engine (Mouser's models) / LCSC / Mouser, then "Use what I just
    downloaded" (the newest STEP or zip in Downloads, a zip unpacked); when every board agrees
    on the part, its numbers written onto the library symbol. The board's part dialog names
    the part ("Find a 3D model for SK6812SIDE-A-S (LCSC C5378737)…") and, for a footprint in a
    board's own library, says why there is nothing to add to. Found on the way: **an empty
    field hid a part number** - 'LCSC Part #' C5378737 beside an empty 'LCSC' read as no number,
    because the names compare alike and the empty one came last (`partfields._pick`): every
    check reading part numbers was affected.
  - **KiCad updates, foreseen** (2026-10-19, the user: KiCad lists every symbol with "OK", marks
    the files modified whatever happened, "I have really no idea what is going on"):
    `kicadupdates.py` says before anyone runs them what *Update Symbols from Library* would
    replace (schematic copies against their library: pins, drawing, fields, footprint
    filters) and what *Update PCB from Schematic* would change, read against KiCad's own
    netlist (values, library links, fields, BOM / position / DNP, pad nets, pin names and
    types; footprint filters and pin names as notes). `kcs scan`, the Projects table's "KiCad
    updates" column and a card on each board. thermocouple: "nothing to change"; the
    commit before the user's KiCad updates: exactly the 6 test points and the J2/J5/J6 notes KiCad
    listed. Every other board has something, as expected of boards not yet through.
  - **P-LINK-14** (2026-10-19, the user's *Update PCB from Schematic* wanted to "Remove TP1
    'exclude from position files'" for TP1-TP6): a symbol and its footprint disagree on BOM /
    position files / do-not-populate. KiCad's schematic parity does not report it; the update
    makes the board follow the symbol - here six bare test pads into the assembler's placement
    file. P-LINK-10 compared these flags only for board-only footprints. Fixed on the symbols
    (`in_pos_files no`). Seen on other boards too: force's 10 test points,
    current-voltage-power's 5 connectors (do-not-populate), sound-mic's 4 connectors, CTL
    boards, robot-main - each for its own pass. The rest of that update is bookkeeping KiCad keeps on
    the footprints (J2/J5/J6 footprint filters and unit data, after their symbols changed).
- Left for a person (before the above): *Update PCB from Schematic* in KiCad (67 parity notes: Datasheet '~' vs
  '', maker's numbers missing on footprints, 4 net names); J2's 3D model (screw terminal
  HB9500-9.5-02P); J3/J4 MG0422F-RA known to no distributor and J2 listed without a RoHS
  certificate; two logos sharing `G***` (one differs from its library copy and cannot be
  refreshed while the reference is shared); 8 copper-to-edge and 2 silk-over-copper DRC
  findings; U5's DOUT (end of the LED chain) wants a no-connect flag.

- **R5**: the one-file symbol library is no longer written anywhere. `promote.Destination`
  is always `<Nick>.kicad_symdir` + `<Nick>.pretty`; the parts intake and promotion write one
  file per symbol; `kcs tidy` keeps only `upgrade-footprints` (its legacy-rescue and
  merge-symbol-files steps are the restructure's `legacy` and `consolidate`). The test
  sandbox library is a symdir, so the end-to-end promotion and import tests run the path the
  real libraries use.

## Changes tried on a copy first, with the fixes for what they bring (2026-10-19)

sound-mic: F-ATTR left J1-J4 (wire pads) out of the BOM and placement file, as their
library copy is - their symbols still put them in, and the scan after the change said only
"More than before - P-LINK-14: 0 before, 4 now". The user: try each change first, assess what it
causes, fix that too if it can be fixed, and offer the change and its follow-ups together.

- `cascade.plan` (used by the dashboard's Improvements and `kcs fix`): the plan is written to
  a copy of the project, the copy scanned before and after; a new finding a fixer settles gets
  that fix planned on the copy as a **follow-up** (`cascade.FOLLOW_UPS` names the fixer where
  the finding lists none: P-LINK-14 -> F-SYMFLAGS, since the change set the board's side on
  purpose), up to three rounds. One plan comes back: each file from as it is now to as it
  ends; `plan.followups` (action, the finding it settles); `plan.consequences`, the new
  findings nothing settles - shown before anything is written. F-SWAP / F-REFRESH /
  F-MODEL-FETCH / F-GITIGNORE are never follow-ups; P-ROHS-04 and P-FP-10 are never counted
  as caused. Library files the plan changes are not on the copy (named in the preview).
  sound-mic as it was: 3 s, F-ATTR x4 plus F-SYMFLAGS x4, nothing left over.
- Unticking a follow-up in the dashboard leaves its finding named as a consequence.
- F-ATTR now says when it leaves a part out of the BOM / placement file that its symbol puts
  in them.
- "More than before" names the parts and what was found: "4 new P-LINK-14 finding(s) (0
  before, 4 now) ... - J1, J2, J3, J4: the symbol and the board disagree: ...".

## What a library part says about itself: Value and Description (2026-10-21)

The user: "many of the records in shared-kicad-library have no value ... I have no idea of, for
instance, the resistance of a resistor". They had one: 164 of 167 symbols carried their part
number as Value (the importers' one-symbol-per-part habit; `standards.make_symbol` did the
same), and the Library tab hides a Value equal to the name. The resistance was in the
Description where there was one ("[STD] 10kΩ"); 76 had none.

| Check | | What | Fixer |
|---|---|---|---|
| L-SYM-07 | W | a resistor / capacitor / inductor / bead whose Value is not a value (its part number), or any symbol with an empty Value | F-LIBTEXT |
| L-SYM-08 | I | no Description, or one that says no more than "[STD] <value>" | F-LIBTEXT |
| L-SYM-09 | E | a pin numbered unlike any pad of its footprint (Update PCB leaves the pad with no net) | - |

- **F-LIBTEXT** (`libtext.py`; the library page's card, `kcs libfix text <library>`, and the
  parts intake on the way in): a passive's Value from the standards list, else the
  distributor's listing, else its description - spelt as F-STD writes it on boards
  (`display_value`: "10kΩ", "100nF"; the list file spells "10k"). Other parts keep their part
  number (an empty Value gets it). The Description: value first, from the listing's
  parameters for passives ("10kΩ ±1% 100mW 0603 Thick Film Resistor", "100nF 50V X7R ±10%
  0603 ceramic capacitor", "3.3uH ±20% 8.5A (Isat 9.5A) 22mΩ DCR 7x6.6mm molded inductor");
  for others the listing's own line (LCSC `productIntroEn`, JLCPCB `describe`, Mouser
  Description, now kept in `rohs.PartInfo.intro`), or - where that line says little - its
  category, up to three telling parameters and the package ("I/O expander, I2C/SMBus, 16 I/O,
  2.3V~5.5V, TSSOP-24"). Hand-written descriptions are kept; a "[STD]" mark stays.
- Not used: JLCPCB's placeholder listings for its own stock ("JLCPCB Assembly", C99000...);
  a listing of another part number; a search on a symbol name that is not a part number
  ("555" found a copper-clad board at Mouser).
- Boards: the Value is per board part and not copied by Update Symbols from Library (nor
  counted by the sync record); the Description is copied (text only - sound-mic's U1
  shows in its KiCad updates).
- shared-kicad-library (branch values-and-descriptions): 75 symbols; 33 left for a person
  (no distributor lists them under the name or number they carry - ATTINY45, STM32F446RE,
  the PIC12/16 families, SK6805 ...).
- The Library tab: a Description column (shortened; the whole line on hover and in the row).
- Not changed after all: boards' "3.3kΩ" next to "10k". F-STD writes the shown form with the
  ohm sign on purpose (2026-10-07); "10k" was left as it was because it already meant
  the same. Both are right; the library now uses the shown form.


## Stage 3, fourth board: force (2026-11-09)

Fifty parts, KiCad 10, no board library of its own (Sync Y3: nothing to adopt). The tool's
part: 1 error + 21 warnings -> 0 + 2; ERC 26 -> 17; DRC 9 -> 5, 0 unconnected. Gerbers and drill
unchanged; BOM and netlist differ in field and footprint names only; the logo left the
position file (board-only). sensor-boards f2a2202. Four tool faults, fixed the same day:

- **F-PWRFLAG would have silenced a ground fault.** The HX717 (U4) has two AGND pins; pin 5
  is on the bridge's E- net alone (J2.3, C8/C9, the regulator divider's R10), reaching GND
  only inside the chip. ERC reports both "power pin not driven" and "ground pin not on a ground
  net" for it; F-PWRFLAG answered the first with a PWR_FLAG on /E-, which hides the second.
  `pwrflag.held_back`: a net whose undriven pin ERC also calls a ground pin off ground is
  "cannot be made yet", with the pin named - a question for the design.
- **F-FIELDNAMES made two fields of one name.** S1 had an empty 'LCSC Part #' beside
  'JLCPCB Part #' C139797; the rename left both, and KiCad's *Update PCB* would have blanked
  the number on the board and added 'LCSC Part #_1' (seen in the foreseen KiCad updates). An
  empty field under the standard name now gives way. No other board or library had been
  left with such a pair.
- **P-LINK-12 missed a mounting hole's position-file flag.** H1/H2's symbols said
  `in_pos_files yes` while the board kept them out; KiCad's parity does not report it and
  *Update PCB* would have put two holes in the placement file. `holesym.flags_differ` now
  counts it, so F-HOLESYM sets it.
- **`kcs rohs` ended in a KeyError** on the verdict "no_certificate" (every part listed, one
  without the certificate the library asks for: U4 HX717): exit code 4 now.

Relinked by `libop relink --project`: U1/U5 Shared_Opto:LED_4492, S1
Shared_Mechanical:SW_SKRPACE010, J3 Shared_Connectors:RTLECS_MAG_2_2_STRAIGHT ->
Shared:; the symbol Library:SK6805-EC15 -> Shared:SK6805-EC15_thermocouple (the
same drawing; Shared:SK6805-EC15 is drawn differently). F-SYMFLAGS on TP1-TP10; a
no-connect on U5 DOUT; `kcs sync record` (31 parts).

Left for a person:
- U4 pin 5 (AGND) on /E- only - join it to GND (the datasheet's reference design ties both
  AGND pins to ground), or flag the net by hand if the board works as built.
- S1: SKRPACE010_ALPS_BUTTON:SKRPACE010 is drawn unlike the standard Shared:SKRPACE010
  (pins elsewhere) - `kcs standards redraw` or leave it; its pins 1/3 are typed bidirectional,
  hence ERC's two pin_to_pin warnings against U3's output.
- KiCad's *Update Symbols from Library* (C6) and *Update PCB from Schematic* (35 parity notes:
  the 'MP' field missing on the footprints, J3's 'JLCPCB Mfr').
- J1's two mounting pads at the board edge (copper_edge_clearance x2) and J2's silk clipped by
  the edge (x3): by design, or a project DRC rule as on thermocouple.
- 11 labels on unused MCU pins (ERC isolated_pin_label).
- U4 HX717 listed as RoHS without a certificate on file.

## Stage 3, fifth board: current-voltage-power (2026-11-09)

102 placed parts, KiCad 10, an isolated measuring side (TMA-0505D U12, CA-IS3020G U2). The
tool's part: 1 error + 47 warnings -> 1 + 3; ERC 52 -> 33; DRC 30 -> 14, 0 unconnected;
83,288 empty `FieldN` fields gone (schematic 7.4 -> 0.7 MB, board 9.8 -> 1.3 MB). Drill and
masks unchanged; copper fills equal to a plain refill of the original (the saved fill was
stale by up to 0.14 mm2 on GND1); BOM and netlist differ in field and footprint names only;
holes and test points out of the position file. sensor-boards e071b8d.

- **F-FPFIELD skipped a footprint named with no library.** J4-J9's symbols said `242431`,
  the board `Shared_Connectors:242431`; P-LINK-03 named F-FPFIELD, which planned nothing -
  it only filled empty fields or followed a stock swap. A bare name that is the board
  footprint's name is now replaced by the board's id (KiCad cannot find a bare name, and
  *Update PCB* would have put it on the board too).
- **`kcs fix --only F-SYMFLAGS` is not the follow-up.** Planned as a follow-up, F-SYMFLAGS
  covered the seven test points F-ATTR had just set; named with `--only` it took every
  P-LINK-14, and made J4-J9's symbols do-not-populate as the board has them (the BOM then
  said DNP). Undone by hand: which side is right is a person's call. Dry-run the exact
  command that is applied.
- F-SWAP's Q6 to stock SOT-23 not taken: Q3, the same AO3401A, is refused by DRC, and the
  pair would have been on two footprints (P-FP-09).
- F-PWRFLAG's four nets checked by hand and right: /Vin and GND1 (isolated side, from the
  connectors), U12's +Vin (through L1), VDDA (through FB1).

Left for a person:
- J4-J9 (banana / screw connectors): do-not-populate on the board, populated by their symbols
  - KiCad's parity reports it and *Update PCB* would make them populated.
- F1: `Library:3588` has four pins for the Keystone 3568's two pad pairs (pins 3 / 4 on the
  nets of 2 / 1 - electrically right, but P-LINK-08 and two net_conflict notes); a two-pin fuse
  symbol would settle it.
- Q3 on its imported SOT-23-3 (stock swap refused by DRC: Q1 gate and +5V tracks).
- U12 TRACO TMA-0505D: KiCad 10 has no 3D model for its footprint.
- The five SK6805 LEDs' GND pins are on -5V (ERC ground_pin_not_ground) - by design.
- 13 unused MCU pins without no-connect flags, one stray no-connect flag; 13 silk-at-edge on
  the connectors; U6's silk over C1's pad.
- KiCad's *Update Symbols from Library* (13 mismatches) and *Update PCB from Schematic*.
- RoHS: 9 parts listed without a certificate on file (R27/R28 with suggested replacements).

## Stage 3, sixth board: mini-board (2026-11-10)

107 placed parts, KiCad 10, ESP32-S3 with USB-C, LiPo charger and boost. The tool's part: 1
error + 53 warnings -> 0 + 17; ERC 86 -> 26; DRC 40 -> 28, 0 unconnected, schematic parity 68
-> 51 (field copies only: *Update PCB* still to run). Pads, drill, masks and silkscreen
unchanged; GND fill equal to a plain refill of the original; BOM and position file lose the
test points, holes and logo; netlist: USB1 back on its nets (below). sensor-boards
e42bb22, shared-kicad-library 058e78b.

- **USB1 was off every wire, from a relink of 2026-10-17** (3197d81, "Added some standard
  parts", before `libop relink` compared drawings on 2026-10-18). The board's own TYPE-C
  16PIN 2MD(073) had pins on both sides; the library's has them all on one. Every USB1 pin
  was unconnected in the schematic, and with it R7/R8 (CC); the board was never updated from
  it, so the copper is right - KiCad's *Update PCB* would have disconnected the connector. The
  scan showed it only as 15 pad-net changes among 168 in the KiCad-updates list and ERC's
  pin_not_connected: *a check belongs here* - a board whose schematic netlist has lost
  connections the copper has, said as an error, not as part of the update list. Fixed with
  the thermocouple pattern: `Shared:TYPE-C 16PIN 2MD(073)_two-sided` (the old
  drawing, the library's fields and pin types); ERC 86 -> 54 on that alone, net conflicts 16
  -> 0. pi-hat has the same fault from the same commit (FOLLOW-UP.md there); sound-main
  and plant-growth use the library drawing and are wired to it.
- **The swap worker refilled zones with KiCad's default rules.** F-REFRESH's fresh copies
  are made by `workers/swap_footprints.py` on a temp copy of the board with no .kicad_pro
  beside it; its zone refill then ignored the project's net classes and the GND fill ran
  over U8's no-connect pads (4 DRC clearance errors, and "DRC would report MORE ... after
  the footprint swaps" pinned on F-SWAP, which was not the cause). `swap.run_worker` now
  takes the project files and puts them beside every pass's copy, under the board's own
  name (`_drc_on_copy` already did). After it, saved fill = refill = the original's.
- **F-PWRFLAG on a net with an output pin trades one ERC warning for another.** U3's
  XC6210 had VOUT typed *output* (+3V3 undriven) and CE *bidirectional* (on VCOMMON); the
  flags made two pin_to_pin warnings. `pwrflag.held_back` now holds back a net with an output,
  bidirectional or tri-state pin and names it. The library symbol fixed (VOUT power output, CE
  input), #FLG01 removed: +3V3 is driven by the LDO.
- F-PWRFLAG's other nets checked by hand: /VCHARGE (D9/D12), BUS_5V (Q2/Q3/Q6), Net-(D1-K)
  (D1), SERIAL_VCC (0R links R15/R20), VCOMMON (diode-OR D10/D11/D13).
- Relinked: footprints J2, U4, U10 from Shared_Connectors / _SOT / _Housings_Misc; D2/D3
  `Shared:LED_SK6805_PLCC4...` (not in the library) -> KiCad's `LED_SMD:` of the same name,
  pads identical; symbols J1, J4, U3, U4, SW1 -> Shared:. S1/S2 refused (SKRPACE010 drawn
  differently, as on force).
- F-SWAP J1 left out: DRC now accepts it, but its MP pin is not on
  `Shared:BM04B-SRSS-TBT_LF__SN_`, so *Update Symbols* would undo it (P-SYNC-03).

Left for a person (mini-board/FOLLOW-UP.md): U3's and U8's Value against the part numbers
bought (TLV75733PDBVR, ESD0524P); U8's NC pins flagged and wired; U4's GND typed power output
(4 pin_to_pin); U2/U7's embedded NCE3401AY-ES (6 pin_to_pin; stock SOT-23 refused by DRC);
U10 READY unconnected; KiCad's two updates; "Have a nice day" on B.Cu over a GND via; 3D
models for U4, U9, U10; J3 with no part number.

## Stage 3, seventh board: pi-hat (2026-11-11)

197 parts (174 bought), KiCad 10: Raspberry Pi HAT with ESP32-S3, USB-C, LiPo charger, I2C mux
and expander, audio amplifier. The tool's part: 1 error + 193 warnings -> 0 + 49; ERC 148 ->
44; DRC 140 -> 25 (all lib_footprint_mismatch), schematic parity 17 -> 0. Pads, drill, masks
and silkscreen unchanged; GND fill (B.Cu, In2.Cu) equal to a refill of the original; BOM and
position file lose the test points and logo; netlist: USB1 back on its nets. sensor-boards
29f835c.

- **USB1 off its wires, as on mini-board** (3197d81): the old drawing was the same pin for pin
  (14 pins, the same places), so USB1 went onto `Shared:TYPE-C 16PIN 2MD(073)_two-sided`
  with the mini-board script; ERC 148 -> 116 on that alone.
- **F-PINTYPES typed only the last copy of a pin drawn twice.** J2 (PicoBlade) has pins 1-2
  in body style 1 and again in a De Morgan body style 2; `pintypes.apply` keyed pins by
  (number, name), so the second copy won and the one in use stayed unspecified (2
  pin_to_pin against U7's outputs, while the fixer said "all 6 pins set"). `apply` now sets
  every pin with the key; J2's two left were set by hand, as the fixer no longer offers a
  part already partly typed.
- F-SWAP left out whole: J5-J13's JST SH with MP (as mini-board's J1, and the plan also
  said the embedded symbol's pins would not be renumbered); U22 alone on SOT-23 while DRC
  refuses U5/U21 would split one part across two footprints (P-FP-09); and DRC gained 5
  silk_overlap.
- Relinked: symbols U3 (the library's XC6210 retyped on mini-board: +3V3 now driven by it),
  U8/U9, J4-J13, J17, SW3, #PWR058 (a bare `GND` lib_id) -> library; refused as drawn
  differently: J2, J3 (RPi_GPIO), U6 (PCA9535), U20 (MMICT3902), S1/S2. Footprints D2-D7 ->
  `LED_SMD:`, U7 / U24 -> `Package_DFN_QFN:` (pads identical; both on B.Cu),
  U11/U12/U19 `Diodes_UDFN-10_1.0x2.5mm` -> KiCad 10's `Diodes_UDFN-10_1x2.5mm` (the same
  pads but rounded: a refresh decision, not made).
- F-PWRFLAG's six nets checked by hand: /PI_5V (the Pi header), /VCHARGE (diode-OR
  D10/D11/D17), BUS_5V and SERIAL_VCC (high-side switches), Net-(D1-K) (D1), VCOMMON
  (diode-OR D12-D14). +3V3 needed none once U3 was on the library symbol.

Left for a person (pi-hat/FOLLOW-UP.md): U3's and U11/U12/U19's Value against the
parts bought (as mini-board), SW3 drawn as 1TS003B-1400 but bought as -1600; GND typed power
output in AP22652AW6-7 and U20 (6 pin_to_pin); NCE3401AY-ES U5/U21/U22 (9); KiCad's two
updates; 25 footprints that differ from their library copy; 3D models for U10/U11/U12/U19/J18;
J3 with no RoHS certificate.

## Stage 3, eighth board: robot-main (2026-11-11)

car skipped on the user's word (2026-11-11). robot-main: 117 bought parts, an EasyEDA import, exempt from
the standard parts (made in volume), so import clean-up only. 1 error + 567 warnings -> 0 +
361; ERC 965 -> 713; DRC 156 -> 151. Netlist connections and BOM unchanged; pads, drill,
masks, paste and silkscreen unchanged; the copper fill is a refill of the original, which was
stale (GND bottom +5.6 mm2 on a refill of the untouched board). robot-main-pcbs b04fd17 (KiCad's own
project-file update committed first, 9bb32db).

- **`kcs fix` planned F-STD on an exempt board.** The scan raised no P-STD for robot-main, but the
  fix plan offered five part changes (10uF/22uF capacitors, D5, R28).
  `_plan_schematic_fixers` now returns before F-STD for a board with
  `[standards] exempt = true`.
- **F-PINTYPES typed wired NC pins 'not connected', and KiCad took them off their nets.**
  TVS1/TVS2 (AZ1045-04F) have pins named NC that carry the I/O lines across the part
  (flow-through layout), wired in the schematic. Typed no_connect, KiCad's netlist dropped
  six connections (ESP32_D_PLUS/MINUS, I2C1_SCL/SDA, SW1_IN, USB_5V): *Update PCB* would have
  taken those pads off their nets. Caught by `outputs compare`, undone. F-PINTYPES now reads
  KiCad's netlist of the schematic as it is, and a pin named NC that is wired is made passive
  (`pintypes.keep_wired`); TVS2's two unwired NC pins still become no_connect.
- F-SYMFLAGS asked for by name (my error: it was not in the plan) makes every disagreeing
  symbol follow the board - here it put C13/C14/R17/R18 and the test points into the BOM and
  took DNP off BAT1/BAT2/R45. On robot-main the schematic is the side that is right; *Update PCB*
  settles P-LINK-14 that way. Undone with the rest.
- `kicadcli.netlist_nets` tested an XML element's truth value (a DeprecationWarning, wrong
  for a `<nets/>` with no children in future Pythons): `iterfind("nets/net")`.
- F-SWAP (65 footprints to KiCad's own, pads within 0.077 mm, +45 silkscreen DRC) left for
  The user on a board made in volume.

Left for a person (robot-main/FOLLOW-UP.md): the F-SWAP decision; USB_5V without a source (USB1
VBUS typed power input, TVS2's IO bidirectional); KiCad's Update PCB (24 BOM/DNP flags, 147
fields); 225 symbols with no library nickname; about 70 pin_to_pin from partly typed import
symbols; 18 parts with no RoHS certificate (mostly UNI-ROYAL 0402 resistors).

## Stage 3, ninth board: sound-main (2026-11-13)

64 parts (53 bought), KiCad 10, two sheets: RP2354A core, USB-C, the microphone board copied
in as a stub. The user asked for the board's own faults to be fixed as well as the tool's part.
ERC 54 -> 0, DRC 4 + 1 unconnected -> 0, parity 0; 0 errors + 13 warnings -> 0 + 3 (RoHS x2,
J1's paste zones). BOM, position file and drill unchanged; board file 4.6 MB -> 1.0 MB.
sensor-boards 11007b9, shared-kicad-library 9caa764.

- **Coincident pads 'did not line up'.** U1's own library footprint (QFN-60, identical pad
  for pad) was refused a refresh: the exposed pad 61 and the paste-only pad at its centre
  sit on the same spot, and `fit()` in the swap worker gave each new pad the *first* nearest
  old pad - the second found it taken and the whole fit failed at every rotation. It now
  takes a free one among pads on the same spot, the same number first; a pad whose nearest
  is genuinely taken still fails, so a shifted fine-pitch part cannot pair with its
  neighbours.
- **A wrong geometry refusal was never forgotten.** 'Do not line up' is remembered as
  permanent (state.json); after `--retry-swaps` fitted U1 the refusal stayed, and every
  scan and plan would have kept saying so. `remember_refused_swaps(..., fitted=)` drops a
  geometry refusal for a swap whose pads did line up. The remembered refusal of a *refresh*
  was also reported as "F-SWAP: KiCad's standard footprint Shared:... was tried before";
  it now says F-REFRESH and "a fresh copy of".
- **Pin types offered for KiCad's own symbols.** P-SYM-06 / F-PINTYPES offered H1-H4
  (`Mechanical:MountingHole_Pad`, pin typed *input* by KiCad) "passive". ERC had nothing to
  say about them, and the change would only have made the board's copy differ from KiCad's
  library (lib_symbol_mismatch). Symbols from a stock library are now left as KiCad types
  them, in the check and the fixer.
- Board faults fixed by hand: U2 pad 5 (+3V3) unrouted, the track 1.5 mm short; #FLG04 (+3V3,
  beside U3's VOUT) and #FLG01 (a second on GND) from the mic-board copy; three wire stubs.
  Library: USB-C 16-pin 2MD(073) pad 12 made pad 1's mirror (it was 4-7 um off and missed
  the hole clearance to its own NPTH by 1.2 um - the mini-board finding); the RTLECS magnetic
  connector's four pins passive (U14's 4 pin_to_pin).

Left for a person (sound-main/FOLLOW-UP.md): KiCad's Update PCB (pin names and types,
footprint filters: notes only); U14 with no part number; U1 with no RoHS certificate; J1's 16
F.Paste zones (a stencil change on four boards); the USB-C fresh copy on mini-board,
pi-hat and plant-growth.

## An EasyEDA board proven against EasyEDA's own files (liquid-sensor, 2026-11-15)

`kcs gerbers <reference> <files or project>` (`gerbercmp.py`): the outputs comparison is KiCad
against KiCad, exact; an import has to be proven against what EasyEDA itself made. Each set is
read as objects, lined up on its own (the shift that lines up most of them: EasyEDA's gerbers
and its drill files use another origin than KiCad's), and matched by place and size within
0.005 mm. Pours and silkscreen are reported, not judged. What the liquid sensor showed:

- **EasyEDA's drill files**: 3.3 digits without a decimal point (`METRIC,LZ`,
  `;FILE_FORMAT=3:3`), Y carried over from the line before, and every via listed twice (in the
  plated-holes file and again in a vias file). A hole counts once.
- **KiCad's custom-shaped pads** are plotted as an outline plus a 1 nm flash at the anchor; the
  flash is not copper. EasyEDA draws some pads as outlines where KiCad flashes them, and both
  tools flash custom pads with their own macros, KiCad at the anchor and EasyEDA at the shape's
  centre (U15's corner pads, 0.019 mm apart): paired by place, shape not compared, and said so.
- **No pours on paste or mask**: there every outline is an opening and is judged. The raw
  import had **lost the paste on 86 pads** - KiCad's EasyEDA importer gives them a -100 mm
  paste margin and moves EasyEDA's paste shape into a zone inside the footprint, which KiCad
  then does not plot. P-FP-04/05 report it and F-PASTE repairs it (78 of 86 back exactly; 8
  0805 pads differ by EasyEDA's own trimmed, 0.08 mm-offset openings).
- Also only in EasyEDA: an exposed strip of track on the bottom mask; only in KiCad: mask
  openings over the two unplated 1 mm holes.

The Stage 3 pass on it (`kcs import`, then `kcs sync adopt` for the import's own footprint
library, then `kcs import` again for the 3D models) found five faults in the tools:

- **The 3D models fetched by `kcs import` were never written.** `wizard.plan_import` rebuilt
  the merged plan field by field and left out `files` (the model bytes), `deletes` and the
  cascade's records: the footprints were linked to 20 `.step` files that did not exist. The
  plan is now a copy of the fixes' plan with the promotion's additions put beside it. In the
  same function, a fix that edits a LIBRARY file (F-ATTR "in its library copy too",
  F-MODEL-FETCH) stopped the planning with a `relative_to` error: only project files are staged.
- **`kcs sync adopt` matched parts in a person's own library.** Every library KiCad knows
  counted as shared, so J1, J3/J4 and three 0603s were matched in 'My Footprints'
  (MyKiCadLibrary), which a Shared board must not depend on. Once KiCad knows the home
  library, only it and KiCad's own are searched.
- **Library symbols kept naming the board's library.** F-PROMOTE writes a symbol with the
  board's Footprint field (here the import's `...-import-fps:R0603`); the adoption then moved
  the footprints and relinked the board and the schematic, but not those library symbols (34,
  ERC `lib_symbol_mismatch`). The adoption now updates them with its own map. A guess by
  name (`kcs libfix fpfields`) is wrong where a footprint went in under another name: U5's
  SOT-23-3 would have been linked to another part's.
- **F-PINTYPES made an MCU pin a power output.** `PC15-OSCX_OUT` fell back to its last word,
  `OUT`, which the regulator-output rule took first. A port pin with what else it does
  (`PA14-BOOT0`, `PA11[PA9]`) is bidirectional; a regulator output is never guessed from a last
  word; a sign is the polarity (`+Vin` was left untyped beside `-Vin`).
- **The swap's DRC warning compared against an unfilled baseline**: "starved_thermal 0 -> 1,
  via_dangling 0 -> 1" were both on the board as imported (DRC with `--refill-zones`). Not
  fixed: the swaps were right, the wording is wrong.

New after the user's look at the board: **F-HIDEVALUE** (in `kcs import` / `kcs fix`). KiCad's
EasyEDA importer shows each footprint's Value - its part number - on the silkscreen, where
EasyEDA hides it: 61 part numbers would have been printed. A Value shown on a silkscreen layer
is hidden, on the board and in its (non-stock) library copy; KiCad's own footprints keep theirs
on the fab layer and are left alone.

Not fixed by the tools, done by hand on the board: EasyEDA's dual op-amp drawn as two one-unit
symbols `U1.1` / `U1.2` on one footprint `U1`, made one two-unit symbol (otherwise Update PCB
adds two footprints); and the bottom-mask strip, put back as two B.Mask lines. Both are worth a
check for the next EasyEDA board.


Found by the user in the 3D view: **through-hole models sunk into the board.** The importer gives a
through-hole model EasyEDA's height of its *lowest point* (the pin tips) as the height of its
*origin*: the B0505S went 4 mm into the board, the BNCs 3.55 mm, the jack 2.7 mm. F-MODEL-ALIGN
kept a through-hole part's height as it found it. It now puts a sunk body's underside on the
board - the body being the model away from the holes, so pins still go through - and leaves a
body above the board alone (spacers). Measured from the geometry only, so a second run changes
nothing. A part meant to sit in a board cut-out would be lifted; none seen yet.

Also by hand: the fiducial `FIDUCIAL-1X2.5-MASK` has a 2.45 mm mask opening but no pad
clearance, so a pour beside it was bared inside the opening (DRC: solder_mask_bridge with GND).
Its pad now has a 0.75 mm clearance, as KiCad's own fiducials do.


## EasyEDA import, second board: robot-proto-a (2026-11-15)

CogPro v0.1, the first 4-layer EasyEDA board. The pass was split so each change to the made
board could be told apart: `kcs import` with every fixer but F-SWAP, `kcs sync adopt`,
`kcs import` again (3D models), then `kcs fix --only F-SWAP --swap-refs 'R[0-9]*,C[0-9]*,L[0-9]*'`.
It found these faults:

- **The importer's pours were not EasyEDA's.** EasyEDA draws a pour as filled areas and then
  clear-polarity areas cut out of them (the clearance round other nets). KiCad's importer kept
  the filled areas and dropped the cut-outs, so the stored GND pour ran over other nets' pads
  and tracks (+126 mm2 top, +182 mm2 bottom): shorts, had it been made. `kcs gerbers` said
  nothing, because every pad, track and hole matched and pours were "not judged". It now
  paints each copper layer's filled areas in file order, cut-outs taken off, on a 0.05 mm grid
  (`gerbercmp.compare_pours`), reports both areas and where they differ, and marks the layer
  DIFFERENT when the second set has more than 5 mm2 of pour copper the first has not. A
  KiCad refill (any pcbnew pass that refills, or DRC `--refill-zones --save-board`) is the
  repair; it is smaller than EasyEDA's pour (islands removed, thermal reliefs).
- **`kcs gerbers` knew two copper layers.** Inner layers (EasyEDA `.G1`/`.G2`, KiCad
  `Copper,L2,Inr`/`L3,Inr`) were not compared, and a 4-layer KiCad bottom is `Copper,L4,Bot`.
  A file's X2 function now places it; its name only when it has none.
- **`kcs sync adopt` wrote the library's half and then refused the board's** ("not written:
  ... uncommitted changes"): 46 footprints were in the library with the board still pointing at
  its own. `fixes.gate(plan)` is what `apply` checks; adopt asks it of the board's plan before
  writing anything.
- **Back-side through-hole pads lost `*.Cu` on export.** Flipping a footprint to the front for
  the library turns `*.Cu` into the board's own copper layers (`F.Cu B.Cu In1.Cu In2.Cu`): no
  inner copper on a 6-layer board, and adopt no longer saw the pads as the board's, so USB1,
  SW3 and J15 went into the library twice (`..._2`). The export worker keeps `*.Cu` for a pad
  that had every copper layer. A 2-layer board never showed it.
- **F-PWRFLAG took one `#PWR?` for another.** A schematic never annotated has every power
  symbol as `#PWR?` (222 here); keyed by reference, the last one (VBAT) stood for all, so GND's
  missing source put two PWR_FLAGs on VBAT and none on GND. `power_symbols` keeps every symbol;
  a reference that is not its own is found by the position ERC gives.
- **New: `kcs fix --swap-refs PATTERNS`** limits footprint swaps to matching parts, so a board's
  footprints can be changed a group at a time and each group's copper changes checked alone.

Not a tool fault, but worth doing first on the next EasyEDA board: the design rules. KiCad's
defaults (0.2 mm track and clearance, 0.6/0.3 mm vias) made 687 DRC errors and refused most
footprint swaps; EasyEDA's own were in the backup's `DRCRULE` (units of 10 mil: 0.16 mm, vias
0.4/0.2 mm). With them in the Default net class and board minimums, 4 swaps of 60 were refused.

Found by the user in KiCad afterwards:

- **Swaps DRC had refused were made anyway, by Update PCB.** F-STD relinked R8/R47 to the
  standard's symbol and with it took the library's stock footprint into the schematic, while
  the board kept the imported one; F-SWAP's DRC then refused the swap. Update PCB from
  Schematic made it, unchecked (R47 now 0.119 mm from I2C1_SDA). F-STD now keeps the board's
  footprint in the relinked symbol, and F-FPFIELD puts a field naming a stock footprint the
  board has not got back to the board's. P-LINK-03 says what Update PCB would do.
- **Models on parts at angles that are not multiples of 90 degrees were never aligned.**
  `modelalign` measured EasyEDA's outlines as a box on the board: for CN1 (-120 degrees) 9.8 x
  10.5 mm round a 7.9 x 8.6 mm body, so the size test failed and the importer's offset stayed,
  the leads ~2 mm off their pads (also LED14, SW3; LED15/LED17 are refused honestly: their
  outline includes the lens). The outline is now measured in the footprint's own axes.
- **Symbol pins numbered unlike their footprint's pads** (TF PUSH pin "9" on pad "CD",
  MAX98357 "1" on ball "A1", from EasyEDA's symbols): Update PCB left the pads with no net.
  Fixed in the library; new library check L-SYM-09 finds a pin with no pad of its number.
- **F-STD left 13 standard resistors on EasyEDA's symbols.** Two causes. EasyEDA's 0603
  resistors stand upright where the standards lie flat (pins as far apart): only a half turn
  was known, now any quarter turn that puts every pin where it was (`turn_to_fit`), fields
  turned back so they read as before (measured with kicad-cli; the half turn used to leave
  their justification mirrored). Mirrored instances get the half turn only. And a symbol of a
  configured library named for another part (Shared:0603WAF1002T5E_1, the import's own,
  adopted) counted as the list's: `off_list_symbol` treats it like the board's own; KiCad's
  Device:R stays accepted. On the board: the same netlist, ERC no worse.
- **New stock rule: YC248 1606 resistor array** -> Resistor_SMD:R_Array_Convex_8x0602 (a
  quarter turn, pad rows 0.1 mm further apart; DRC decides per board).
- **An SMD part with locating pegs was lifted by their depth.** F-MODEL-ALIGN counted only
  plated holes, so SW3 (pegs in unplated holes) got the SMD rule - the model's lowest point,
  the peg tips, on the board: 0.48 mm in the air. Unplated holes now count, so the body (the
  model away from its holes) goes on the board.
