# KiCadSanity — Plan: one record per component, and every number built from it

Status: **decided**, 2026-10-03 (the user: yes to the plan and to every proposal in §9). Companion to
`PLAN.md`, `PLAN-LIBRARIES.md`, `PLAN-PARTS.md` and `PLAN-OUTPUTS.md`.

## 1. The goal

For every component on a board, it should be plain:

- for its **symbol**, its **footprint** and each of its **3D models**: where it comes from, whether
  the board has its own copy (in practice always, for symbols and footprints), and whether that
  copy is **the same as the library's copy** - or exactly how it differs;
- whether the same part is **also in another library** (one of the user's, or KiCad's own), and whether
  it is the same there;
- whether anything else is **odd** about it (a symbol whose Footprint field names another
  footprint, pins that do not match pads, a model off its pads);
- and the counts on the dashboard are **totals of exactly these records**: a number can be
  clicked to show the components it counts, and the two can never disagree.

2026-10-02: *"Ultimately I would like to be able to see clearly for each symbol, footprint
and 3D model whether it was embedded, whether the embedded version was the same as the library
version(s) and whether there were other anomalies. Clearly this needs to be done at a component
by component level but the stats should relate directly to this analysis."*

## 2. What is there today, and what is wrong with it

### 2.1 What is collected per component

`scan._part_rows` builds one row per reference designator:

| Part | Collected | Not collected |
|---|---|---|
| Symbol | its link (`Nick:Name`) and whether the link resolves (`classify`) | whether the schematic's own copy matches the library's copy |
| Footprint | its link, whether it resolves, which side of the board | the comparison with the library copy (it exists, `swap.library_difference` / `attribute_change`, but runs only for parts KiCad's DRC flags, and the result lands only on the Issues tab) |
| 3D model | the "worst" kind across the part's models | which file; whether it is the model the library's footprint uses; whether it sits on its pads |
| Findings | how many name this reference | - |

### 2.2 What is wrong (measured on the user's boards, 2026-10-02)

1. **The dashboard's counts are not counts of components.** Symbols are counted per schematic
   symbol (a multi-unit part counts once per unit), 3D models per model reference:

   | Board | Parts | Symbol count | For references |
   |---|---|---|---|
   | pi-hat | 198 | 206 | 197 |
   | current-voltage-power | 117 | 121 | 117 |
   | car | 176 | 172 | 92 |
   | VL53L5CX-module | 16 | 11 | 7 |

   (car's 172 symbols for 92 references points at repeated references across sheets - to be
   understood in phase C1, not guessed at.)
2. **A multi-unit symbol keeps one unit in its Parts row** (the last one read), and a part with
   several models keeps only the worst kind.
3. **"Same as the library" is never collected for symbols**; for footprints only when DRC flags
   them; for models never.
4. **"missing" means two different things**: "the library has no part of that name (the board
   has its own copy)" and "no copy anywhere".
5. **Only the linked library copy is considered.** The catalogue knows when the same part is in
   another library or in KiCad's stock libraries; that is not recorded against the component.
6. **A nickname can mean a different library on a different board.** pi-hat's own library
   table says `Shared` is `old-pcbs/KiCad_Libs/footprints/Shared_library.pretty` (it exists -
   and it is not Kicad-Libs); mini-board's points `Shared` at `/home/someone/...`. The columns
   say "library" for both meanings.
7. **The words are not self-explanatory**: "local", "external", "none", "exempt".

## 3. What already exists and gets reused

| Need | Already there |
|---|---|
| Read schematics and boards losslessly, with every symbol instance and its embedded copy | `project.read_project`, `sexpr` |
| Where a link leads: global or project table, stock or not, folder present | `classify._classify_lib_item`, `kicadenv` tables |
| A symbol's identity with its own name removed | `project.symbol_fingerprint` |
| Symbols compared in words: pins, types, footprint, drawing | `signatures.compare`, `settle.understand` |
| Footprint on the board against the library copy, both sides of the board, attributes | `swap.library_difference`, `swap.attribute_change` |
| The same part elsewhere: by name and by logical identity | `catalogue.same_name`, `catalogue.same_thing`, `signatures` |
| Where a model resolves; its geometry; whether it sits on its pads | `kicadenv.resolve_model`, `stepgeom.bounding_box`, `modelalign.align` / `check_without_outline` |
| KiCad's own verdicts: `lib_symbol_mismatch`, `lib_footprint_mismatch`, parity | `kicadcli.run_erc` / `run_drc` |
| Part-number fields | `partfields` |
| No caching on path alone in the long-running dashboard | key on size + mtime (`_cached`) |

## 4. The record

One record per **component** (reference designator). Every field is a state from a short fixed
list, plus the words that explain it. Each state is decided once, here, and nowhere else.

### 4.1 Symbol (all units together)

| Field | States |
|---|---|
| `link` | the lib id, e.g. `Shared:BD49K32G-TL` (several units with different links: each listed, and that is itself an anomaly) |
| `link_state` | `resolves` · `nickname-unknown` · `nickname-redefined` (this board's own table gives the nickname another library) · `folder-missing` · `name-not-in-library` · `no-nickname` |
| `library` | where the link leads, by nickname and by folder: `Shared` = `Kicad-Libs/Shared.kicad_symdir`; KiCad's own: `KiCad: Device` |
| `own_copy` | `yes` · `no` |
| `vs_library` | `identical` · `drawing-only` (text, graphics, pin positions) · `pins-differ` · `footprint-field-differs` · `not-compared` (link broken) - with the differences in words |
| `elsewhere` | the same name or the same part in other libraries / KiCad stock, each `identical` or how it differs |

### 4.2 Footprint

| Field | States |
|---|---|
| `link`, `link_state`, `library` | as for the symbol |
| `side` | `front` · `back` |
| `own_copy` | always `yes` (a board holds its footprints) |
| `vs_library` | `identical` · `rounding` · `attributes-differ` (which: BOM, placement file, SMD / through-hole, DNP) · `pads-differ` · `drawing-differs` · `model-reference-differs` · `not-compared` |
| `kicad_says` | KiCad's `lib_footprint_mismatch`, when DRC was run (a second opinion, shown beside ours; a disagreement is itself worth a look) |
| `elsewhere` | as for the symbol |

### 4.3 3D models (each of them)

| Field | States |
|---|---|
| `reference` | the model reference as written |
| `where` | `embedded` · `kicad` (KiCad's model folder) · `file` (a file on this PC) · `not-found` · `none` · `none-needed` (holes, test points, logos - `classify.needs_no_model`) |
| `vs_library_model` | `same-model-same-placement` · `same-model-moved` · `other-model` · `library-has-none` · `not-compared` - comparing the model the board's footprint uses with the one the library's footprint uses, by file content where both can be read, not by name |
| `placement` | `on-its-pads` · `off-its-pads` (by how much) · `above-the-board` · `not-checked` |

### 4.4 The part as a whole

| Field | What |
|---|---|
| `fields` | value, MPN, manufacturer, LCSC / Mouser / Farnell numbers, in BOM, DNP |
| `consistency` | the symbol's Footprint field names the board's footprint; the symbol's pin numbers are the footprint's pad numbers; on the board and in the schematic (or board-only, deliberately) |
| `findings` | every finding for this reference, each with its improvement or its decision |

### 4.5 The counts

Each dashboard number is a count of records by one field, so it can be clicked:

- **Symbols**: by `library` and `vs_library` - e.g. `Shared 12 (11 identical, 1 differs) ·
  KiCad 40 (all identical) · not linked 2`
- **Footprints**: the same
- **3D models**: by `where`, with `placement` problems called out - e.g. `embedded 19 ·
  KiCad 5 · not found 1 · off its pads 1`

KiCad's many stock libraries are one "KiCad" count; hovering shows the breakdown (`Device 31,
Connector 6, ...`). A nickname this board redefines is marked as the board's own, so pi-hat's
`Shared` cannot be read as Kicad-Libs.

## 5. Words in the dashboard

| Now | Proposed |
|---|---|
| library | the nickname: `Shared` |
| stock | `KiCad` (the library on hover) |
| local | `not linked` (the board's own copy only) |
| missing | `not in <nickname>` (own copy) or `not found` (no copy) |
| embedded (model) | `embedded` |
| external | `file on this PC` |
| none | `no 3D model` |
| exempt | `none needed` |

A short key on the Projects table says what each means in one line.

## 6. Libraries and nicknames

The Libraries section gets a **Nicknames** column: every nickname KiCad (and any board's own
table) uses for one of the library's sub-libraries - e.g. Kicad-Libs: `Shared` (symbols and
footprints), `Graphics` (`Shared_Graphics.pretty`).

Checks, shown there and on each board concerned:

| Check | Seen on the user's machine |
|---|---|
| a board's own table redefines a global nickname, and to what | pi-hat (`Shared` -> an existing other folder), mini-board (`Shared` -> `/home/someone/...`) |
| a board's own table has an entry that points at nothing | thermocouple, robot-main |
| a sub-library is registered under another name than the one boards use | `Graphics` for `Shared_Graphics.pretty`; boards ask for `Shared_Graphics:` |
| one sub-library is registered under two nicknames | - |

KiCad does not allow two entries of one nickname in one table, so the clash is always "a board's
own table against the global one" - which is the case above.

Improvements where they are safe (each evaluated, shown, made on a yes, undoable): remove a dead
board-table entry; remove a board-table entry that shadows the global one once its parts are
all found in the global library; register a sub-library under the name boards use.

## 7. Phases

| Phase | What | Done when |
|---|---|---|
| **C1 Collect** | `components.py`: the record of §4 for one project, from what is already read; `kcs parts <project>` prints it (table and `--json`). Nothing in the dashboard changes. | it runs on all of the user's boards without an error, and every count of §2.2 is explained |
| **C2 Check it** | Run it across the user's boards with the user: car's 92-vs-176, multi-unit parts, pi-hat's `Shared`, the J1-J4 attribute case, U1 / U14 models. Correct the record where it is wrong before anything is shown. | the user agrees the record says what the boards are |
| **C3 Parts tab** | Rebuilt on the record: one row per component, symbol / footprint / model columns with their states, a row opens the detail with the differences in words, filters by any state. | the old `_part_rows` is gone |
| **C4 Counts** | The Projects table's Symbols / Footprints / 3D columns built from the records (§4.5), nicknames named, clickable to the Parts tab filtered; the words of §5 and a key. | every number on the dashboard can be clicked to the components it counts |
| **C5 Nicknames** | §6: the Libraries column, the checks, the improvements. | the four checks run on every scan |

C1 and C2 come first and change nothing visible: the point is to be sure the data is right
before it is presented.

**Progress.** C1 built 2026-10-03: `components.py`, `kcs parts <project> [REF...] [--detail]
[--json] [--quick]`, tests in `test_components.py`. Runs on all 12 boards, under 10 s each.
Found and fixed on the way: an embedded model stored as a stub in the footprint (data at board
level); pin types alone are `pin-types-differ`, not `pins-differ`; EasyEDA outlines left 280 mm
from their parts on robot-main (stale outlines are now ignored - the 3D alignment improvement would
have moved those models off the board); unannotated graphics (`G***`) are components of their
own; `kcs` output with Ω failed on a redirected Windows console. C2 (review with the user) is next.

C2, first round (2026-10-03, sound-mic and current-voltage-power): four false
differences found and fixed - footprints' drawings are now compared as shapes (a rectangle is
its four-point polygon; within 0.01 mm), "also in" for a footprint whose link is broken judges
the placed copy placement-aware, do-not-populate / left-out-of-the-BOM are the board's own
choices (and a fresh copy now keeps left-out-of-the-BOM, which it did not), and how a 3D model
is referred to is no footprint difference. Footprints identical to their library across all
boards: 535 -> 776 of 984. Open from the review: boards still linked to
`Shared_Connectors` / `Shared_Housings_Misc` (relink improvement), a library footprint
with its 3D model twice (`Shared:242432`), F1's 4-pin symbol on a 2-pad fuse holder.

C3 built 2026-10-03 (the user: "I can't be sure of the results until I see it working in the UI"):
every scan carries `components` per project; the Parts tab (`ui_components.py`) shows them,
with the totals as chips that filter the table to exactly the parts they count, and a part
opens its whole record above the existing actions. A one-project rescan reuses the last full
scan's catalogue (`State.parts_index`; 0.8 s instead of 6 s). Still on the old rows
(`scan._part_rows`): RoHS and the part dialog's actions - to move onto the record before the
old rows go. A project in an old KiCad format (robot-main) has no record until it is upgraded, as
before.

C4 built 2026-10-03: the Projects table's Symbols / Footprints / 3D models cells are chips
from the record - one per library by nickname (`Shared 16 (2 differ)`, `KiCad 10`, `not
linked 1`), per place for models, coloured by the most serious state; clicking one opens the
project's Parts tab showing exactly those parts. The Parts column counts components. The
colour key explains the words. Next: C5 (nicknames in the Libraries section, and the checks).

C5 built 2026-10-03 (`nicknames.py`): a Nicknames column in the Libraries table; on a board,
P-TBL-02 (its own table redefines a global nickname - where each points, how many parts use
it) and P-TBL-01 (an entry that leads nowhere); on a library, L-NICK-01 (boards ask for a
sub-library by its folder name, KiCad has it under another - only for the part names the
folder really holds: EasyEDA calls every board's own library 'Library') and L-NICK-02 (two
nicknames for one sub-library). Found on the user's machine: pi-hat and mini-board redefine
'Shared'; thermocouple and robot-main have entries for folders that are not there; eight
boards ask for 'Shared_Graphics', which KiCad has as 'Graphics'. The fixes are by hand for
now (the Issues tab says where); improvements for them are the next candidates.

## 8. Cost, speed and testing

- **Speed.** Comparing a symbol with its library copy needs that library symbol: stock symbol
  libraries are large single files (`Device.kicad_sym`), read once per scan and kept in a cache
  keyed on size + mtime (`no-process-lifetime-caches`). Footprints are one file each. Models are
  compared by content hash (already computed for embedded files); STEP geometry only for
  placement, already cached.
- **ERC/DRC are not needed** for the record: KiCadSanity's own comparisons decide it. When a
  scan with ERC/DRC was run, KiCad's verdict is shown beside ours (`kicad_says`).
- **Tests**: small synthetic projects for every state of §4 (including a back-side part, a
  multi-unit symbol, a redefined nickname, a model off its pads); the counts tested as sums of
  records; and a real-boards test (the fixture repository) that the totals equal the number of
  components on each board.

## 9. Decisions (2026-10-03: yes to every proposal below)

In short: `identical` ignores text position, field visibility and rounding (shown in the detail);
KiCad's stock libraries are compared too; other libraries holding the part are always listed in
the detail and counted only when they differ; a 3D model is "the same" by file content; C1-C2
come before any dashboard change; car's repeated references are looked at in C2.

### The questions as they were asked

1. **Same as the library - how strict?** Proposed: `identical` means the same pins, footprint
   field and drawing; a difference only in text position, field visibility or rounding counts as
   identical but is shown in the detail. Is that the line?
2. **Stock symbols.** Compare against KiCad's own libraries too (proposed: yes - most parts on
   the boards are stock, `Device` alone 473)?
3. **"Elsewhere".** List every other library holding the same part, or only when it differs
   (proposed: always listed in the detail, counted only when it differs)?
4. **3D models: same model** decided by file content (proposed), so a renamed copy of the same
   STEP counts as the same?
5. **The order**: C1-C2 before any change to the dashboard (proposed), or the nickname column
   (§6, small) first because it is useful now?
6. **car**: look at its repeated references as part of C2 (proposed), or separately?
