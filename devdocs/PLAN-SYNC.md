# KiCadSanity — Plan: every part on a board synced with a library

Status: **decided**, 2026-10-18 (the user: the four decisions of §15, and the four open points of
§16 settled the same day - decisions 5-8). Companion to `PLAN-LIBRARIES.md` (catalogue, operations,
overrides), `PLAN-COMPONENTS.md` (one record per component), `PLAN-OUTPUTS.md` (proof by the
fabrication outputs) and `PLAN-STANDARDS.md` (which part, where it is the same value).

## 1. The goal

2026-10-18: *"This is what I hate about kicad really. It seems so bad that a part can be
on a board but without any reference back to a library. It just invites divergence of designs
and parts. [...] make one of the basic functions of kicad sanity to allow a very simple means
to get all parts on a board to be synced with a library. And if there is any subsequent change
of either the board's copy or the library part itself then this is flagged."* And on board
libraries: *"ban board libraries - any board with a library should be detected and the parts
stripped out of it into another designated library and then relinked"*.

So, as a basic function of the tool and not an import-time tidy:

- every symbol, footprint and 3D model placed on a board comes from a **shared library**:
  a git-tracked library on the dashboard, or KiCad's own stock libraries;
- a board never has **a library of its own**; one that does is found, its parts are moved into
  the board's designated library (or matched to parts already there), the board is relinked
  and its library removed - in one step, shown first, proved on a copy;
- the tool knows **which version** of each library part a board took, so a later change on
  either side - the board's copy edited, the library part changed - is flagged, with which
  side moved, and a way to bring them together again.

## 2. Where things stand (18 October 2026)

KiCad copies every part into the design on purpose - symbols into the schematic's
`lib_symbols`, footprints (with their embedded 3D models) into the board - so a board opens
anywhere and makes the same outputs years later. What it keeps of the source is a **name**
(`Shared:LED_4492`): no version, no date, no fingerprint. The name can point at a shared
library, at a library inside the project folder (KiCad's project `sym-lib-table` /
`fp-lib-table`, which KiCad treats as a perfectly good library), or at nothing (an
embedded-only symbol, a footprint with no library part). KiCad's ERC `lib_symbol_mismatch`
and DRC `lib_footprint_mismatch` say that a copy and its library differ; never which side
changed, and not at all when "the library" is the board's own.

Survey of the 23 known board projects, 2026-10-18 (each project's own tables, placed parts):

| | |
|---|---|
| projects with libraries of their own | **16 of 23** |
| placed symbols taken from a board library | **272** |
| placed footprints taken from a board library | **248** |
| embedded-only symbols (no library at all) | **158** (robot-main 137, CTL-Foot-Dist 13, pi-hat 6, mini-board 2) |

The board libraries are of three kinds: **KiCad 5 leftovers** - `<Board>-rescue` and
`<Board>-cache` on every CTL board, one still a legacy `.lib` (CTL-Foot); **imports** - robot-main's
`EsayEDA_Export_Shared-Bot-R1C_2024-08-06` (133 footprints), dated `2024-08-22_06-42-59`
download libraries; and **local working libraries** - `Library` (thermocouple,
CTL-Foot), `Shared_Local_Library`, `Shared_local_symbol`, `CTL-Eyes`, `VREG`,
`MMC5603NJ`. Two folders hold two projects each that share their tables (CTL-Foot and
CTL-Foot-Spec).

What KiCadSanity sees today: a part with no library (P-SYM-01, P-FP-01) or a library that is
not there (P-SYM-02/03) is flagged and F-PROMOTE / F-RELINK fix it. **A part in a board
library is not flagged at all** - `classify` calls it LIBRARY like any other - and the
catalogue does not even read board libraries, so `libop move` cannot see their parts and the
dashboard's "Add a 3D model…" is silently missing for them (thermocouple's J2, found
2026-10-18; its footprint was copied into Shared by hand).

## 3. The model: the library is the truth, the board holds a pinned copy

Three things are compared for every part a board uses:

- **L** - the library part as it is now;
- **B** - the board's copy (the schematic's embedded symbol; the board's footprint with its
  3D model);
- **R** - the **sync record**: the fingerprint of the library part when the board last took it
  (§6).

KiCad's copies stay - they are what makes a board reproducible - but each one is a *pinned
snapshot* of a known library version, the way a lock file pins a package. The library is where
a part is changed; a board takes the change when it is offered and accepted; a change made on
the board is either given back to the library or recorded as a deliberate variant.

**What "the same" means** is what `signatures.py` already says, with the two levels kept
apart because a person decides differently about them:

- **logical** - symbol: pins (number, name, electrical type) and the footprint it names;
  footprint: pads, keepouts, courtyard, type attributes; model: its geometry;
- **style** - symbol: drawing, text, pin positions; footprint: silkscreen, fab and user
  layers, text, model references.

Two additions for sync: **pin positions** count as logical for a symbol already placed (moving
a pin takes it off its wire - `standards.same_drawing`, the 39-pin lesson of 2026-10-11), and
for a **part-specific symbol** the part-number fields count too (decision 3, §5). Rounding
(KiCad re-saving a footprint with coordinates 0.0001 mm off) is never a difference; the
tolerance is F-REFRESH's.

## 4. The rule: no board libraries

A board is **synced** when every placed part's symbol, footprint and 3D model resolves to a
shared library and matches its sync record. The rule has no general exemption (decision 1).
Counted as a board library, wherever it is found:

1. a row in the project's `sym-lib-table` or `fp-lib-table` whose path is inside the project
   folder (`${KIPRJMOD}`, `$(KIPRJMOD)` - robot-main spells it the old way - or a plain path there);
2. a symbol with no library (embedded only) or a footprint with no library part;
3. a 3D model file referenced from inside the project folder, by an absolute path to a
   personal folder, or by a variable the library's manifest does not provide - anything that
   is not embedded in a library footprint or a KiCad stock model;
4. a sub-sheet's own tables in a sub-folder (KiCad reads them; PLAN.md §6.1 noted them as not
   yet handled anywhere).

**Shared** means: a library on the dashboard (configured, git-tracked, with a
`kicad-library.toml`), or a KiCad stock library (pinned to the KiCad version, decision 2).

**Board-specific versions** - today's overrides (`PLAN-LIBRARIES.md`: a project's own
`Local` library with `lib/kcs-overrides.toml`) - are themselves a board library under this
rule. They become **variants** held in the shared library (§9), so the rule needs no
exception. Archived boards that are never built again are the one possible exemption (open
point, §16).

## 5. The designated library

Where a board's parts go when they are moved out of its own library: the **home library** the
configuration already names for the board's folder (`kcs config set-home`, `config.home_for`),
and inside it the `[layout]` targets of its manifest (`symbols = "Shared.kicad_symdir"`,
`footprints = "Shared.pretty"`), 3D models embedded in the footprints as the library already
does. No new setting; a board whose folder has no home library gets a finding that says to
choose one, and the dashboard's choice writes `set-home`.

**Part-number fields** (decision 3): for a *part-specific* symbol - one whose library copy
carries a maker's number (`Manufacturer Part` / `MPN`) - the placed instance's maker's number,
maker and distributor numbers must match the library symbol's; a difference is a sync
finding (P-SYNC-07). For a *generic* symbol (Device:R, Device:C, Connector_Generic) the numbers
are the instance's own business; PLAN-STANDARDS judges those.

## 6. The sync record: `kicad-parts.lock`

One file beside the `.kicad_pro`, git-tracked with the board, written only by KiCadSanity
(decision 4: separate from `kicadsanity.toml`, which holds a person's notes to the tool). No
machine paths, so it reads the same on every computer. One table per library part the board
uses, keyed by kind and lib id:

```toml
# KiCadSanity: the library version of every part this board uses. Written by `kcs sync`;
# edit kicadsanity.toml, not this file.
[board]
synced = 2026-10-19
kicad = "10.0.0"

["footprint Shared:LED_4492"]
library = "shared-kicad-library"   # the library's folder name, as on the dashboard
commit = "60c06a4"                    # the library's git commit when it was taken
logical = "9f3c0a1e2b"                # signatures.signatures(), short hashes
style = "41d7e0c3aa"
model = "c2e19b07d4"                  # signatures.model_logical() of the embedded model
refs = ["U4", "U5"]
taken = 2026-10-19

["symbol Shared:SK6805-EC15"]
library = "shared-kicad-library"
commit = "60c06a4"
logical = "..."
style = "..."
pins = "..."                          # pin positions: same_drawing's geometry, hashed
fields = "..."                        # part-number fields of a part-specific symbol
refs = ["U4", "U5"]
taken = 2026-10-19

["footprint Package_TO_SOT_SMD:SOT-23"]
library = "kicad"                     # stock: pinned to the KiCad version (decision 2)
commit = "kicad 10.0.0"
logical = "..."
style = "..."
refs = ["Q1", "Q2", "Q3", "D15"]
taken = 2026-10-19

["footprint Shared:LED_4492_pi-hat"]
variant_of = "Shared:LED_4492"     # a board-specific version (§9)
why = "pads 0.2 mm longer for hand soldering"
base_logical = "..."                  # the base when the variant was made
base_style = "..."
library = "shared-kicad-library"
commit = "..."
logical = "..."
style = "..."
refs = ["U1"]
taken = 2026-10-19
```

Every placed instance is compared with its part's record, so two copies of one footprint that
differ from each other on the same board are seen too (P-SYNC-08). The record of a library part
is written only when B equals L - the record never claims a sync that did not happen.

## 7. The three-way comparison, on every scan

| B (board) vs R | L (library) vs R | State | Finding | Offered |
|---|---|---|---|---|
| same | same | **in sync** | - | - |
| same | differs | **the library moved on** | P-SYNC-02 | F-UPDATE: take the library's version. Rounding and style-only differences are offered together, as one step; logical ones (pads, pins) one by one, with the library's git log for that part file |
| differs | same | **the board's copy was edited** | P-SYNC-03 | F-PUBLISH (the edit becomes the library version; every other board then sees "the library moved on"), F-VARIANT (keep it as this board's variant, §9), F-REVERT (take the recorded library version back) |
| differs | differs | **both changed** | P-SYNC-04 | a Decisions card: which one, or a variant |
| (no record) | - | **never synced** | P-SYNC-05 | F-RECORD when B equals L; F-ADOPT when the part is in a board library |

`F-UPDATE` is today's F-REFRESH with a record behind it: the same worker, the same rule that
pads must land on pads and DRC judges, the board's position, nets and fields kept. KiCad's own
*Update Symbols / Footprints from Library* does the same; after it, B equals L and the next
sync simply rewrites the record - KiCad's commands remain a person's tools, not something the
tool fights.

## 8. Adopt: banning a board library in one step (F-ADOPT)

The recourse the user asked for. For one board (or one folder, where two projects share tables):

1. **Read the board libraries** - every row of §4, in any form KiCad reads: one-file
   `.kicad_sym`, `.kicad_symdir`, `.pretty`, legacy `.lib` (converted first with KiCad's own
   tool, as `kcs legacy` does). The catalogue learns to read them, scoped to their project, so
   `Library:X` on one board is never confused with `Library:X` on another.
2. **For each part a placed instance uses, look for it in the shared libraries**, in this order:
   the same name with the same logical signature; the same maker's or LCSC number with the same
   logical signature; the same logical signature under any name. KiCad stock wins over a shared
   library when both match, a standard part (PLAN-STANDARDS) wins over a non-standard one.
   - **Found, the same drawing** (pins where the board's are): relink to it. Style differences
     (silkscreen, a symbol's text) come along and show in the proof's outputs comparison.
   - **Found, pins drawn elsewhere**: relinking would take pins off wires, so it is not done.
     If the library symbol is the board's turned half round, relink turned (F-STD's
     `same_drawing_turned`); otherwise the board's drawing is moved in as a new symbol beside
     the library's (step 3) and the pair is reported for a person to merge one day.
   - **Not found**: step 3.
3. **Move it into the designated library** (§5), with provenance (`parts-provenance.toml`:
   source "board library", the board, its git commit). Names: the board's name when it is free;
   when a different part already has it, `<name>_<board>` and the clash is listed. A second
   board adopting the same part later finds the first one's copy in step 2 - parts are
   de-duplicated as boards are adopted, never by guessing.
   - symbols moved in get their `Footprint` field rewritten to the footprints' new ids, and a
     reference prefix (promotion's `_reference_prefix`);
   - footprints moved in get their 3D models **embedded**: models by `${KIPRJMOD}` or relative
     path, by absolute path, or by a variable the library has no value for are read and
     embedded; a model that cannot be found is listed (P-3D-02 on the library part);
   - a footprint's own `(model)` offsets are kept; nothing is re-placed.
4. **Relink the board** - schematic instances, embedded `lib_symbols`, symbols' Footprint
   fields, board footprints - with the guards `libop relink` now has (drawn differently: not
   relinked; the board's own library's Footprint fields put right).
5. **Remove the board library**: its table rows, then its files, once no project in the folder
   uses it (CTL-Foot and CTL-Foot-Spec share theirs). Files go through git (`git rm`) and the
   undo copy. An empty project table is deleted.
6. **Prove it on a copy** (`proof.prove`): ERC no worse, DRC no worse, schematic parity no
   worse, and the fabrication outputs **the same** except what the plan says changes (a
   silkscreen from a library part's newer drawing). Then the record (§6) is written for every
   part, and the board reads "synced".

Edge cases named now, each to get a test from a real board:

| Case | Where | Handling |
|---|---|---|
| KiCad 5 rescue / cache libraries | every CTL board | mostly copies of old stock symbols: matched to stock first; the rest moved in |
| legacy `.lib` | CTL-Foot `CTL-Foot-rescue.lib` | converted with KiCad's tool first |
| a folder with two projects | CTL-Foot / CTL-Foot-Spec | adopted together; files removed when neither uses them |
| `$(KIPRJMOD)` | robot-main | read like `${KIPRJMOD}` |
| embedded-only symbols, X / X_1 / X_2 duplicates | robot-main, pi-hat | promotion's duplicate collapse |
| a board-library symbol drawn unlike its shared twin | thermocouple SK6805-EC15 | not relinked; moved in under its own name, reported |
| a board-library part with the same name as a different shared part | (expected on CTL) | `<name>_<board>`, listed |
| 3D model by absolute path to a personal folder | (seen in Stage 1) | embedded from the file if present, else listed |
| a board library used by no placed part | thermocouple `Library.pretty` after 2026-10-18 | only its rows and files removed |
| a library on its default branch | shared-kicad-library `main` | the existing guard: a branch first |
| a board KiCad has open | any | the existing `kicad_running` check: not written |

## 9. Variants: a board-specific version without a board library

When a board really needs its own version of a part, it lives in the shared library as a
**variant**: `<base>_<board>` (for example `Shared:LED_4492_pi-hat`), with a hidden field
`Variant of = Shared:LED_4492` on the library part, and the reason and the base's
fingerprints in the board's record (§6). P-SYNC-09 keeps the divergence visible, as P-OVR-01
does today: how the variant differs from its base, and whether the base has changed since.
**Fold back** (the variant becomes the base, for every board) and **drop** (the board returns
to the base) carry over from overrides. Existing overrides (`<project>/lib/`, nickname `Local`,
`lib/kcs-overrides.toml`) migrate once: part into the shared library as a variant, ledger
entries into the record, the `lib` folder and its table rows removed. The `Local` mechanism is
then retired.

## 10. KiCad's stock libraries, pinned (decision 2)

Stock parts are recorded like any other, with `library = "kicad"` and the KiCad version.
KiCad's footprints change between releases (KiCad 10 redrew the SOT-23 courtyard and
silkscreen; seen on thermocouple, 2026-10-18), so after a KiCad upgrade many boards show
"the library moved on" at once. The dashboard groups them by KiCad version: *Take KiCad 10.0.x's
versions* for every style-only difference across every board in one step (proved per board),
logical ones one by one. The fingerprints of the installed stock libraries are cached per KiCad
version, so a scan does not re-read 15,000 footprints.

## 11. Changes on the library side

A commit to a library that changes a part shows, on the library's page and in `kcs sync
status --library <lib>`, **every board whose record pins an older version** - "Used by" already
knows the users; the record says how far behind each is - with the commit message and the
difference in words. A library part removed or renamed while boards pin it is L-SYNC-02, with
the relink offered (`libop relink`). Nothing is pushed to boards: each board takes the change
on its own sync, one board at a time.

## 12. Checks

| Id | Sev | Finding | Improvement |
|---|---|---|---|
| **P-SYNC-01** | W | A placed part comes from a board library, or has no library (replaces P-SYM-01, P-FP-01 for this purpose; they stay as the detail) | F-ADOPT |
| **P-SYNC-02** | I | The library moved on since the board took the part (style / logical, with the commit) | F-UPDATE |
| **P-SYNC-03** | W | The board's copy was edited since it was taken | F-PUBLISH, F-VARIANT, F-REVERT |
| **P-SYNC-04** | W | Both the board's copy and the library changed | decision |
| **P-SYNC-05** | I | A part with no sync record (placed in KiCad since the last sync) | F-RECORD, or F-ADOPT |
| **P-SYNC-06** | W | The project has a board library (table rows or files), used or not | F-ADOPT / F-UNTABLE |
| **P-SYNC-07** | W | A part-specific symbol's part numbers differ from its library symbol's | F-UPDATE (fields) |
| **P-SYNC-08** | W | Two placed copies of one part differ from each other on this board | F-UPDATE |
| **P-SYNC-09** | I | A variant: how it differs from its base, whether the base has changed since | fold back / drop |
| **P-SYNC-10** | W | No home library for the board's folder, so nothing can be adopted | choose one (`set-home`) |
| **L-SYNC-01** | I | A library part changed; N boards pin an older version | (per board: F-UPDATE) |
| **L-SYNC-02** | W | A library part boards pin was removed or renamed | `libop relink` |

A board is **synced** when it has none of P-SYNC-01..08 and 10. P-SYNC-02 is information, not a
fault: a board on an older library version is consistent, it is simply behind.

## 13. The Sync action and the dashboard

- **`kcs sync <board> [--apply]`**: adopt (§8), take every rounding / style-only update,
  record. What needs a person goes to the Decisions tab. `kcs sync status [<board>...]`
  prints the states; **`kcs sync --check`** exits non-zero when a board is not synced, for a
  git pre-commit hook or CI in the board repositories (offered, never installed unasked).
  `kcs sync --all` plans every board in turn, never applies all at once.
- **Projects table**: a **Sync** column - *synced* / *N behind* / *N edited* / *not synced
  (board library)* - each a chip that opens the Parts tab at those parts.
- **A board's page**: one button, **Sync this board**, with the preview: what is adopted,
  matched, moved, relinked, removed, updated, and the proof.
- **Parts tab**: a sync column per part; a part in a board library says so and offers the
  board's Sync, instead of the silence of 2026-10-18 (no "Add a 3D model…" for J2).
- **Library page**: per part, "N boards behind" and "M variants".

## 14. What exists and gets reused

| Need | Already there |
|---|---|
| Logical / style fingerprints of symbols, footprints, models | `signatures.py` |
| A ledger of a base's fingerprint and the "base changed since" check | `overrides.py` (P-OVR-01) - generalised into the record |
| Library-less parts into the home library, duplicates collapsed | `promote.py` (F-PROMOTE) - becomes part of F-ADOPT |
| A fresh library copy with position, nets, fields kept; pads must land | F-REFRESH, `swap.py`, the swap worker |
| Relinking one board, with the drawing guard and own-library fields | `libops.plan_relink(..., only_project)` (guards added 2026-10-18) |
| Pins-in-the-same-place test, turned-half-round relink | `standards.same_drawing`, `same_drawing_turned`, `turn_half` |
| Who uses a library part | `catalogue.read_uses`, `libview.py` |
| Proof by ERC / DRC / parity / outputs on a copy | `proof.prove`, `outputs.py` |
| Embedding models in a footprint | `embed.py`, `kcs model add` |
| Legacy `.lib` conversion | `kcs legacy` |
| Home library per folder, manifest layout | `config.home_for`, `manifest.py` |
| Writes shown first, gated, undoable | `fixes.apply`, `undo.py` |

New: the catalogue reading board libraries (scoped to their project); the record; the
three-way states; F-ADOPT's matching and moving; variants; the stock fingerprint cache.

## 15. Decisions (2026-10-18)

1. **Board libraries are banned.** A board with a library of its own is detected; its parts are
   moved into the designated library (or matched to parts already there) and the board
   relinked. The edge cases are the tool's to handle (§8), not a reason for exceptions.
2. **KiCad's stock libraries are pinned** like any other (§10).
3. **Part-number fields are part of sync for part-specific symbols**; generic symbols' numbers
   stay per instance (§5).
4. **The record is a separate file**, `kicad-parts.lock`, not inside `kicadsanity.toml` (§6).
5. **Variants** live in the shared library as `<base>_<board>`, replacing the project `Local`
   overrides (§9).
6. **Archived boards are exempt**: `[sync] archived = true` in the project's
   `kicadsanity.toml` (with the reason), set by `kcs sync archive`; the scan raises no
   P-SYNC findings for them and Sync leaves them alone. The only exemption from the ban.
7. **Style-only library updates are taken by Sync**, shown in the preview and the proof's
   outputs comparison - not asked one by one.
8. **A board-library symbol drawn unlike its shared twin** is moved in under its own name and
   reported (§8 step 2); nobody has to redraw wiring first.

## 16. Open points (settled 2026-10-18 - decisions 5-8 above; kept for the reasoning)

1. **Variants** in the shared library, named `<base>_<board>`, replacing the project `Local`
   overrides (§9) - or another naming, or a separate variants sub-library?
2. **Archived boards** (never built again): exempt from the ban with `[sync] archived = true`
   in `kicadsanity.toml`, or adopted like the rest? robot-main (137 embedded-only symbols, 133
   footprints from its EasyEDA export) is the big one; it is built in volume, so presumably
   adopted.
3. **Style-only library updates**: taken automatically by Sync (the proof shows the silkscreen
   change), or always listed for a yes? The plan assumes taken, shown in the preview.
4. **A board-library symbol drawn unlike its shared twin** (§8 step 2): moved in under its own
   name and reported (the plan) - or the board's wiring redrawn to the library symbol by a
   person in KiCad first?

## 17. Phases

| Phase | What | Done when |
|---|---|---|
| **Y1 Detect** | the catalogue reads board libraries, scoped per project; P-SYNC-01, -06, -10 on every scan; `kcs sync status`; the Sync column (counts only) | the survey of §2 is reproduced by the tool: 16 boards, 272 / 248 / 158 |
| **Y2 Record** | `kicad-parts.lock`: fingerprints incl. pin positions, models and part-number fields; `kcs sync record` for parts where board equals library; P-SYNC-02..05, 07, 08 | thermocouple recorded; on a copy, a footprint edited on the board raises P-SYNC-03, a library part changed raises P-SYNC-02, both raise P-SYNC-04 |
| **Y3 Adopt** | F-ADOPT (§8) with its proof; board libraries removed; F-UPDATE with the record | thermocouple's `Library` gone and the board synced with its outputs unchanged; one CTL board's rescue / cache libraries adopted; a second board finds the first's moved parts instead of moving them again |
| **Y4 Sync** | `kcs sync`, the Sync button and preview, F-PUBLISH / F-VARIANT / F-REVERT, overrides migrated to variants, Decisions cards | a board taken from "board library" to "synced" in one action on the dashboard |
| **Y5 Library side and stock** | L-SYNC-01/02, "boards behind" on the library page, the stock fingerprint cache, *Take KiCad 10.0.x's versions*, `kcs sync --check` for hooks | a library commit changing one footprint shows every board behind; a KiCad upgrade's style-only changes taken across the sensor boards in one step |

**Progress.** Y1 built 2026-10-18: `sync.py` (`is_board_library` - a project table row by
`${KIPRJMOD}` / `$(KIPRJMOD)` or a path inside the project; `detect`, `issues` - P-SYNC-01, -06,
-10; `block`; `archived` / `plan_archive`), the scan's `sync` block and findings, `kcs sync
status [--json]` and `kcs sync archive`, the Projects table's Sync column, `tests/test_sync.py`.
The tool's count over the 22 boards it can read (one CTL-Foot still needs its KiCad upgrade):
**15 with libraries of their own (27 libraries), 264 placed symbols and 247 footprints from
them, 244 symbols with no library, 149 parts with a 3D model read from the project folder** -
different from §2's hand count because power symbols count too (rescue libraries hold them) and
multi-unit symbols count once. Found on the way: current-voltage-power's two LEDs read
`${KIPRJMOD}/Library.pretty/4492.step` (a board library with no table row left), mini-board's
U4 and U10 read loose STEP files in the project folder.

Y2 built 2026-10-18: `kicad-parts.lock` (`read_lock`, `lock_text`), `library_part` (the
shared library's copy as KiCad resolves it for the board, flattened when it `extends`; library
name, commit with `+` when the file is uncommitted, path in the repository; stock as `kicad
<version>`), `fingerprint` (logical, style, pin positions / embedded models), a content cache
(`<cache>/sync/<fingerprint>.<kind>`) with the library's git history as the fallback,
`assess` (in sync / library moved on / board copy edited / both / not recorded / in sync with
the record behind), `record_plan` (F-RECORD: only parts whose board copy equals the library's),
P-SYNC-02..05 and 08 on every scan, `kcs sync record`, the Sync column's states. The board's copy
is never hashed: it is compared tolerantly (`components.compare_symbol` / `compare_footprint`,
which undo a placed footprint's rotation, mirroring and rounding), a footprint whose library
copy has a 3D model the board's lacks counting as different. thermocouple recorded: 36
parts in sync, its own `Library` (U4/U5's SK6805-EC15) left for Y3. photogate: J5's
courtyard differs from `Shared:RTLECS_MAG_2_2_STRAIGHT` - not recorded, flagged.

Y3 built 2026-10-18: `adopt.py` - `plan` (each board-library part matched or moved in),
`plan_library` (moved-in parts, with provenance), `plan_board` (relink with `libops._relink`,
board libraries' rows and files removed when no project in the folder still uses them), `kcs
sync adopt`, which writes the library's additions first, then proves the board's change on a
copy and writes it. Matching: the name; a part an earlier adoption moved in (`<name>_<board>`);
for KiCad 5 rescues only, the name before the rescue (`C-CTL-rescue` -> `Device:C`) - a name
like `SK6805-EC15` is never cut to `SK6805`, which is another part, and a part-specific symbol
never matches one with another maker's number; footprints also by KiCad's renamed stock names
(`R_0603` -> `R_0603_1608Metric...`) with the same pads. thermocouple adopted: U4/U5's
SK6805-EC15 moved in as `Shared:SK6805-EC15_thermocouple` (drawn unlike the
library's), both board libraries and tables removed, ERC / DRC / every fabrication output
unchanged; the board reads "no board library" and every part is recorded. Found on the way: the
fixes gate rightly would not delete a board-library file with uncommitted changes (commit the
pass first); a KiCad save on a computer without the board's font (Lato) stores the substitute's
outline, and kicad-cli's plots of such text vary between runs, so outputs comparisons cannot be
trusted for it until the font is installed (a check for missing fonts belongs in the scan).

Dry runs on the CTL boards (not adopted - their turn comes later): CTL-Arm's rescued symbols
found as `Connector_Generic:Conn_01x04` and `Shared:STM8S003F3`, only KiCad 5's TEST symbol
moved in. CTL: 35 parts matched, 30 to move in - among them KiCad 5's own `C_0603`, `R_0603`,
`LED_0603`, `SOT-23-5`, whose pads differ from KiCad 10's in place as well as size. **Open, for
CTL's turn:** keep that old geometry in the shared library (what the rules say today), or move
the CTL boards to KiCad 10's footprints as a deliberate copper change judged by DRC (F-SWAP).
Also for Y4: a matched footprint whose drawing differs from the library's is relinked but keeps
the board's drawing until a refresh; Sync should take the library's copy (decision 7).

Order against the boards (PLAN.md §6.4): **Y1 at once** - it is small and shows the size of the
job on every board; **Y2 and Y3 before force**, so that every board from the next one on
leaves Stage 3 synced, and thermocouple is re-run through Sync as Y3's test. Y4 and Y5
with Stage 4. The CTL boards and robot-main are adopted after the sensor boards, when their turn comes.

## 18. Sources

Survey: every configured project's own `sym-lib-table` / `fp-lib-table` and placed parts,
read with `project.read_project` and `KiCadEnv.for_project`, 2026-10-18. KiCad behaviour
(copies in the design, ERC / DRC library comparisons, project tables): the KiCad 10 files and
the tool's PHASE0-RESULTS. The thermocouple pass of 2026-10-18 (CHECKS-AND-FIXES.md),
which did §8 by hand for one board.
