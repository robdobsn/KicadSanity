# Plan: library management (symbols, footprints, 3D models)

Written 2026-09-23 from a full read of the code and a scan of the two real libraries. Aim, in
The user's words: a strong organisational tool for several libraries, with the ability to
override an entity in a project when the base library's version does not suit, and tools that
encourage consistency and stop unnecessary duplication, divergence and spread.

## 1. Where the two real libraries stand today (what the scan says)

**Kicad-Libs** (shared, branch `kicadsanity-tidy`): 104 symbols in 4 files, 385 footprints in
21 `.pretty` folders, 27 loose 3D files. Only **3 of 25** sub-libraries are registered in
KiCad. 107 footprints point at 3D models through the dead `${KISYS3DMOD}` variable; 194 have
no model; 274 footprints are referenced by no symbol; 46 symbols name no footprint; 33 name a
footprint that lives in an *unregistered* `.pretty` (so KiCad cannot find it although it is
right there). Three single-symbol `.kicad_sym` files duplicate names in `Shared.kicad_sym`
(the pairs tidy refused to merge because the pins differ). One real error (ESP32-D2WD pin 24).

**MyKiCadLibrary**: 8 symbols, 3 footprints, no commit yet, a legacy `.lib` next to its
converted copy, registered with absolute paths and a nickname with spaces.

**KiCad's tables**: 2 user symbol rows and 3 user footprint rows; the rest of the folders are
unknown to KiCad. Nothing is reported as missing today, but the tool has no check that would
say so if it were (see 2.6).

## 2. Requirement by requirement: in place / missing

### 2.1 Detecting duplicates

In place:
- Within a schematic: `P-SYM-05` (name + drawing fingerprint), but its fixer `F-DEDUPE` is
  **not built**; duplicates only collapse as a side effect of promotion.
- Across libraries: `L-DUP-01` - the same **name** in two places. Name only; it cannot say
  whether the two are the same thing.
- At merge time (`kcs tidy`): same-named symbols are compared pin by pin; identical ones fold,
  different ones are refused with a diagnosis. Only inside one library root.
- At intake (`kcs part add`): `L-CLASH` - a *different* symbol/footprint of that name already
  in the destination.
- Signatures that exist and can be reused: `audit.symbol_signature` (pins: number, name, type,
  position, length + Footprint), `audit.footprint_signature` (pads + graphics counts + model
  refs), `project.symbol_fingerprint` (drawing, name-free).

Missing:
- Content comparison across libraries (and across repos) for symbols and footprints.
- Any identity for 3D models (only a sha256 for provenance; `L-ORPH-02` matches by file name).
- A single place where all of this is computed once, instead of four ad-hoc comparisons.

### 2.2 Same name, different entities

In place: only tidy's refusal at merge time, and intake's `L-CLASH`.

Missing: a standing check. This is the dangerous case - which of the two a project gets
depends on which nickname it used, and "Update symbols from library" silently changes a
board. Needs: `L-DUP-01` split into *same name, same thing* (redundant copy; safe to
remove one) and *same name, different thing* (a decision: rename one, or retire one), with
the pin/pad-level difference shown, and which projects use which.

### 2.3 Identical entities, different names

In place: tidy mentions "same drawing as X" in passing, when adding. Nothing else.

Missing: a check, for symbols, footprints and models. Identity must be by **signature, not
drawing**: every 3-pin regulator and every 0603 shares a drawing. Symbol = pins (number,
name, type) + footprint; footprint = pads (number, shape, position, size, drill, layers);
model = normalised STEP geometry (`stepgeom.vertices` bounding box + vertex-set hash) with
the raw sha256 as the fast path. Stock parts count too: a bespoke footprint identical to a
KiCad stock one should be reported (the geometric search over all stock footprints noted as
missing in PLAN-PARTS.md is the same job).

### 2.4 Remove / move / add / rename entities between libraries

In place:
- **Add**: `kcs part add` and the dashboard's "Find or add a part" - with checks, provenance,
  and refusal to add what is already there.
- **Move, one direction only**: project → home library (`F-PROMOTE`, relinking the project);
  stray `.kicad_sym` files → the main file within one root (`kcs tidy merge-symbol-files`).
- **Remove**: only tidy's deletion of legacy/stray files, git-gated (tracked, committed,
  unmodified - the right rule, keep it).
- Undo for every write, including deletions.

Missing:
- General operations: move a symbol/footprint from library A to B; rename; remove; merge two
  duplicates keeping one; split a file by category / fold back.
- The thing every one of those needs: the **used-by index** (which projects, sheets and
  references use `Nick:Name`; which symbols use which footprint; which footprints use which
  model). PLAN.md has said since Phase 1 that it is needed and it is not built. Without it,
  a move or rename breaks projects silently; with it, the operation relinks them (schematic
  `lib_id` + embedded copy, board footprint ids, symbols' Footprint fields) or refuses and
  says who uses it.
- Registration changes that follow a move (a new `.pretty` must be registered; KiCad must be
  closed; Y/N) - the machinery exists in `register.py`, only ever adding rows.

### 2.5 Deleting libraries no longer needed

In place: nothing. `register.py` never removes a table row (by design so far); no code deletes
a folder or `.pretty`.

Missing:
- "Nothing left in it" detection per sub-library: no symbols; or a `.pretty` whose footprints
  no symbol references **and no project uses** (used-by again); or a symbol file whose
  symbols all exist, identically, elsewhere.
- The operation: unregister the row (a first, deliberate exception to "never removes", with
  an explicit Y/N and KiCad closed), then delete the files (git-gated), one undo entry.

### 2.6 Library references whose files or folders are missing

In place, scattered:
- `kcs env` prints every user row as `ok` / `MISSING`.
- `register.plan_registration` lists `broken_rows`, printed as a note during promotion only.
- Per *use*: `P-SYM-02/03`, `P-FP-01` when a project's part points at a row that does not
  resolve ("undefined variable", "path not found").
- `LibTables.shadowed` (a project row hiding a global one) is computed and read by nothing.
- Catalogued but not implemented: `L-REG-03` (variable undefined / pointing elsewhere),
  `L-REG-04`, `L-DUP-02` (one nickname used twice).

Missing: a first-class table check, global and per project: row → problem (path missing,
variable undefined, disabled, duplicate nickname, shadowed, absolute path, points at a folder
that is not a library) → the projects that use that nickname → the ways out: point it at a
same-named library that *is* configured (the 22 unregistered Kicad-Libs folders are the
obvious case), define the variable, or remove the row.

### 2.7 Project overrides of a base-library entity

In place: the opposite. A local/embedded copy is always a finding (`P-SYM-01/02`,
`P-FP-01`), and the only "keep the project's version" is the P-FP-12 decision for a footprint
KiCad's DRC found different - a one-off, not a mechanism.

Missing: a sanctioned way to override, with divergence kept visible:
- KiCad already supports it: a **project-local library** (`${KIPRJMOD}/lib/<Project>.kicad_sym`
  and `.pretty`, registered in the project's own `sym-lib-table`/`fp-lib-table`, nickname e.g.
  `Local`). That is the mechanism to build on - it is explicit, versioned with the project,
  and KiCad's own editors handle it.
- The tool's part: "Override X from `Nick` in this project" (copy into the project library,
  relink this project only, record *why* in the project); a standing check `P-OVR-01`
  "project overrides `Nick:X`; differs in: …; base has changed since the override was taken
  (drift)"; and two ways back: "fold the override into the base" (promotion of a changed
  entity, with audit output for review) and "drop the override, base now suits".

### 2.8 Consistency, divergence, spread - what "encourage" means in the tool

In place: standard-footprint-first (`F-SWAP`, `P-FP-09`, `P-FP-10`), intake's `F-STANDARD`
and `L-CLASH`, `audit` for judging a library change, git branch rule for shared libraries.

Missing:
- A **policy** the tool can read: which libraries are *base* (shared, authoritative), which
  are personal, the intended layout and nicknames, deprecated names → replacements. The
  catalogued manifest `kicad-library.toml` (`L-MAN-01`, `F-MANIFEST` unbuilt) is the place.
- Spread checks: a project using a *personal* library's part when the base has an identical
  one (`L-USE-01` catalogue-only); a base entity used by no project at all (`L-ORPH-03`,
  catalogue-only) as a candidate for retirement; a category folder (`Shared_Housings_*`)
  containing what belongs elsewhere.

## 3. Proposed design: one catalogue, everything else on top

**`catalogue.py`**: one index over every configured library, every part repository, KiCad's
stock libraries and every configured project. Rows:

- entity: kind (symbol | footprint | model), location (root, sub-library, file), name,
  nickname(s) it is reachable by, registration state (global row / project row / none /
  broken), signature (2.3 rules) and drawing fingerprint, the footprint a symbol names, the
  model(s) a footprint names, the entity's git date.
- use: project, sheet/board, reference → entity (by lib id as written, resolved to an entity
  where possible; flagged when it resolves to nothing or to two things).
- override: project-local entity that shadows or differs from a base entity of the same name.

Persisted in the cache like the search index (keyed by file size + mtime, so a rescan of
unchanged files is free). This replaces `libindex`, the search index's own scan, and the
four ad-hoc duplicate comparisons, and it is what the dashboard's Libraries page shows.

**Checks on the catalogue** (ids as in the catalogue where they exist):

| id | finding | fixer / operation |
|---|---|---|
| L-DUP-01 (split) | same name, same thing, in two places | F-MERGE (keep one, relink users) |
| L-DUP-03 | same name, **different** thing | decision: rename one (F-RENAME) or retire one |
| L-DUP-04 | identical thing under different names (symbols, footprints, models; incl. stock) | F-MERGE / F-SWAP to stock |
| L-DUP-02 | one nickname registered twice / shadowed | F-TABLE |
| L-REG-03 | table row whose path is missing / variable undefined / disabled | F-TABLE: repoint, define, or remove |
| L-REG-01 (kept) | library folder KiCad does not know | F-REGISTER (make it selectable) |
| L-ORPH-03 | entity used by no symbol and no project | candidate for F-RETIRE |
| L-EMPTY-01 | sub-library with nothing left in it (or nothing that is not elsewhere) | F-RETIRE-LIB: unregister + delete, git-gated |
| L-USE-01 | project uses a personal-library part when the base has the same | F-RELINK to base |
| P-OVR-01 | project override of a base entity; drift since | F-FOLD-BACK / F-DROP-OVERRIDE |
| L-MAN-01 (kept) | no manifest | F-MANIFEST: write one from what is found, for editing |

**Operations** (all as Improvements: evaluated, shown with exactly what changes and who is
affected, applied with an undo entry; deletions git-gated; table edits Y/N with KiCad closed):
move, rename, remove, merge, retire library, repoint table row, override, fold back, drop
override. Every one of them uses the used-by index to relink or to refuse with names.

**Dashboard**: a *Libraries* page replacing the per-library tabs' loose collection:
health per library; a *Duplicates* view (same name / same thing / both, across everything,
each with "which projects use which" and the merge or rename action); a *Usage* view (what
each library entity is used by; unused entities; empty libraries); a *KiCad's tables* view
(every row, its problem, its users, the fix); per project an *Overrides* card.

## 4. Phases

- **L1 Catalogue + used-by** (foundation; no user-visible change except faster search and
  the Usage view). Includes model identity and the missing `F-DEDUPE`, which becomes trivial.
- **L2 The checks** in the table above, in the dashboard and `kcs overview`, with the
  existing single-use comparisons (`L-DUP-01`, `libindex`, search index) moved onto the
  catalogue.
- **L3 Operations**: merge, rename, move, remove, retire library, table repair - each an
  Improvement with relinking across projects. `F-REGISTER` made selectable. First exception
  to "never removes a table row", behind Y/N.
- **L4 Overrides**: project-local library as the mechanism, `P-OVR-01`, fold back / drop.
- **L5 Policy**: `kicad-library.toml` (base vs personal, layout, nicknames, deprecations,
  category rules) and the consolidation/split operations that follow from it (the D10 items
  in PLAN.md).

## 5. Decisions (2026-09-23)

0. **"Unused" only means "used by no board the app knows about".** Other boards exist that
   are not added yet. So: nothing is removed because it is unused; matching old parts to
   their stock equivalents (name and signature) is done and shown now, but *removing* parts
   or libraries that no known board uses is a separate clean-up the person asks for, after
   the other boards have been added - and every removal is that person's decision, with the
   count of boards the app knows about stated beside it. `L-STOCKCOPY-01` and `L-ORPH-03`
   therefore *report and match*; `F-RETIRE` is never offered from them automatically.

1. **Identity: two kinds of difference, both reported.** Comparing two entities gives one
   of three answers, and the person is told which:
   - *identical*;
   - *style difference* - what does not change how the part works or is checked: a symbol's
     drawing, text, field placement, pin positions and lengths; a footprint's silkscreen,
     fabrication and user layers, text, 3D model reference; a model's colours/appearance;
   - *logical difference* - what does: a symbol's pins (number, name, electrical type) and
     the footprint it names; a footprint's pads (number, shape, position, size, drill,
     layers), **keepout areas and zones**, courtyard, net-tie / jumper attributes; a
     model's geometry.
   "Same thing" for duplicate detection = no logical difference. The catalogue keeps both
   signatures (logical, style) so a style-only duplicate can be merged silently-ish and a
   logical one is a decision.
2. **Override mechanism: a project-local library**, registered in the project's own tables.
3. **Removing a KiCad table row: allowed**, only as an explicit operation with Y/N and KiCad
   closed, never as part of another change.
4. **Kicad-Libs layout: consolidate into a small number of libraries.** The 21 `.pretty`
   folders are not the target; the manifest (L5) names the few that are, and `F-RETIRE-LIB`
   / move operations aim at them.
5. **The `${KISYS3DMOD}` references are not a missing-folder problem.** `KISYS3DMOD` was
   KiCad 5's variable for KiCad's *own* stock 3D models, and the folders named
   (`Connectors.3dshapes`, `TestPoint.3dshapes`, `Housings_*.3dshapes`) are KiCad 5's stock
   library names. `Connectors.pretty` (127 footprints) and `TestPoint.pretty` (56) in
   Kicad-Libs are wholesale copies of KiCad-5-era stock libraries; there is nothing to find
   or merge - KiCad 10 ships the current versions under new names. So the right handling is
   a check, **L-STOCKCOPY-01**: "this sub-library is a copy of an old KiCad stock library"
   (recognised by the `${KISYS3DMOD}`/`${KISYSMOD}` references and by signature matches
   against stock), with: which of its parts any project uses (used-by), the modern stock
   equivalent for each (the L-DUP-04 identical-to-stock match), and the operations *swap the
   users to stock* then *retire the folder*. Where a used part has no modern equivalent, the
   old reference is rewritten to the KiCad 10 variable if the model still exists there, else
   it joins the gaps worklist.

## Progress

**L1 built (2026-09-23).** `signatures.py` (logical vs style hashes and a `compare()` that
says which kind differs and how, for symbols and footprints; geometry hash for STEP models),
`catalogue.py` (every entity in the configured libraries with both signatures, its
nicknames, a symbol's footprint and a footprint's models; every use by every known project,
resolved to an entity, to KiCad stock, or unresolved; per-file cache under `cache/catalogue/`),
`kcs usage <library> [--all]`, a **Usage** tab on each library page and a **Used by** column on
its Symbols and Footprints tables, `overview()["catalogue"]`. Reporting only, with the
"boards the app knows" caveat on every screen.

First real run on Kicad-Libs: 524 entities, 27 used by the 12 boards the app knows about
(the two Sound Sensor boards plus ten other projects under the configured roots: car,
VL53L5CX-module ...), 497 used by none of them - which is exactly why decision 0 stands.
Not yet: 3D models embedded inside footprints are not separate entities (only loose model
files are); stock libraries are resolved by name, not signature (L2, for identical-to-stock).

**L2 built (2026-09-23).** `catchecks.py`: L-DUP-01/02/03/04/05, L-REG-03, L-ORPH-03,
L-EMPTY-01, L-STOCKCOPY-01 (see CHECKS-AND-FIXES.md); `catalogue.stock_footprints` (every
KiCad stock footprint by logical signature, cached per folder). Wired into `overview()`:
across-libraries findings on the dashboard's front page and in `kcs overview`; per-library
ones on each library's Issues tab. Reporting only, by decision 0. Not in L2: L-USE-01 (needs
the base-vs-personal policy of L5); stock *symbols* by signature; models embedded in
footprints as entities.

**L3 built (2026-09-24).** `libops.py`: `plan_merge` (keep one copy, relink every known
board - schematic instances, their embedded copy becomes the kept one, board footprint ids,
symbols' Footprint fields in libraries and embedded copies - then remove the others; a copy
with a logical difference is never merged), `plan_rename`, `plan_move` (destination must be
registered), `plan_table` / `apply_table` (remove or repoint a global table row: KiCad closed,
explicit yes, refused while a known board uses the nickname; the first deliberate exception
to "never removes a row"). Every plan carries the note that only known boards are relinked.
Dashboard: click a L-DUP-01/03/04 or L-REG-03 finding on the front page's "Across libraries"
card -> Resolve dialog (choose keeper / new name / remove-others, Evaluate, Make it).
CLI: `kcs libop merge|rename|move [--apply]`, `kcs table remove|repoint --yes`. Retirement of
unused parts / libraries deliberately NOT built (decision 0). Not yet: a Move action in the
dashboard (CLI only); a 'Resolve' entry from a library's own Issues tab.

**L4 built (2026-09-24).** `overrides.py`: a project-local library (`<project>/lib/<Project>
.kicad_sym` / `.pretty`, registered in the project's own sym-/fp-lib-table as `Local`, uri
`${KIPRJMOD}/lib/...`) is the override mechanism (decision 2). `plan_override` copies the
base entity in, relinks this project only (instances, embedded copy, board ids, Footprint
fields) and records why + the base's signatures in `lib/kcs-overrides.toml` (no machine
paths). `check_overrides` -> P-OVR-01 on every project scan: identical (drop it?) / style or
logical difference spelled out / WARNING when the base has changed since. `plan_fold_back`
(the base takes the project's version - shared-branch rule applies - then the project drops
the override) and `plan_drop`. Dashboard: the part dialog offers "Own version of the
symbol/footprint in this project…" for base-library parts, and fold-back / drop for held
overrides (`ui_overrides.OverrideDialog`: Evaluate, Make it). CLI: `kcs override add|drop|fold`.
Not yet: an override taken of a *stock* KiCad part (base_node resolves it, but the catalogue
treats `Local:` uses as overrides only through the ledger); overrides in sub-sheets' own tables.

**L5 built (2026-09-24).** `manifest.py`: `kicad-library.toml` in a library's root - `role`
(base | personal), `[layout]` (the one symbol file and one .pretty everything should end up
in), `[homes]` (each present sub-library -> a target | keep | later), `[deprecated]`
(old lib id -> replacement). `propose()` drafts it from what is found (biggest registered
sub-libraries as targets, graphics folders kept, old stock copies and model folders `later`).
Checks: L-LAY-01 (a sub-library whose entities belong in a target, with how many known boards
use them), L-DEP-01 (a known board uses a deprecated id), L-USE-01 (a board uses a personal
library's part when a base library holds the same thing; resolvable - merge into the base).
Operation: `libops.plan_consolidate` (a whole sub-library into its target as ONE plan; loose
model files are not moved - embed them). Dashboard: manifest card on each library page
(propose -> edit -> write), click a L-LAY-01 finding on the library's Issues tab to
consolidate. CLI: `kcs manifest <lib> [--propose|--write]`, `kcs consolidate <lib> <sub>
[--to] [--apply]`. Still by decision 0: `later` sub-libraries are never touched by any of this.

Kicad-Libs next steps (call, nothing done yet): write the manifest (proposal: symbols ->
Shared.kicad_sym; footprints -> Shared.pretty; Shared_Graphics.pretty keep;
Connectors.pretty, TestPoint.pretty, the .3dshapes folders later), then consolidate the
Shared_* folders one at a time - each needs Shared.pretty registered (it is) and makes
one undo entry.

## 6. Canonical structure first (planned 2026-09-25)

The user's framing: a library scan runs *structural* checks first; a library that is not in the
recommended form gets ONE proposal - restructure - and other library work waits until it is
done. Then every later operation handles one structure only.

### The canonical form

```
<root>/                         a git repository
  kicad-library.toml            the manifest (role, targets, homes, deprecations)
  parts-provenance.toml         where parts came from (exists)
  <Nick>.kicad_symdir/          symbol library, KiCad 10's "unpacked" form: ONE symbol per file
    <Name>.kicad_sym            (a derived symbol is its own file, extends across files - Q1)
  <Nick>.pretty/                footprint library: one footprint per file (as now)
    <Name>.kicad_mod            links its model as ${VAR}/<Nick>.3dshapes/<file>
  <Nick>.3dshapes/             the footprints' 3D models, as files (2026-10-27; until then
                                they were EMBEDDED in the footprints)
```
- Every sub-library registered in KiCad under its folder name (nickname = folder stem).
- No model folders other than `<Nick>.3dshapes`, no legacy `.lib/.dcm/.mod`, no stray single-symbol
  files at the root, no nested library folders (`Samsys/…`), nothing outside the manifest's
  targets except sub-libraries the manifest marks `keep` or `later`.

### Structural checks (run first; the library gets a verdict)

| id | finding | step of the restructure |
|---|---|---|
| L-STR-01 | no manifest | write one (propose, edit) |
| L-STR-02 | a symbol library is a single file, not a folder | split |
| L-STR-03 | a sub-library outside the layout (stray file, extra `.pretty`, nested folder) | consolidate, or `keep`/`later` in the manifest |
| L-STR-04 | a footprint whose model is not a file in `<Nick>.3dshapes` linked through the library's variable (embedded, or by another path) / model files outside that folder still used | link (F-MODEL-LINK; until 2026-10-27: embed) |
| L-STR-10 | the manifest names no path variable (`variable = "SHARED_LIB"`) | add it to the manifest |
| L-STR-11 | the manifest's variable is not defined on this computer, or points elsewhere | `kcs libvar <library> --apply` |
| L-STR-05 | legacy library files | convert (tidy), then remove |
| L-STR-06 | a sub-library unregistered, or registered under a name ≠ its folder | register / repoint |
| L-STR-07 | a stock-library copy (`L-STOCKCOPY-01`) | `later` - a person's decision (decision 0) |

Verdict *canonical* when none of 01-06 fires and every 07 is marked `later` or `keep`.

### The boundary: what the verdict gates

- Gated until canonical: library WRITES - consolidate, merge, move, rename, add a part,
  add a model, fold-back. They are offered as "after the restructure".
- Never gated: scanning and every report, board work (Improvements on a project), undo,
  overrides (they write to the project, not the library), and `keep`/`later` decisions.
  This keeps the no-toll-gates rule: the gate simplifies the code, it never stops board work.

### The restructure: one guided Improvement, steps in order, each evaluated and undoable

1. **Manifest** - propose from what is found, edit, write (exists).
2. **Split** each single-file symbol library into `<Nick>/`, one file per symbol; repoint
   the nickname's table row from the file to the folder (KiCad closed, Y/N). Lib ids do not
   change, so no board - known or unknown - needs relinking. NEW (F-SPLIT).
3. **Consolidate** every sub-library the manifest sends to a target (exists; target becomes
   a folder for symbols - extend).
4. **Embed** loose models into the footprints that reference them (by reference/name), with
   the placement check; then the emptied model folder is a deletion the person confirms.
   NEW (F-MODEL-EMBED; reuses the parts placement machinery).
5. **Legacy** files: convert with tidy, remove (exists, git-gated).
6. **Register / repoint** so nickname = folder name (register + table ops exist).
7. **Report** what is left for a person: stock copies, unused parts, `later` folders.

Each step is its own plan and undo entry; the page shows them in order, greyed until the
previous is done, with "what changes" and "who is relinked" before "Make it".

### Answered on a scratch copy (2026-09-25)

- Q1: YES. KiCad 10's own converter (`kicad-cli sym upgrade --force X.kicad_sym -o
  X.kicad_symdir/`, trailing slash required) writes a derived symbol as its own file with
  `(extends "PARENT")` pointing at another file - cross-file inheritance is the format's own
  way. The split step therefore USES that converter (byte-for-byte KiCad's layout) and audits
  the result by signature. Shared.kicad_sym converts to 102 files in a second.
- The unpacked form is a folder named `<Nick>.kicad_symdir`, not a plain folder:
  `MyKiCadLibrary/Symbols` is flagged (L-STR-02) to be renamed. Whether KiCad 10 reads that
  plain folder at all is still to be seen in the Symbol Chooser (the user).
- `kicad-cli sym export` does not accept a directory (CLI limit, says nothing about
  readability); ERC via kicad-cli does not read a project sym-lib-table, so neither is a test
  of resolution - the converter's own output is the evidence.
- Q2 (2026-09-25): KiCad 10 may be required of colleagues; 9 is fine if it reads
  `.kicad_symdir` fully (the forum thread places the unpacked form in v10 - treat 10 as
  the requirement unless a 9 install is seen to read one).
- Forum caveats: Windows filename rules limit symbol names (`%` etc.); many small files cost
  a little on NTFS; KiCad's stock libraries stay packed. Q2 (colleagues' versions) and Q3
  (Symbol Editor save behaviour) remain for the user.

### Questions that were open before the scratch-copy checks

- Q1: does KiCad 10 resolve `extends` across files in a folder library? If not, parent and
  derived symbols share one file (the one exception to one-per-file) - the split must keep
  them together either way.
- Q2: colleagues' KiCad versions (folder symbol libraries need 9+).
- Q3: what the Symbol Editor writes when saving into a folder library (only that file?).

### Phases

- **R1** structural checks + verdict + the gate on library writes (small). BUILT 2026-09-25:
  `structure.py` (L-STR-01..07, `verdict`, `write_blockers`), scanner recognises
  `.kicad_symdir`, verdict card on the library page, gate on add-part / add-model (the
  restructure steps - manifest, consolidate, tidy - stay open).
- **R2** split + folder-style targets in move/consolidate/intake (medium). BUILT 2026-09-25:
  `libops.plan_split` (KiCad's converter into a scratch folder, every symbol compared by
  signature, new files + git-gated delete of the old, TablePlan to repoint the nickname;
  a plain folder is re-homed to `<Nick>.kicad_symdir`), consolidate/move into a symdir
  (`one_symbol_file`), `kcs split <lib> <file> [--apply --yes]`, click an L-STR-02 finding
  on the library's Issues tab. Real dry runs: Shared.kicad_sym -> 102 files, all
  unchanged, 20 s; MyKiCadLibrary/Symbols -> Symbols.kicad_symdir (its deletes are
  git-gated: that repo has no commit yet). Intake's destination stays single-file until R5.
- **R3** model embedding (medium). BUILT 2026-09-25: `fixes.plan_library_embed` (an external
  file is embedded in place with its offset/scale/rotation kept; a dead reference is matched
  to a loose model file in the library by name; otherwise left for a person), L-STR-04 only
  while a footprint still references a loose file, L-STR-08 (INFO, non-blocking) for a
  loose folder nothing references any more - removal is a later decision, never automatic.
  `kcs embed <lib>`, "Embed the 3D models" card on the Footprints tab. Real dry run on
  Kicad-Libs: 24 footprints embed (all from loose files), 83 skips all in the two
  stock-copy folders. F-MODEL-EMBED is a library fixer only: deliberately NOT in
  `fixes.DESCRIPTIONS`, so board pages never promise it.
- **R4** the guided restructure page and `kcs restructure <lib>` (medium). BUILT 2026-09-25:
  `restructure.py` (the ordered steps from a library's findings: manifest, split,
  consolidate, embed, legacy, register, report; `next_step`), `ui_restructure.RestructurePanel`
  at the top of every library page (done / next / waiting, "Do this step…" reuses the
  manifest, split, consolidate and embed dialogs; new legacy and register dialogs),
  `libops.plan_legacy` (KiCad converts each .lib; symbols folded into the target symdir by
  signature; .lib/.dcm git-gated deletes; .mod reported only), `register.plan_rows` +
  `libops.plan_register` (every unregistered sub-library under its folder name; a clash is
  a problem, never a second row), `kcs restructure|legacy|register`. L-STR-09 (registered
  under another nickname) is non-blocking: boards use that nickname. The step order is
  fixed so that each makes the next simpler; the report step is never an action.
- **R5** after Kicad-Libs and MyKiCadLibrary are canonical: retire the single-file code
  paths (tidy merge-symbol-files, intake's biggest-file destination) - the simplification
  this whole approach buys.
