# KiCad project guidelines (for use with KiCadSanity)

To use KiCad and KiCadSanity effectively, every KiCad project should follow these guidelines.

## 1. Parts come only from shared libraries

**No board (project-local) libraries.** Every symbol, footprint and 3D model comes from a shared,
git-tracked library: the shared library or KiCad's own. Why:

- KiCad records where a part came from only as a nickname. `Shared:XYZ` could have come from
  any library called "Shared".
- If a project defines its own library with the same nickname as a shared one, KiCad uses the
  project's copy and ignores the shared library.
- Standard parts only work if each part exists once. Board libraries hold their own copies of
  common parts, which drift apart.
- Managing a part's symbol, footprint and 3D model takes time. Splitting that across several
  libraries, when the part is used on several boards, wastes effort.
- Comparing a board's copy against a local library, the shared library and KiCad's libraries
  creates too many combinations to resolve sensibly.

What to do instead:

- **New part:** add it to the shared library first, with symbol, footprint and 3D model
  (`kcs part add` can fetch it from LCSC). Then place it.
- **A part that really must differ on one board:** make a variant in the shared library, named
  `<part>_<board>`. Never create a local library for it.
- **3D models are files in the shared library, linked from the footprint, never embedded** (see
  section 2). No model files in the project folder, and no paths to personal folders.
- **Part numbers:** a symbol for a specific part carries its `Manufacturer Part`, `Manufacturer`
  and `LCSC Part #`. Generic symbols (Device:R, Device:C) get those numbers on each placed part.
- **Use the standard part** for a value where one exists. If a part deliberately isn't
  standard, add a `Special` field to it giving the reason (for example "0.1% divider" or "25V").

A board that still has a library of its own can be brought into line with `kcs sync adopt`:
each part is matched to an identical shared part or moved into the shared library, the board is
relinked, and its library is removed.

## 2. 3D models are linked, not embedded

KiCad can embed a 3D model inside a footprint, and the footprint then carries it onto every
board that uses it. That makes every file that holds it bigger and slower to work with. KiCad
keeps one copy of each model per board, but a STEP model is typically 0.3-1.5 MB, and a board
has dozens of different packages.

Measured on plant-growth (211 footprints, 28 different embedded models), KiCad 10.0.0,
27 Oct 2026, against a copy of the board with only the model data taken out:

| | Models embedded | Models linked |
|---|---|---|
| Board file | 13.8 MB (88% of it model data) | 1.6 MB |
| Open the board | 0.85 s | 0.45 s |
| Open and save the board | 1.2 s | 0.5 s |
| Each local-history snapshot (every save and close) | 1.75 s, adds 9.4 MB | 0.3 s, adds 0.35 MB |
| Shared footprint library (138 footprints): size / load | 21 MB / 2.0 s | 1.4 MB / 1.0 s |

Each extra second looks small, but you pay it on every save, autosave and close. They add up:

- the board's KiCad local history (`.history`) reached 163 MB after one morning's work
  (28 snapshots);
- git holds 24 versions of the board as 207 MB of loose objects (20.5 MB once packed);
- the automatic backups (`<project>-backups`) zip the full 13.8 MB each time;
- a footprint that has been refreshed from the library still leaves its model data inside the
  board. KiCad keeps embedded files that nothing uses any more, and saves them again.

What to do instead:

- **Keep the model as a file in the library's `.3dshapes` folder** (for example
  `Shared.3dshapes/SOT-23-6_L2.9-W1.6-P0.95.step`), committed with the library, named after
  the package or part.
- **Point the footprint at it through the library's path variable**, for example
  `${SHARED_LIB}/Shared.3dshapes/<name>.step`. That variable must have the same name on
  every computer, because the board stores the path as written.
- **KiCad's own footprints keep KiCad's own models** (`${KICAD10_3DMODEL_DIR}/…`).
- **Don't embed.** In the footprint editor's 3D Models tab, choose a file through the library
  variable, and don't choose to embed it. Never use `${KIPRJMOD}`, a relative path or a path to a
  personal folder.
- **A board that already has embedded models:** first fix the library footprints, then take
  fresh copies on the board and remove the leftover data (see below). Check that the board file
  has shrunk.

How KiCadSanity helps:

- **The library's manifest names its variable** (`variable = "SHARED_LIB"` in
  `kicad-library.toml`; the personal library uses `MY_KICAD_SYMBOLS`). `kcs libvar <library>
  --apply` defines it in KiCad on a new computer, and `kcs settings export/import` carries it.
- **Library checks** report a footprint whose model is embedded or reached by a path (L-STR-04,
  L-FP-02), a manifest with no variable (L-STR-10), and a variable this computer lacks (L-STR-11).
- **`kcs link-models <library> --apply`** (dashboard: *Make the 3D models library files*) takes
  embedded models out into `<Nick>.3dshapes` and repoints the footprints, keeping their
  placement. The same model is stored once.
- **Board checks** report a model embedded in the board (P-3D-09), reached by a path that works
  on one computer (P-3D-03), and data that nothing uses any more (P-3D-10). `kcs fix <board>
  --only F-REFRESH,F-EMBED-PRUNE --apply` (dashboard: Improvements) takes fresh copies from the
  library and removes the leftover data.
- **Adding parts and models** (`kcs part add`, `kcs model add`, downloading a missing model,
  `kcs sync adopt`) puts the STEP file in the library's `.3dshapes` folder and links it. It
  never embeds.

Done on plant-growth on 27 Oct 2026: the board went from 13.8 MB to 3.1 MB (the copper
zones were refilled too). Saving went from 1.9 s to 1.3 s, and each local-history snapshot
from 1.2 s and 9.4 MB to 0.3 s and 0.8 MB.

## 3. Schematic, board and library stay in step

- **On a finished board, *Update Symbols from Library* and *Update PCB from Schematic* should
  change nothing.** If either wants to change something, the design isn't finished. KiCad's own
  reports don't make this easy to see (it lists every symbol with "OK" and marks the files
  modified either way), so KiCadSanity says it: `kcs scan` and the dashboard's "KiCad updates"
  show "nothing to change", or exactly what each update would change.
- **Every symbol on a board is identical to its library version.** If a board needs a different
  one, it gets its own symbol in the shared library (a variant). Never edit a symbol only in the
  schematic.
- **No changes made only on the PCB.** Footprint geometry, nets and attributes come from the
  library and the schematic:
  - change a footprint in the library, then update the board;
  - pads that need a net must have a pin on the symbol. For example, connector mounting pads on
    GND need a `…_MountingPin` symbol with MP wired to GND;
  - BOM, position-file and do-not-populate settings are set on the symbol. Test points, mounting
    holes and fiducials stay out of the BOM and position files *on their symbols*.
  - a part soldered by hand after assembly (a connector, say) is **Do not populate** on its
    symbol, and the production export leaves DNP parts out (the Fabrication Toolkit's
    *Exclude DNP*). Never tick *Exclude from board* for it: *Update PCB* then deletes the
    footprint, pads and holes too (sound-main U14, 2026-11-14).
- **Board-only items** (logos, mouse bites) are marked "not in schematic" and kept out of the BOM
  and position files.
- **Every reference is unique**, including logos (G1, G2, not G\*\*\* twice).

## 4. Rule checks

- **ERC is clean:** unused pins get no-connect flags, and power that comes in through a
  connector gets a PWR_FLAG.
- **DRC is clean**, and the schematic and board agree.
- **A deliberate exception to a design rule** becomes a custom rule in the project's
  `.kicad_dru` file with a comment explaining why. For example, connectors placed at the board
  edge on purpose. Don't use exclusions clicked in the DRC dialog or a severity change that turns
  the rule off for the whole board.

## 5. Finishing a board

A board counts as finished when all of these are true:

- `kcs scan` shows no errors, and any remaining warning is waived with a note saying why
  (`kcs waive`);
- `kcs scan` says KiCad's updates have "nothing to change";
- the board has no library of its own, and its sync record (`kcs sync record`) is up to date;
- the board has no embedded 3D models;
- the fabrication outputs have been compared with the previous release (`kcs outputs`), and
  every difference is understood;
- every RoHS question is answered. Certificates you hold for parts that distributors don't list
  go in the library (`kcs rohs-certificate`);
- everything is committed. Changes to the shared library are made on a branch and merged.

## 6. Your computer

- Use KiCad 10 with KiCad 10's own library tables. A table carried over from KiCad 9 points at
  libraries that no longer exist.
- Expect "Loading symbol libraries" to be slow the first time after a restart. This has nothing
  to do with 3D models: KiCad 10 stores its own symbols as 22,713 separate files (246 MB). Reading
  them took 53 s on first opening and about 10 s after that, with Windows Defender scanning each
  file. A Defender exclusion for `C:\Program Files\KiCad\10.0\share\kicad` (needs an
  administrator) cuts this down.
- Define each shared library's path variable (section 2) under the same name on every computer.
- Install every font your boards use (for example Lato). Without it KiCad substitutes another
  font and saves that font's shapes into the board.
- Close a board in KiCad before running KiCadSanity improvements on it.
- When moving to another computer, use `kcs settings export` and `kcs settings import`.
