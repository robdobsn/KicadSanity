# Phase 0 — Spike Results

Date: 2026-09-18 · KiCad 10.0.1 (Windows) · Python 3.14.4 · Scripts in [`spikes/`](../spikes/)

All experiments ran on copies in a temp folder; no project, library or KiCad config was
modified.

| # | Spike | Result |
|---|---|---|
| 1 | Lossless parser round trip | **Pass** |
| 2 | KiCad environment resolution | **Pass** (after one fix) |
| 3 | Footprint swap via pcbnew worker | **Pass**, with two gotchas |
| 4 | KiCad launchers | **Deferred** (needs a desktop session) |
| 5 | `kicad-cli` JSON reports | **Pass** |
| 6 | Library conventions (variables, aliases, folder libs) | **Pass** |
| 7 | Embedded 3D models | **Pass — but not the way the plan assumed** |

## 1. Lossless parser — pass

`kcs dev roundtrip`: parse → serialise is byte-identical for **16,298 files / 536 MB**:
every `.kicad_sch/.kicad_pcb/.kicad_sym/.kicad_mod` in the user's projects (646 files, all
KiCad generations present) and the complete stock symbol + footprint libraries. ~8 MB/s.
Handles CRLF files, BOMs and `|…|` embedded data blocks.

One stock *demo* footprint (`CONN-SMD_5P-P0.50_HCTL_…kicad_mod` in `royalblue54L_feather`)
has content after its top-level list and is rejected with a clear error. Policy: a file
that does not parse is reported as an issue and never edited.

## 2. Environment resolution — pass

`kcs env` / `kcs sources <project>` find the install, config dir, built-in + user path
variables, global + project library tables (including the chained `(type "Table")` row to
the stock table) and folder-style symbol libraries.

- Sound Sensor boards classify exactly as the manual investigation found:
  Main — symbols 19 local, footprints 23 local, models 17 missing / 6 none;
  Mic — 7 local, 7 local, 3 missing / 4 none.
- Healthy control (`pi-hat`): first run showed 135 false "missing" models.
  **Cause:** old footprints reference `….wrl`; KiCad no longer ships VRML and silently falls
  back to the same-named `.step`. The resolver now mirrors that fallback → 3 missing, all
  genuine (a footprint since removed from the stock library).
- Older-version variable names (`${KICAD8_3DMODEL_DIR}`, `${KICAD9_…}`) resolve to the
  current install's directories, as in KiCad.
- Format-version gate works: 9 of 12 projects in the test tree are pre-KiCad-10 and are
  reported "needs KiCad upgrade" rather than analysed (D14).
- Real findings surfaced on the dev machine (not bugs): a global symbol-table row pointing
  at a file that does not exist; ~12 symbol nicknames used by one project that are not
  registered. *(Correction, 2026-09-18: an earlier version of this note said that project's
  own tables pointed at a non-existent `../KiCad_Libs/`. That was wrong - the folder exists
  and is a project-relative library, a third kind of library location: inside the projects'
  repository, referenced through `${KIPRJMOD}/../…`. Its footprints reference 3D models the
  same way, which only resolves from a project beside it - the library scan must evaluate
  such paths relative to the library itself instead of reporting "undefined KIPRJMOD".)*

## 3. Footprint swap via pcbnew — pass, two gotchas

Swapped bottom-side `C2` on the Mic board from the imported `C0603` to stock
`Capacitor_SMD:C_0603_1608Metric` using KiCad's bundled Python. Position, rotation, side,
reference, value and pad nets all preserved; graphics correctly landed on `B.*` layers;
stock 3D model reference came with it.

- **Gotcha 1 — crash:** `FOOTPRINT.Flip()` on a footprint that has not been added to a
  board is an access violation (process dies, no Python exception). Always `board.Add()`
  first, then position → flip → rotate. The worker must run as a subprocess (it already
  does) and treat a non-zero exit as a failed fix.
- **Gotcha 2 — zones:** the stock pad is larger than the EasyEDA pad, so the un-refilled
  GND zone produced a real clearance error in DRC. After any swap the worker must refill
  zones, and DRC-verify is mandatory (already in the fix loop).
- `pcbnew.FootprintSave()` fails on an empty `.pretty` folder (plugin auto-detect returns
  `None`); use `PCB_IO_MGR.FindPlugin(PCB_IO_MGR.KICAD_SEXP)` explicitly.

## 4. Launchers — deferred

`kicad.exe`, `eeschema.exe`, `pcbnew.exe` are present. Opening them needs an interactive
desktop, so command lines (open project / schematic / board / a specific library item) will
be confirmed when the dashboard's launch buttons are built in Phase 2.

## 5. `kicad-cli` JSON — pass

`kicad-cli sch erc --format json` and `pcb drc --format json [--schematic-parity]` parse
cleanly. DRC keys: `violations`, `unconnected_items`, `schematic_parity`; each violation
has `type`, `severity`, `description`, `items[{description, pos, uuid}]`. ERC nests
violations under `sheets[]`. Item `uuid`s let issues be tied back to parsed objects.

Note for symbol relinking: if a symbol's `lib_id` has no matching entry in the sheet's
embedded `lib_symbols`, KiCad treats the symbol as broken and skips library checks for it.
Any `lib_id` edit must rename the embedded copy too (top entry `Nick:Name`, unit
sub-symbols `Name_<unit>_<style>`). The spike does this with KiCadSanity's editor.

## 6. Library conventions — pass

Tested against real KiCad using a scratch config (`KICAD_CONFIG_HOME`):

- user path variable in a table URI (`${KICAD_LIB_1}/Symbols`) — **honoured**;
- **two nicknames pointing at the same library** (legacy aliases, D15) — both resolve;
- **folder-style symbol library** (one symbol per file, table type `KiCad`) — resolves;
- `KICAD_CONFIG_HOME` has the version folder appended (`<home>/10.0/`).

Evidence: KiCad reported `Symbol 'RP2350A' doesn't match copy in library 'New'` and
`…'Old'` (so it loaded the symbol through both nicknames) and `configuration does not
include the symbol library 'Bogus'` for the control.

Bonus: this gives the test suite a way to run real KiCad against a throw-away config
without touching the user's settings.

## 7. Embedded 3D models — pass, with design changes

**KiCad's Python cannot embed files.** `FOOTPRINT.GetEmbeddedFiles()` exists but the
`EMBEDDED_FILES` class is not exposed. → KiCadSanity writes the block itself
([`embed.py`](../src/kicadsanity/embed.py)), which the plan had as the fallback.

**Format** (learned from KiCad's own demo footprints): zstd-compressed data, base64,
76-character lines between `|` bars; `(checksum "…")` is MurmurHash3 x64-128 with seed
`0xABBA2345` over the uncompressed bytes; model reference `kicad-embed://<name>`.

**Checksum trap — the important one.** KiCad's streaming hash had a bug in its final
partial block. Upstream has fixed it and kept the old routine (`addDataV1`) for verifying
existing files. Measured with the installed KiCad 10.0.1 (load + re-save):

| Checksum written | KiCad 10.0.1 |
|---|---|
| legacy (buggy) form | **kept**, re-saved with a legacy checksum |
| corrected form | **silently dropped the embedded file** |
| wrong | silently dropped |

So the legacy form is the only checksum every KiCad version accepts, and is what the
KiCadSanity writes. All 45 embedded files in KiCad's demos verify (43 legacy, 2 where the
forms coincide because the length is a multiple of 16). New check: an embedded file whose
checksum the installed KiCad would reject (it will vanish on the next save).

**Boards de-duplicate.** Placing two footprints carrying the same embedded model grew the
board by one model, not two: data is stored **once at board level**, and each footprint
keeps a `(file (name …) (type model) (checksum …))` stub without data. Consequences:

- embedding into a footprint *on a board* = data at board level + stub in the footprint;
- names share one namespace per board, so embedded names must be unique and meaningful
  (use the part/model name, never a generic `part.step`);
- repeated parts (six 0603s) cost one copy — the bloat risk is smaller than feared.

**Size:** the 1.4 MB EasyEDA C0603 STEP embeds as ~343 KB of text.

## Plan changes made as a result

- Embedding is done by KiCadSanity's own writer, not the pcbnew worker; legacy checksum.
- Board-level storage + per-footprint stubs; unique embedded names.
- Model resolver mirrors KiCad's `.wrl` → `.step` fallback.
- pcbnew worker rules: `Add()` before `Flip()`, refill zones after swaps, explicit IO plugin.
- Relinking a symbol renames its embedded `lib_symbols` copy as well.
- New checks: embedded checksum would be rejected; KiCad file does not parse.
