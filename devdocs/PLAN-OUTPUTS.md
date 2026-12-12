# KiCadSanity — Plan: fabrication outputs before and after a change

Status: **proposal for review**, 2026-09-27. Companion to `PLAN.md`, `PLAN-LIBRARIES.md` and
`PLAN-PARTS.md`. Decisions still open are in §9.

## 1. The goal

Every change the tool (or a person) makes to a library symbol, a footprint, a 3D model or a
board is meant to leave the manufactured board the same, or to change it in exactly one known
way. Today the only evidence is the scan (issue counts before and after) and KiCad's DRC. Neither
looks at what the fab house would receive.

The aim: **record what a design would send to manufacture, make the change, record it again, and
show layer by layer what differs** — copper, mask, paste, silk, outline, drill holes, placement,
bill of materials, connectivity — so that a change can be checked against the real output before
it is committed, and a change that should have changed nothing can be proven to have changed
nothing.

Words used in the tool, in the user's model of evaluate → make → done:

- **Outputs**: the set of files a design produces for manufacture (gerbers, drill, position, BOM,
  netlist) plus the numbers that summarise them.
- **Record outputs**: produce a full set from the design as it is now and keep it, with a label.
- **Compare outputs**: two recorded sets side by side, per file: same / changed / added /
  removed, with the differences shown in the terms of that file (a moved hole, a changed value),
  and a picture for the drawn layers.

## 2. What already exists and gets reused

| Need | Already there |
|---|---|
| Run kicad-cli safely (removes the `.kicad_prl` it creates, timeouts) | `kicadcli._run` |
| ERC / DRC before and after, parity | `kicadcli.run_erc` / `run_drc`, `fixes.verify` |
| Undo copy of every file before a write, with a label and time | `undo.begin` / `finish` |
| The result card after an Apply: what was done, where to look, time to commit | `ui.result_card` |
| Which boards use a symbol / footprint (so a library change knows whom to record) | `catalogue` used-by |
| Git state, commit id, the file at a commit (`git show`, `git archive`) | `gitops`, `tests/conftest` |
| Per-project remembered state | `state.py` |
| Machine cache, never in a repo | `modelfetch.cache_dir()` (generalise to `cache_dir()`) |
| Lossless read of boards and schematics | `sexpr` |

What kicad-cli 10.0.1 offers (checked on this machine, 2026-09-27):

| Output | Command | Note |
|---|---|---|
| Gerbers, one file per layer | `pcb export gerbers --board-plot-params` | uses the layers and options saved in the board, i.e. what the person actually plots |
| Drill | `pcb export drill` (Excellon, `--excellon-separate-th` for PTH/NPTH) | also `--generate-map` / `--generate-report` |
| Position | `pcb export pos --format csv --units mm` | both sides in one file |
| BOM | `sch export bom` with an explicit `--fields` list | grouped output is optional; ungrouped rows by reference diff best |
| Netlist | `sch export netlist` (KiCad s-expression) and `pcb export ipcd356` | schematic connectivity and board connectivity separately |
| Board stats | `pcb export stats` | counts: pads, vias, tracks, area |
| Pictures per layer | `pcb export svg --layers X` | for the visual overlay |
| STEP / 3D | `pcb export step` | large, slow; optional (§9) |

Two runs of the gerber and drill export on the Sound Sensor Mic board differ only in the
`TF.CreationDate` / `Created by KiCad ... date` / `; DRILL file ... date` lines. After those
lines are dropped the files are byte-identical. So "unchanged" can be exact, not approximate.

## 3. What a recording is

```
<cache>/outputs/<project id>/<stamp>-<label>/
    manifest.json      when, label, why (manual / before "Fixes" / after "consolidate X"),
                       git commit + dirty files with hashes, KiCad version, export options
    gerbers/           *.gbr *.gtl ... + .gbrjob     (dates stripped at compare time, not on disk)
    drill/             *.drl (+ map, report)
    pos.csv
    bom.csv
    netlist.kicad_net
    ipcd356.d356
    stats.json
    svg/<layer>.svg    one per plotted layer, for the picture
    erc.json drc.json  only when the recording was made with rules on
```

- `<project id>` is the board file's project UUID (`TF.ProjectId` carries the same one), so a
  renamed folder keeps its history.
- The recording is made from the files **as they are on disk**, including uncommitted edits, and
  the manifest says so (commit + list of dirty files with their hashes). A recording of a
  committed state can be re-made at any time from git (§5, phase G5), so the history need not be
  kept forever: keep the last N per project (N in the config, default 20) plus any the person
  pins.
- Everything lives in the machine cache, never inside a repository, unless the user decides otherwise
  in §9.

Time: the probe ran two full gerber + drill exports of the Mic board in a few seconds. A full
recording (all outputs plus SVGs) will be of the order of 5–15 s per board; measured in G1 and
shown in the UI while it runs.

## 4. What a comparison is

Compare A and B, per file, in three levels. Level 1 is enough to answer "did anything change";
levels 2 and 3 say what.

**Level 1 — exact.** Normalise (drop the date lines, normalise line endings) and compare bytes.
Result per file: `same`, `changed`, `only in A`, `only in B`. The summary is what the result
card and the Outputs tab lead with: *"26 output files: 23 same, 3 changed (F.Cu, F.Mask, pos)"*.

**Level 2 — in the file's own terms.** For each changed file, a parser that turns it into rows
keyed by something stable, so the diff is a list of meaningful facts rather than lines:

| File | Rows keyed by | Differences reported as |
|---|---|---|
| Gerber layer | the drawing objects: aperture definitions; flashes / draws / regions with their aperture and coordinates | *n objects added, m removed, aperture D12 changed 1.0 → 1.2 mm*; the object lists come from a small Gerber RS-274X reader (KiCad's dialect only: `%ADD`, `D01/D02/D03`, `G36/G37`, aperture macros kept as opaque text) |
| Excellon drill | tool (size, plated) and hole positions | *tool T3 1.0 mm: 2 holes added at (x, y)*; *T2 changed 0.8 → 0.9 mm* |
| Position | reference | *R5 moved 0.10 mm*, *U2 rotated 90 → 0*, *C7 front → back*, *H1 added* |
| BOM | reference (ungrouped export) | *R5 value 10k → 4k7*, *U3 footprint changed*, *D2 removed* |
| Netlist (schematic) | net name → set of (ref, pin) | *net +3V3 gained U3.4*, *net N$12 renamed* (same members, new name) |
| IPC-D-356 (board) | net name → set of (ref, pin) | the same, as the board sees it: catches a footprint whose pad numbers no longer match |
| Stats | metric | *vias 44 → 46*, *copper area unchanged* |
| ERC / DRC (when recorded) | violation type | counts, as `fixes.verify` already does |

Coordinates are compared with a tolerance (default 0.001 mm, the gerber precision) so rounding
never shows as a change; anything above it does.

**Level 3 — the picture.** For each changed drawn layer, the two SVGs shown one over the other
in the dashboard: A in red, B in green, so what is in both appears dark and what changed stands
out in colour. Zoom and pan in the browser (plain SVG, no server work). Rasterised image
differences are not needed for a first version and are listed in §9.

The output of a comparison is one report (JSON + Markdown, the same as `kcs overview` has), so
the CLI, the dashboard and tests all read the same thing.

## 5. Where it appears

**Manual (G3).** A project page gets an **Outputs** tab:

- *Record outputs now* (with a label box) and the list of recordings: when, label, why, commit,
  whether the working tree was dirty, pinned or not.
- Pick any two → *Compare*. Default pair: the newest against the one before it.
- The comparison: the level 1 summary first, then each changed file as a fold-out with its level
  2 list and, for a drawn layer, the picture.
- Every recording can be deleted from the list; pinned ones are kept out of the "last N" pruning.

**Automatic around a change (G4).** Anything that writes to a board, or to a library that a
known board uses, records outputs before and after, without being asked, when the config switch
`record_outputs = true` (default on; a person who finds it slow turns it off):

- An Apply on a project (Improvements): the "before" recording is labelled with the improvement
  title and made right after the plan is confirmed, the "after" straight after the write. The
  result card gains one line: *"Outputs: 23 of 26 files same, 3 changed — see"* linking to the
  comparison on the Outputs tab. "All 26 same" is said just as clearly, because that is often
  the point.
- A library operation (consolidate, merge, rename, refresh, split, a new part replacing an old
  one): the boards to record are those the catalogue says use the affected entities. The
  Improvement dialog of §"one flow" in `ui_manifest` gets the same line in its Done stage, one
  per board.
- Undo (`undo.undo_last`) records an "after undo" set so the round trip is visible too.

**Against git (G5).** *Compare with the last commit* on the Outputs tab, and `kcs outputs
compare --base HEAD~1` on the command line: the base recording is made from the files at that
commit (`git archive` into a temp folder, as the tests already do), so a baseline need not have
been recorded in advance. This is the answer to "I changed things by hand in KiCad an hour ago,
what did that do to the outputs?".

**Before a commit.** No gate. The result card's "good moment to commit" line gets the outputs
line next to it; the person reads it and decides. This follows the no-toll-gates rule: the tool
shows, the person judges.

## 6. Two things the comparison cannot see by itself, and what is done about them

1. **A schematic or symbol change does not reach the board until *Update PCB from Schematic* is
   run in KiCad.** After a symbol-side change the gerbers are unchanged *and that means
   nothing yet*; the BOM and netlist from the schematic are where it shows. The Outputs tab
   says which side each file comes from (schematic / board) and, when the schematic outputs
   changed but the board ones did not, says: *"the board has not been updated from the
   schematic yet"* — and offers the preview of §6.1 (phase G6), which shows what the update
   would do to the outputs without touching the project. Until G6 exists the line ends with
   *"do that in KiCad, then record again"*.
2. **A footprint library change does not reach a board until the board takes the fresh copy**
   (F-REFRESH / *Update footprints from library*). The same wording, pointing at the refresh
   improvement, which then records before and after itself.

So the useful pairs are: before a library change vs after the boards were refreshed; before an
Apply vs after; a commit vs the working tree; and, with G6, the board as it is vs the board as
the schematic would make it.

### 6.1 Previewing *Update PCB from Schematic* on a throwaway copy (decided 2026-09-28)

The user asked whether the update could be run into a temporary location, the outputs generated
from there, and the update then discarded. Checked on this machine: it cannot be done with
KiCad's own updater — kicad-cli 10 has no update-from-schematic command (its `pcb` group is
`drc, export, import, render, upgrade`) and the pcbnew Python API on the install does not wrap
`BOARD_NETLIST_UPDATER` (the zone filler *is* wrapped, and `export gerbers --check-zones`
refills zones). So the tool does the update itself, on a copy, and lets KiCad judge the result:

1. **Copy** the project to a temp folder (`git archive` for a committed state, a plain copy
   for the working tree). The real project is never opened for writing.
2. **Netlist** from the schematic with `kicad-cli sch export netlist`. This is exactly what
   KiCad's updater consumes: every symbol instance (sheet path + UUID), its footprint id, its
   fields, DNP / exclude flags, and the net on every pin.
3. **Apply it to the copied board** with the tool's `sexpr` machinery — the same work
   F-HOLESYM already does for one part, generalised: link each footprint to its symbol by
   path, set Reference / Value / fields the way the updater does (schematic wins), set the net,
   pin function and pin type on every pad, swap a footprint whose footprint field changed
   (keeping position, rotation, side and locked state — `swap.py` already does this), add a
   footprint whose symbol is new (from its library, parked outside the board outline in a
   row, as KiCad does), remove a footprint whose symbol is gone (only when the person ticks
   it, the same option KiCad offers). Options exposed in the UI are the ones KiCad's dialog
   has: *replace footprints with those in the schematic*, *delete footprints with no symbol*.
4. **Let KiCad judge it**: `kicad-cli pcb drc --schematic-parity` on the copy. Parity clean =
   KiCad itself agrees the copied board now matches the schematic; the preview is trustworthy.
   Parity not clean = the tab says *"the preview could not settle these: …"* with the parity
   findings, and shows no comparison for the board-side files. Never a comparison that might
   be wrong.
5. **Record outputs from the copy** (`--check-zones` so pours follow the new nets), **compare**
   with the recording of the real board, and delete the temp folder. The comparison is labelled
   *"as the schematic would make it"* so it is never mistaken for a recording of the real board.

What it shows a person: after a symbol or wiring change, which layers would change once the
board is updated — a changed pad net shows as a zone-fill difference, a new part shows as an
addition parked at the edge (right: that placement is work still to do), a removed part as a
removal. It does not save the person the Update PCB step in KiCad; it tells them what that
step will do before they take it, and whether the library change they just made is going to
disturb the board.

Where the updater's behaviour is not obvious the rule is: **copy what KiCad does, and prove it
with parity**, not guess. Known corners to test explicitly (each a scratch-copy test with a
parity check): DNP parts, a footprint replaced by one with different pad numbers, net ties, a
symbol whose unit count changed, a sheet moved (path change), a board with a footprint that
has no symbol on purpose (`board_only`).

## 7. Phases

**G1 — record and exact compare (engine + CLI).** `outputs.py`: `record(project, label, why)
-> Recording`, `normalise()`, `compare(a, b) -> Report` (level 1 only), pruning, manifest.
`kcs outputs record <project> [--label]`, `kcs outputs list <project>`, `kcs outputs compare
<project> [A] [B]` (exit 0 same / 2 changed, like `audit`). Export options fixed in one place
(`data/outputs.toml`), overridable per machine. Timing printed.

**G2 — the parsers (level 2).** One small module each: `gerber_read.py` (KiCad's RS-274X
subset), `excellon_read.py`, position / BOM CSV, KiCad netlist and IPC-D-356. Each is a pure
function file → rows, tested on the fixture boards and on hand-made minimal files. `compare()`
gains the per-file detail.

**G3 — the Outputs tab (level 3).** Record, list, pick two, the report, the overlay picture.
Wording per §5. Simulated-user tests.

**G4 — automatic around a change.** Hooks in `apply_fixes`, the library Improvement flow and
undo; the config switch; the line on the result card and the Done stage; boards found through
the catalogue for library operations.

**G5 — compare against git.** Base from a commit; `--base`; the Outputs tab button.

**G6 — the *Update PCB* preview (§6.1).** `netupdate.py`: netlist read (`kicad-cli sch export
netlist` → rows), `plan_update(board, netlist, options) -> FixPlan` on a copy, parity check,
then record + compare from the copy. `kcs outputs preview-update <project>` first; then the
Outputs tab offer when the schematic outputs changed and the board's did not; then the same
line on a library Improvement's Done stage for boards that use the changed symbol. The largest
phase: the updater's edge cases are what take the time, and the parity check is what keeps a
first, partial version honest.

Each phase is usable on its own; G1 alone already answers the question from the command line.

## 8. Testing

- Record the same fixture board twice → level 1 says every file is the same (this is the test
  that the normalisation is complete; a new KiCad version that adds another dated line will fail
  it, which is what we want).
- Scripted changes on a scratch copy, each with the exact expected footprint in the outputs:
  move a footprint 0.1 mm → its copper, mask, paste, silk layers and the position file change,
  nothing else; change a value → BOM and silk; swap a footprint for one with the same pads but a
  different silk → silk only; add a via → drill and copper; rename a net → netlist, IPC-D-356 and
  the gerber net attributes; change nothing but re-save the board in KiCad → all same.
- Parsers: hand-written minimal Gerber / Excellon / netlist files with known contents.
- The real Sound Sensor boards (pinned commit, extracted by `git archive` as today) as the
  end-to-end case, including the before/after around a real Apply on a scratch copy.
- G6: on a scratch copy, run KiCad's *Update PCB* by hand ONCE per fixture and keep the
  resulting board as the expected answer; the tool's update of the same copy must produce the
  same nets on every pad, the same fields and the same footprint ids (positions of new parts
  may differ), and parity must be clean. Then the corner cases listed in §6.1.
- Timing recorded in the test log so a slow export is noticed.

## 9. Decisions (2026-09-28: yes to every proposal below; no grouped BOM)

Everything proposed in 1-8 stands as written. In short: the output set is gerbers (board plot
settings), drill, position, BOM, both netlists, stats and per-layer SVG - no STEP or PDF;
recordings live in the machine cache, last 20 per project plus pinned (`[outputs] keep` in the
local config); automatic recording around a change is on by default with a switch in Settings;
"moved" means more than 0.001 mm; the BOM is ungrouped by reference and the grouped fab BOM is
NOT recorded; pictures are the SVG overlay; the *Update PCB* preview uses KiCad's defaults
(replace on, delete off) and says so.

G1 built the same day: `outputs.py` (record / recordings / find / compare / prune / pin /
record_from_git), `kcs outputs record|list|compare|pin|unpin|forget`. The git baseline of G5
came with it because it was a dozen lines on top of `git archive`.

G2 built the same day: `outputs_detail.py` - readers for KiCad's gerber dialect (pads by
reference and pin, other flashes, track segments, filled regions, nets per layer), Excellon
(holes by size / plating / position), position and BOM CSV (rows by reference), the kicadsexpr
netlist and IPC-D-356 (nets by name -> pins, parts by reference), stats and gbrjob JSON
(flattened numbers). `compare()` reads each changed file again with today's normalisation
(a recording's stored hash is from the normalisation of its day) and attaches the sentences.
Lessons: two exports differ in more than dates - stats.json has a `date`, and IPC-D-356 via
records end in a per-run number; the netlist's own `(date` / `(source` are the two-tab lines
under `(design`, the title block's are deeper and are design content.

`proof.py` (2026-09-30) is the first use of the recorder around a change (G4): any plan can
be applied to a throwaway copy and judged by ERC, DRC with parity and the output comparison
before it is made. Used by F-REPLACE; the other improvements can adopt it the same way.

### The questions as they were asked

1. **Which outputs in the set?** Proposed: gerbers (board plot settings), drill, position, BOM,
   both netlists, stats, per-layer SVG. STEP and PDF left out at first (slow, big, and a
   changed STEP tells little that the layers do not). Add them?
2. **Layers: the board's saved plot settings, or every layer?** Plot settings match what is
   sent to the fab; every layer also catches courtyard / fab-layer changes. Proposed: the plot
   settings for the gerbers, every layer for the SVG pictures.
3. **Where recordings live.** Proposed: the machine cache, last 20 per project plus pinned. The
   alternative is a git-ignored folder inside the project (travels with the repo, visible in
   Explorer, easy to delete). Cache keeps repositories untouched, which the rest of the tool
   promises.
4. **Automatic recording default on?** It adds seconds to every Apply and to every library
   operation that touches used parts. Proposed: on, with the switch in Settings.
5. **Tolerance for "moved".** Proposed 0.001 mm (the export precision). A coarser value would
   hide real sub-0.01 mm shifts from model alignment; a finer one is meaningless.
6. **BOM fields.** Proposed: Reference, Value, Footprint, MPN/LCSC if present, DNP — ungrouped so
   the diff is per reference. Should the grouped fab BOM (quantities) be recorded as well?
7. **Pictures.** SVG overlay in the browser first. Rasterised pixel diff (a heat map of changed
   areas) later, if the overlay proves hard to read on dense boards.
8. **G6 options.** KiCad's dialog has *replace footprints with those in the schematic* and
   *delete footprints with no matching symbol*. Proposed defaults for the preview: replace on,
   delete off (the same as KiCad's defaults) — and the preview says which it used.

Decided 2026-09-28: the *Update PCB* preview is in scope as phase G6, done by the tool on a
throwaway copy and proven by KiCad's schematic-parity DRC (§6.1).
