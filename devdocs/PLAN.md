# KiCadSanity - Plan

Status: **v4.5, 2026-11-11** - v4 (2026-10-17) brought up to date after Stage 1, eight boards
of Stage 3 and the RICPCBs upgrade. v3 (2026-09-18) and the
build-by-build history it carried are in git; the companion plans below keep the detail of
each area. Target **KiCad 10+**, developed on Windows, kept OS-portable. Generic tool: nothing
in the code, defaults or shared files is specific to any person, company or library.

| Companion | Area | State |
|---|---|---|
| [CHECKS-AND-FIXES.md](CHECKS-AND-FIXES.md) | every check and improvement, with what was learned building it | reference, chronological |
| [PHASE0-RESULTS.md](PHASE0-RESULTS.md) | how KiCad 10 files really behave (embedding, pcbnew, lib tables) | done |
| [PLAN-LIBRARIES.md](PLAN-LIBRARIES.md) | catalogue, duplicates, operations, overrides, canonical layout, restructure | L1-L5, R1-R4 built; R5 open |
| [PLAN-PARTS.md](PLAN-PARTS.md) | finding and adding symbols / footprints / 3D models | A-D built; E, F open |
| [PLAN-COMPONENTS.md](PLAN-COMPONENTS.md) | one record per component, every number built from it | C1-C5 built |
| [PLAN-LIBVIEW.md](PLAN-LIBVIEW.md) | a library's parts pictured, who uses them, delete chosen | V1-V5 built |
| [PLAN-OUTPUTS.md](PLAN-OUTPUTS.md) | fabrication outputs recorded and compared around a change | G1, G2, G5 built; G3, G4, G6 open |
| [PLAN-STANDARDS.md](PLAN-STANDARDS.md) | standard parts across boards, feeders | S1-S5 built; S6 half built |
| [PLAN-SYNC.md](PLAN-SYNC.md) | every part synced with a library; board libraries banned; changes on either side flagged | planned 2026-10-18; Y1-Y3 before force |

## 1. Purpose

A single place to keep on top of a growing number of KiCad projects and the symbol /
footprint / 3D-model libraries they depend on, and to make the improvements itself.

KiCadSanity:

1. **Watches libraries** - presence, git state, contents, internal consistency (symbol ->
   footprint -> 3D model), registration in KiCad, whether the library is in its canonical form.
2. **Watches projects** - for every component: where its symbol, footprint and models come
   from and whether the board's copy is the same as the library's; ERC / DRC health; git state.
3. **Manages the relationship between the two** - duplicates, divergence and spread across
   libraries; where a part is sourced from; project overrides; relinking every known board
   when a library changes.
4. **Improves things, when asked** - every improvement is evaluated first, shown, chosen,
   made, and can be undone.
5. **Gets parts in properly** - search by part number or keyword, fetch symbol + footprint +
   model, check and place them, add them to a library.
6. **Keeps the parts themselves sane** - standard field names; what is *listed* as RoHS at
   the distributors; one standard part per common value across boards, with the feeder count
   a pick-and-place run needs.
7. **Proves a change** - fabrication outputs recorded and compared file by file; a part
   replacement judged on a throwaway copy before it is made.
8. **Launches KiCad** on the right file.

Headline use cases, both met on real boards:

- *Add an EasyEDA-imported project; KiCadSanity identifies every issue and sorts them out.*
  One apply takes the Sound Sensor main board to every symbol in the library, stock
  footprints where every pad lines up, clean library complaints and clean DRC parity.
- *A handful of boards built together on a pick-and-place machine share one part per value.*
  `kcs standards` lists, marks, checks, moves boards to the standard set and counts feeders.

### Non-goals

- Not a schematic / PCB editor and not a replacement for KiCad's ERC / DRC (it runs them and
  judges improvements by them).
- Not an inventory, pricing or BOM-costing tool. It carries part-number fields, a standard-parts
  list and the distributors' RoHS listings, nothing more.
- Pre-KiCad-10 files are not analysed; they are upgraded first with KiCad's own converter.

## 2. How it works - what holds

The decisions of v3 (D1-D18) collapsed to what is true today. Where a decision changed, the
change is named.

- **Stack.** Python core + NiceGUI local web UI on `127.0.0.1`. Engine first: everything the
  dashboard does is a `kcs` command, and the tests drive the engine.
- **Improvements, not fixes** (2026-09-21). A change is an *improvement*: evaluated
  ("Check what can be improved", writes nothing) -> *can be made* (plain name, why, exactly what
  changes; the person chooses) -> *done* (say so, offer KiCad, say when to commit) or *cannot be
  made yet* (why, in plain words; edit in KiCad, check again). Fixer ids, "refused", "preview"
  and "plan" are never shown to a person.
- **Undo, not toll gates** (2026-09-20; replaces the git-gated writes of v3). A copy of
  every changed file is kept (last 40 changes); *Undo last change* takes the newest back. What
  still stops a write: the file is open in KiCad; it changed since it was evaluated; the result
  would not parse; a shared library on its default branch. Deleting a file needs it tracked and
  committed, or an undo copy. Git state is shown, never demanded.
- **Jobs run in the server** (2026-09-29). Evaluations and improvements survive a closed
  dialog or a reloaded tab; many entries are done in one go; the page rescans itself afterwards.
- **Unused is not removable** (decision 0, 2026-09-23). "Unused" means unused by the boards the
  app knows. Nothing is removed from a library without a person choosing it; every screen says
  which boards were counted.
- **The library is what KiCad goes back to** (2026-10-08). A board carries copies; *Update
  Symbols from Library* and *Update PCB from Schematic* restore the library's version. An
  improvement that leaves board and library disagreeing is undone by the next update, so
  improvements fix the library and relink, and a relink happens only when the drawings agree
  (`same_drawing`, 2026-10-11).
- **KiCad is the authority.** ERC, DRC with schematic parity and netlists come from `kicad-cli`.
  Geometry (placing a stock footprint, exporting footprints, rendering) runs in a worker under
  KiCad's bundled Python. A footprint change is made on a copy and judged by KiCad's DRC: only a
  new *error* holds it back, and what counts as an error is the project's own severity setup.
- **Standard footprints, not standard symbols** (changes D4). Stock KiCad footprints are swapped
  in only where every pad lands on an old pad; stock *symbols* are never swapped in (their pins
  sit elsewhere, wires would detach). Common symbols are promoted to the home library instead;
  the standard-parts list then says which part number each value should carry.
- **3D models are linked library files, not embedded** (2026-10-27; replaces "3D models are
  embedded", D7). A model is a file in `<Nick>.3dshapes` beside `<Nick>.pretty`, and the footprint
  points at it through the library's path variable (`${SHARED_LIB}/Shared.3dshapes/X.step`),
  named in the manifest so that every computer calls it the same - a board stores the path as
  written. Measured on plant-growth: 28 embedded models were 88% of a 13.8 MB board; opening
  took 0.85 s (0.45 s linked), saving 1.2 s (0.5 s), each KiCad local-history snapshot 1.75 s and
  9.4 MB (0.3 s, 0.35 MB); KiCad keeps embedded data no footprint uses and saves it again
  (GUIDELINES section 2). Stock footprints keep their stock model references. The embedded-file
  reader and the legacy checksum stay: they take embedded models *out* (F-MODEL-LINK) and drop
  data nothing uses (F-EMBED-PRUNE).
- **Canonical library layout**: `kicad-library.toml` (role base / personal, one symbol target and
  one footprint target, where each present sub-library belongs - target / keep / later - and
  deprecated ids, the path variable), one symbol per file in `<Nick>.kicad_symdir`, footprints
  in `<Nick>.pretty`, their models as files in `<Nick>.3dshapes`, everything registered under its
  folder name. Structural checks give a
  verdict; adding parts waits until the library is canonical; the guided *Restructure* gets it
  there step by step. (Replaces v3's `legacy_nicknames` aliases, numbered-variable scheme as a
  user-facing idea and `F-MODEL-PRUNE`: a loose model folder nothing uses is reported, never
  pruned - decision 0.)
- **Registration only adds** rows (and the library's path variable - the manifest's `variable`,
  else a machine-local `KICAD_LIB_n`), with KiCad closed, an explicit yes and a backup.
  `kcs libvar` defines the manifest's variable alone. The one deliberate exception: `kcs table remove|repoint`
  mends a broken row, refused while any known board uses the nickname.
- **Configuration in four places, none of them a shared "workspace" file** (v3's middle layer
  was never needed): machine-local `kicadsanity.local.toml` (libraries, roots, homes, sources,
  Mouser key - never in git); the library's `kicad-library.toml` and `standard-parts.toml` (in
  the library's repo); the project's `kicadsanity.toml` (its own notes to the tool, e.g.
  standards exemption - in the project's repo). Caches, undo copies and recordings live under
  The user's cache folder, keyed on size + mtime, never on path alone; remembered refusals and
  settled decisions in a machine-local `state.json` beside the settings.
- **Field names**: `Manufacturer Part`, `Manufacturer`, and one name per distributor - `LCSC Part #`,
  `Mouser #`, `Farnell #` (changes D12's `MPN` / `LCSC`). Value stays the human value.
- **RoHS is a listing, not a verdict.** "Listed as RoHS, certificate on file" / "no certificate"
  / "not listed" / "could not be checked" - never "compliant". A standard part needs a
  certificate on file.
- **Unofficial endpoints** (EasyEDA, JLCPCB, LCSC) only on a person's action, cached, failures
  non-fatal; vendors that need a login get a "search elsewhere" link and a watch on recent
  downloads.
- **Older files**: `kcs upgrade` runs KiCad's converter on a copy first; nothing else touches a
  pre-10 file.
- **Tests never touch the user's own config, cache or keys**; the real boards are read at a
  pinned commit and never copied into the repository. MIT. Local git repo; GitHub still later.

## 3. The code

```
src/kicadsanity/
  files      sexpr (lossless s-expr parser / targeted editor) · embed · stepgeom
  kicad      kicadenv (installs, lib tables, variables) · kicadcli (ERC/DRC/parity/exports/upgrade) · launch
             workers/ (KiCad's Python: swap_footprints, export_footprints, scratch_board(s))
  look       scan · project · library · libindex · classify · checks · libchecks
             catalogue + signatures (every entity, logical vs style hash, used-by) · catchecks
             structure (canonical verdict) · nicknames · components (one record per part) · libview · pictures
  improve    fixes (plan -> show -> gate -> atomic apply -> verify; undo) · jobs · state (remembered refusals, decisions)
             swap · promote · register · wizard (import = everything as one plan) · modelfetch · modelalign
             courtyard · pintypes · pwrflag · holesym · settle · fieldnames · partfields · upgrade · rename_project
  libraries  manifest · restructure · libops (merge/rename/move/relink/split/consolidate/legacy/register/table) · overrides · tidy · audit
  parts/     search (your libs -> KiCad's -> part repos -> LCSC) · lcsc · repos · intake · place3d · addmodel · render · record · mouser
  judge      rohs · replace · proof (a plan applied to a copy, judged by ERC/DRC/outputs) · outputs · outputs_detail
  standards  standards (list, mark, check, F-STD, special, feeders, candidates, exempt, symbols, redraw)
  shell      cli (every command) · ui + ui_* (dashboard, project and library pages, dialogs) · ui_settings · config · undo · gitops · report
```

Sizes worth knowing: `ui.py` 2.4k lines, `cli.py` 2.2k, `fixes.py` 1.4k, `standards.py` 1.3k;
35k lines in all including 261 tests. 155 check ids across eight modules; 15 improvements run
by default on a project; some twenty more are one-purpose (library, parts, standards, tables).

## 4. What is built, against the purpose

| Purpose | Built | Not yet |
|---|---|---|
| 1 Watch libraries | scan, completeness scores, L-* checks (duplicates, orphans, registration, structure, nicknames, git), catalogue with used-by, Parts tab with pictures and viewer, Usage tab, `kcs lib / libview / usage / audit` | models embedded in footprints are not catalogue entities; stock *symbols* matched by name only |
| 2 Watch projects | one record per component with symbol / footprint / model state and differences in words; Projects table counts as chips that open the parts they count; ERC / DRC on demand; file watching; old-format detection; git lamp + branch | periodic background fetch; ERC / DRC never run unasked |
| 3 Relationship | catalogue duplicates across libraries; merge / rename / move / relink across every known board; project overrides (`Local` library) with fold-back / drop; promotion to the home library; table repair | improvements for the nickname findings (P-TBL-01/02, L-NICK-01/02) - by hand today; a Move action and Resolve entry on the library page |
| 4 Improve | plan -> shown -> chosen -> made -> verified, undo, jobs in the server, remembered refusals tied to the board layout, decisions a person settles; the import wizard as ONE plan; F-SWAP judged by DRC; promote + register; upgrade; rename project | commit / push / pull / clone as improvements (only `tidy --commit` writes to git); a generic per-finding waiver |
| 5 Parts in | `kcs find` over four tiers; add from vendor zip, LCSC number or part repository with checks, pictures and provenance; 3D model placed automatically; F-STANDARD onto a stock footprint when the rules match pad for pad | inbox folder; geometric match against *all* stock footprints; "a symbol on a stock generic with this MPN"; upkeep (newer at source, PR with audit + pictures); keyed vendor APIs |
| 6 Parts sane | standard field names; RoHS from LCSC, JLCPCB and Mouser with replacements of the same fit; standard-parts list merged across libraries, marked symbols, P-STD checks, F-STD with relink, special / exempt, feeders per board and per ticked set, candidates | S6's second half: add / replace / retire on the list from the dashboard, previous / retired bookkeeping, L-STD checks, a log |
| 7 Prove | outputs recorded, compared file by file in the file's own terms, git baseline; `proof` around F-REPLACE and F-STD | Outputs tab; every improvement recorded automatically; *Update PCB from Schematic* previewed on a copy (G6) |
| 8 Launch KiCad | project, schematic, board, folder, KiCad itself | - |

## 5. Where the real libraries and boards stand (2026-10-18, `kcs overview`)

- **shared-kicad-library** (new repository, 2026-10-18: the content of Kicad-Libs'
  `kicadsanity-tidy` tip without its history; Kicad-Libs itself left as it was) is canonical
  (`Shared.kicad_symdir` + `Shared.pretty`, graphics kept apart, `Shared.3dshapes`
  for models boards name by path): 153 symbols, 110 footprints; symbols naming a resolvable
  footprint 71 %, footprints with a 3D model 49 %; 0 errors. It took in old-pcbs' local
  `KiCad_Libs` (19 symbols, 33 footprints, 18 models). Reached as KiCad's `KICAD_LIB_1`. The
  orphan clean-up of Stage 1 had deleted 42 footprints boards still used under nicknames KiCad
  never had - restored (CHECKS-AND-FIXES.md, photogate).
- **MyKiCadLibrary** (renamed from RobKiCadSymbols, 2026-10-18) is canonical: 6 symbols, 3
  footprints, 0 errors.
- **Boards**: 23 in the three repositories, every one now KiCad 10 (the 11 RICPCBs KiCad 5 projects converted
  with `scripts/upgrade_projects.py`; zone refills the only output differences). Through
  Stage 3: **VL53L5CX-module** (0 / 0) and **photogate** (0 errors, 5 warnings - only
  3D models no library has). The two Sound Sensor boards are clean. The rest still carry the
  importer's leftovers (robot-main 423 warnings, pi-hat 105, CTL 91, car 69, current-voltage-power
  52) and the KiCad 5 conversions their link findings (CTL-Foot-Dist 20 errors): the Stage 3
  queue.
- **The boards now live in three repositories** (2026-10-18, history kept with git filter-repo,
  each folder the tip of its old repository's `kicadsanity-tidy` - CTL-Foot-ColourSense: its
  `master`, a colleague's VEML3328 update): **sensor-boards** (8 boards), **robot-main-pcbs** (robot-main),
  **robot-pcbs** (the 12 CTL boards). Folders renamed, project files not; every library
  reference that left a board goes through `${KICAD_LIB_1}`. The old per-board repositories are
  untouched. Unregistered footprint nicknames (`Shared_Connectors:` ...) are settled in each
  board's Stage 3 turn.

## 6. Weaknesses and work still to do

### 6.1 Unfinished in the companion plans

- **Outputs (G3, G4, G6).** No Outputs tab: recording and comparing is CLI only. Only
  F-REPLACE and F-STD go through `proof`; every other improvement is still judged by the scan
  and DRC alone, which was the gap PLAN-OUTPUTS set out to close. The *Update PCB* preview (G6)
  would make the proof honest for schematic-side changes and is the largest open item.
- **Standards (S6).** The list changes only by editing `standard-parts.toml` by hand; no
  add / replace / retire from a candidate, no `previous` / `retired` bookkeeping on the
  dashboard, no log. (L-STD-01..07 built 2026-10-17.) F-STD has been run on every sensor
  board (2026-10-18): none has a non-standard part.
- **Parts (D, E, F).** F-STANDARD only knows the hand-written stock rules; a geometric search
  over every stock footprint would find far more. No inbox folder; the 3D placement cannot be
  nudged in the UI; orientation scoring was never measured over the planned ~20 parts;
  through-hole seating is an unproven heuristic; M-SIZE / M-FIT do not run in the intake path.
  Phase E (is there a newer version at source? open a PR with audit + pictures) and F (keyed
  vendor APIs; Mouser is used for RoHS only) are untouched.
- **Libraries.** R5 - retire the single-file code paths - waits on MyKiCadLibrary becoming
  canonical. Overrides of a *stock* part and of sub-sheets' own tables; Move and Resolve on the
  library page; F-DEDUPE (P-SYM-05 names it on 44 parts; duplicates collapse only as a side
  effect of promotion).
- **Components.** RoHS and the part dialog still read the old `_part_rows`, not the component
  record; the four nickname findings have no improvement.

### 6.2 Promised in v3 and never built - and whether it still matters

| v3 item | Today | Verdict |
|---|---|---|
| Git commit / push / pull / clone with confirmation (D3) | status, fetch, `tidy --commit`; L-GIT / L-PRES findings name F-COMMIT / F-PULL / F-PUSH / F-CLONE which do not exist | still wanted, small: a commit of the last improvement with a generated message is the natural "done" step |
| Periodic background fetch, settings for intervals | fetch on demand | low value; drop or make it a one-line timer |
| Per-finding waivers with a note | `kcs waive` (built 2026-10-17): `[waived]` in the library's manifest or the project's `kicadsanity.toml`, shown as a note, counted apart | done; the dashboard still lists waived findings among the notes rather than in a fold of their own |
| Shareable workspace file | library manifest + project `kicadsanity.toml` carry what needs sharing | drop |
| First-run wizard | Settings dialog | drop; README covers it |
| Sourcing view (multi-select per-part source) | part dialog + import wizard + overrides | drop as a separate view |
| Activity log | jobs panel, `kcs undo` list | partial; fine for now |
| Legacy nickname aliases (D15), loose-model pruning (D18) | `[deprecated]` + relink; L-STR-08 info | superseded by design |
| Symbol swap to stock | never | dropped by design |
| Packaging, user docs, GitHub (D9), synthetic public fixture, second KiCad version | README only; private boards as fixtures | all still open; the first three gate anyone else using it |

### 6.3 Engineering weaknesses

- **Two monoliths.** Every feature lands in `ui.py` and `cli.py`; the `ui_*` split has started
  and should finish (one module per page / dialog, one per CLI area with a registration table).
- **Finding volume.** A board straight from EasyEDA shows hundreds of findings on its Issues
  tab; the import improvement handles them, but the tab itself needs grouping by improvement and
  collapsing by check so a person sees ten lines, not four hundred.
- **The checks reference is chronological and names fixers that do not exist** (F-SET-FP,
  F-MODEL-BORROW, F-MODEL-PRUNE, F-RELINK-SYM/FP, F-DEDUPE, F-GITIGNORE, F-COMMIT...). A generated `kcs checks`
  listing (id, severity, plain name, improvement) should be the reference; CHECKS-AND-FIXES.md
  keeps the lessons.
- **Tests.** 286 tests, ~10 minutes, need an installed KiCad and the private boards; no CI, no
  public fixture. The spike that proves KiCad accepts our embedded files was meant to become an
  integration test run on every new KiCad version and has not.
- **KiCad coupling.** pcbnew's SWIG API (deprecated), the legacy embedded checksum and the
  kicad-cli JSON shapes are all verified on 10.0.1 only. Nothing fails loudly when the next
  version arrives except the tests.
- **Portability is claimed, not verified.** Install discovery, config folders and launchers have
  only ever run on Windows.
- **Dev environment.** uv reaches its managed Python through junctions
  (`cpython-3.14-...` -> `cpython-3.14.4-...`). Windows' Redirection Trust mitigation, which
  every process started under `sshd` inherits, refuses junctions made by a non-elevated user, so
  in an SSH or Remote-SSH session `uv`, the venv's `python.exe` and `kcs` all fail with
  "untrusted mount point (os error 448)" (seen 2026-10-17). Cure: recreate the two junctions from
  an elevated shell (`rmdir` + `mklink /J`), then `uv sync --reinstall`. Worth a note in the
  README beside the trampoline hint.
- **History.** Five commits for five weeks of work; the devdocs carry the history instead.
  Commit per improvement from here on, and keep the companion plans to a status header plus
  what is open, as this file now is.
- **Unofficial endpoints** can change without notice; failures are reported per search but
  nothing tells the person that a source has been dead for a week.

### 6.4 Order of work (2026-10-17: libraries and tools first, then one board at a time)

A flaw in a library symbol or in the standards list is cheap to fix while no board depends on
it and expensive once ten do: the relinking run of 2026-10-11 put 39 pins off their wires
because five cloned symbols were drawn differently from the parts they replaced. So the
libraries are made sound and the tools proved against them before any board is touched, and
boards are then done one at a time, each one's lessons fed back before the next.

**Stage 1 - the libraries are what every board will be relinked to.** (Run 2026-10-17; what
each step found is in CHECKS-AND-FIXES.md under that date.)

1. MyKiCadLibrary through the restructure to canonical - *done (the vendor download folder
   deleted on the user's decision)*; then R5 (retire the single-file code paths) - *done:
   promotion and the parts intake write only into `<Nick>.kicad_symdir`, `kcs tidy` keeps
   only `upgrade-footprints`, and the sandbox library in the tests is a symdir, so the
   end-to-end promotion test now exercises the path the real libraries use*.
2. Kicad-Libs made consistent with the rule of §2: F-ATTR on footprints without a type,
   F-SWAP on symbols whose footprint is an imported copy of a stock one - *done: nothing to
   do once the two old stock-copy folders (Connectors.pretty, TestPoint.pretty, 183
   footprints no board used) were deleted on the user's decision; 23 symbols given the
   `Shared:` nickname their Footprint field lacked (`kcs libfix fpfields`), found because
   the check was wrong about every stock footprint; ESP32-D2WD's GPIO5 renumbered 24 -> 34
   from the datasheet (the one error)*.
3. Every standard checked as a library part, not just a list entry - *L-STD-01..07 built, on
   every library scan; Kicad-Libs: 0 findings on 34 standards*.
4. The parts boards actually use get their footprint and model gaps closed - *done for 2 of
   the 3 car footprints without a model; the DRB8 STEP renders on edge and waits for a
   person; 3 car symbols (SK6812Side, TC118, TX5817) name no footprint - the user's choice*. The
   orphan footprints - *deleted on the user's decision (157 through the library's delete plan, 183
   with the two stock-copy folders; git has them); footprints with a model 14 % -> 85 %*.
5. `kcs audit` against the pre-tidy commit - *run: no pad or pin moved except deliberate pin
   types and names; the three root stubs are gone from the comparison once deleted*; the
   generic waiver with a note - *built (`kcs waive`)*; the Issues tabs reading zero or
   explained - *open: the user's pass with the waiver*.

**Stage 2 - the tools are proved before they run on a real board.**

6. Automatic outputs recording around every improvement (G4): the import improvement and F-STD
   on a board report "fabrication outputs unchanged" or exactly what changed, as F-REPLACE does
   today. Without this, one-board-at-a-time has no evidence beyond the scan and DRC.
7. The *cannot be made yet* path on a relink is exercised on a copy: a symbol drawn differently,
   a footprint with pads renumbered, a part placed twice with rounding differences. Each case
   has a test and a plain sentence in the dashboard.
8. Finding volume on the Issues tab (grouped by improvement, collapsed by check) and the
   `kcs checks` reference, so a board's page is readable while it is being worked on.

**Stage 3 - boards, one at a time, smallest first.** (Started 2026-10-17: VL53L5CX-module
is through - every finding settled and committed; it found six tool faults, fixed the same
day, see CHECKS-AND-FIXES.md under that date. The standards' symbols are drawn unlike
KiCad's Device:R / Device:C, so F-STD sets fields only on boards that use stock symbols -
accepted for now. The same day the RICPCBs KiCad 5 projects were brought to the current
format with `scripts/upgrade_projects.py`, each repository on `kicadsanity-tidy`, outputs
kept as a control before and compared after: all 11 converted and committed, the only
real output differences being KiCad 10's zone refills. photogate is through the tool's
part the same evening - 2 errors + 37 warnings to 0 + 5 (missing 3D models only) - and found that Stage 1 had deleted
42 footprints boards still use under nicknames KiCad never had: restored, and the catalogue
now resolves such uses by name; see CHECKS-AND-FIXES.md.) For each: upgrade if pre-10 -> the import
improvement evaluated, read, chosen, made -> F-STD -> KiCad's *Update Symbols from Library* and
*Update PCB from Schematic* -> ERC / DRC -> outputs compared with the git baseline -> commit.
Anything found goes back to Stage 1 or 2 before the next board starts; the finished board
becomes the regression fixture for the next. Order: VL53L5CX-module (12 parts), photogate,
thermocouple, force, current-voltage-power, mini-board, pi-hat, car; robot-main
last among the KiCad-10 boards (standards-exempt, import clean-up only); CTL, Distance-Sensor
and CTL-Foot after upgrade.

thermocouple through on 2026-10-18: 2 errors + 63 warnings -> 0 + 2 (RoHS sourcing), ERC
108 -> 0, DRC 11 -> 2 silk warnings (J3/J4 at the board edge by a project DRC rule), schematic
parity clean, no board library (PLAN-SYNC Y3), every part recorded, merged; see
CHECKS-AND-FIXES.md.
force through the tool's part on 2026-11-09 (PLAN-SYNC Y1-Y3 built 2026-10-18): 1 error
+ 21 warnings -> 0 + 2, ERC 26 -> 17, DRC 9 -> 5; four tool faults fixed; its open items (U4's
second AGND on E- only, S1's symbol, KiCad's updates) are in CHECKS-AND-FIXES.md.
current-voltage-power through the tool's part the same day: 1 + 47 -> 1 + 3, ERC 52 -> 33,
DRC 30 -> 14, 83,288 empty fields gone; one more tool fault (F-FPFIELD and bare footprint
names). mini-board through the tool's part on 2026-11-10: 1 + 53 -> 0 + 17, ERC 86 -> 26, DRC
40 -> 28, 0 unconnected; USB1 had been taken off its wires by a relink on 2026-10-17 (the same
on pi-hat) and is back on its old drawing; two tool faults (the swap worker's zone refill
without the project's rules; F-PWRFLAG on a net with an output pin). Each board's open items
are in its own FOLLOW-UP.md in sensor-boards. pi-hat through the tool's part on
2026-11-11: 1 + 193 -> 0 + 49, ERC 148 -> 44, DRC 140 -> 25 (library differences only), parity
17 -> 0; USB1 back on its old drawing; one tool fault (F-PINTYPES and a pin drawn in two body
styles). car skipped (2026-11-11). robot-main through the tool's part the same day, import
clean-up only (standards-exempt): 1 + 567 -> 0 + 361, ERC 965 -> 713, DRC 156 -> 151; two tool
faults (F-STD planned on an exempt board; F-PINTYPES typing wired NC pins no_connect, which
took them off their nets); F-SWAP's 65 swaps left for the user. sound-main through on
2026-11-13, board faults fixed too at the user's request: ERC 54 -> 0, DRC 4 + 1 unconnected -> 0
(U2's +3V3 was unrouted), board 4.6 -> 1.0 MB; three tool faults (coincident pads 'did not line
up'; a wrong geometry refusal never forgotten; pin types offered for KiCad's own symbols).
*Next:* CTL, Distance-Sensor and CTL-Foot (robot-pcbs); the user's KiCad updates on force,
current-voltage-power, mini-board, pi-hat, robot-main and sound-main as they get to them.
Photogate's open items, for a
person: 3D models for J1/J2 (JST ZH side entry), D11/D12 (SK6812 side) and J4 (lead tack);
11 labels on unused MCU pins (ERC); mouse bites inside two mounting holes' courtyards; three
starved thermal reliefs; 33 silkscreen overlaps. Work moved to another computer on 2026-10-18
(`kcs settings export / import`, README "Moving to another computer").

**Stage 4 - once the boards are through.** Standards S6 from the dashboard; the Outputs tab (G3)
and the *Update PCB* preview (G6); commit-as-the-done-step; geometric stock-footprint matching;
split `ui.py` / `cli.py`; public fixture, packaging, GitHub.

## 7. Testing

Real boards in place, never copied here: `tests/fixtures.local.toml` names their repository and
the commit holding them as imported; tests extract that commit into a temp folder and skip when
the file is absent. Every improvement test: apply on a copy -> rescan -> finding gone, no new
ones -> ERC / DRC parity not worse. Round-trip property test for the parser over every KiCad
file available. Git operations against throwaway repos. Dashboard pages and dialogs under
NiceGUI's test harness. Tests never read the user's own config, cache or API keys. A small
synthetic EasyEDA import for public regression tests is still to be made.

## 8. Risks

| Risk | Standing |
|---|---|
| KiCad file format / kicad-cli / pcbnew API change | lossless targeted edits; version gate on improvements; worker isolates SWIG; **no automatic check on a new KiCad version yet** |
| An improvement leaves board and library disagreeing | the rule of §2 and `same_drawing`; proof around F-STD; **most improvements are not yet proved by outputs** |
| Wrong stock swap | pad-for-pad match, KiCad's DRC as judge, refusals remembered per layout |
| EasyEDA / JLCPCB / LCSC endpoints vanish | optional sources, cached, non-fatal; download-folder and search-elsewhere fallbacks |
| Embedded models bloat files | **closed 2026-10-27**: models are linked library files; embedded ones are findings (L-STR-04, L-FP-02, P-3D-09) and leftover board data is pruned (P-3D-10, F-EMBED-PRUNE) |
| A library's path variable missing or different on a computer | named in the manifest (L-STR-10), checked on each computer (L-STR-11, `kcs libvar`), carried by `kcs settings export/import` |
| Private fixture boards | kept out of the repo; **public fixture still missing** |
| One person's library habits baked into a generic tool | no names in code or defaults; manifests and lists travel with the library |
