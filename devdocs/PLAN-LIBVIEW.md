# KiCadSanity — Plan: seeing a library's parts, who uses them, and removing what is not needed

Status: **decided**, 2026-10-03 (the user: yes to every proposal in §10). Companion to
`PLAN-LIBRARIES.md` and `PLAN-COMPONENTS.md`.

## 1. The goal

On a library's page, every part should be visible the way Ultra Librarian shows a component:
its **symbol**, its **footprint** and its **3D model** side by side as decent-sized pictures -
a picture grows while the mouse is over it, a click opens a viewer (the symbol and footprint
large and zoomable, the 3D model turnable). Each part says **which boards use it**, or that none
does. And a person can **tick the parts they do not need and remove them** - shown first, made
in one go, undoable.

2026-10-03: *"For each entry in a library I would like there to be a folding section in
the UI where the symbol, footprint and 3D model can be viewed as decent-sized thumbnails -
similar to the view Ultra-Librarian gives for a component - and also allow hover to enlarge
this temporarily and clicking to go into a viewer. I would also like the library view to show
which projects use which components - if they are used at all - and allow deletion of
components if the user decides they are not needed. A checkbox at the start of each library
entry along with options to delete would be nice."*

## 2. What already exists and gets reused

| Need | Already there |
|---|---|
| Every symbol / footprint / model of a library, with its nicknames | `catalogue.read_library` (cached by size + mtime) |
| Which boards use which part, and what no board uses | `catalogue.uses`, `used_by_text`, `unused` (the "Used by" column) |
| A symbol's footprint (its Footprint field), a footprint's models | `Entity.footprint`, `Entity.models` |
| Removing a symbol from its library / a footprint file | `libops._remove` (symbols that others `extends` are kept) |
| Every write shown first, one undo entry, the page rescanned | jobs (`jobs.py`, `ui_jobs.py`), `fixes.apply`, `undo` |
| A footprint with its 3D model on a scratch board, rendered by KiCad | `workers/scratch_board.py`, `parts/render.py` |
| A cache folder outside every repository | `modelfetch.cache_dir()` |

What KiCad 10's command line does, measured on Kicad-Libs (2026-10-03):

| Picture | Command | Speed |
|---|---|---|
| Symbol, SVG | `kicad-cli sym export svg` - a `.kicad_sym` file, not a `.kicad_symdir` folder | ~0.2 s per file; a whole library at once if its symbols are first put in one temporary file |
| Footprint, SVG | `kicad-cli fp export svg <folder.pretty>` (the output folder must exist) | the whole of `Shared.pretty` (189) in ~1 s |
| 3D, a still picture | scratch board + `kicad-cli pcb render` | ~0.5 s for a small model, more for a large STEP |
| 3D, to turn in the browser | scratch board + `kicad-cli pcb export glb` (glTF) | ~0.6 s; NiceGUI's `ui.scene` shows glTF with orbit controls |

## 3. What an entry is

A part in a library is not one file: the symbol lives in the symbol library, its footprint in
the footprint library, the 3D model inside the footprint (or beside it). An **entry** is what a
person thinks of as one part:

- **a symbol**, with the footprint its Footprint field names (when that footprint is in this
  library) and that footprint's 3D model(s);
- **a footprint no symbol of the library names**, on its own (with its models) - e.g. a
  mounting hole, a logo, or a footprint left behind;
- **a loose 3D model file** no footprint uses (the restructure lists these already).

A footprint named by several symbols (`R_0603` for every resistor) appears in each of their
entries, marked "shared with N other parts" - it is never taken away with just one of them.

Each entry shows: name, value / description, its part numbers (LCSC #, Mouser #, ...), and
**who uses it**: the boards using the symbol and the boards using the footprint (by reference:
`sound-main (R1, R2)`), or "used by no board KiCadSanity knows".

## 4. Pictures

- **Made by KiCad**, as above, in the background, never on the page's own thread.
- **Kept** in the cache (`.../KiCadSanity/cache/pictures/`), named by a hash of what was drawn
  (the symbol's or footprint's text, plus the model file's content for 3D) - a changed part gets a
  new picture by itself, an unchanged one is never drawn again (`no-process-lifetime-caches`).
- **Served** to the page from that folder.
- **Order**: the page's visible entries first, then the rest of the library; the first time
  Kicad-Libs is opened that is a few minutes for the 3D pictures, after that nothing.
- **Look**: the symbol in KiCad's schematic colours, the footprint with copper, silk, courtyard
  and fab layers (the editor's colours), the 3D model on a small square of board seen from the
  top-left at an angle. A part with no 3D model says so instead of a picture.

## 5. The page

The library's page gets a **Parts** tab beside the existing Symbols / Footprints tables (which
stay, for searching by file):

```
[ ] select all on this page   [ ] only parts no board uses   Filter: [______]   Delete chosen (3)…
──────────────────────────────────────────────────────────────────────────────────────────────
[ ] ▸ BD49K32G-TL     voltage detector     used by: sound-main (U3)            Shared
[x] ▾ SK6805-EC15     LED                  used by no board
      ┌──────────┐ ┌──────────┐ ┌──────────┐
      │ symbol   │ │ footprint│ │ 3D model │    LCSC # C2909059 · footprint LED_4492
      └──────────┘ └──────────┘ └──────────┘    (shared with: none) · model embedded
```

- **A checkbox** at the start of each entry; **"select all on this page"**; **"only parts no
  board uses"** (the usual reason to delete).
- **The fold**: three pictures, ~180 px. **Hover**: the picture grows (~3x) above the page while
  the mouse is on it. **Click**: the viewer.
- **The viewer**: the symbol and the footprint as large SVGs with zoom and pan; the 3D model
  turnable (glTF in `ui.scene`), with the top / angled / side stills beside it; "Open in KiCad's
  editor" for the real thing.
- Paged (25 entries a page, as the other tables), so a library of hundreds stays quick.

## 6. Removing parts

**Delete chosen…** is an improvement like the others: worked out first, nothing written, shown,
made on one press, one undo entry, the page scanned again.

What it shows, per chosen entry:
- the symbol: removed from its library (the file, in a `.kicad_symdir`);
- the footprint: removed **only if** no other symbol of the library names it and no board uses
  it - otherwise "kept: also the footprint of R1206, R0805" / "kept: used by car";
- the 3D model: goes with its footprint when embedded; a loose model file only when nothing
  else refers to it;
- symbols that `extends` the chosen one: it is kept, and that is said.

Rules (§10 asks about each):
- **A part a known board uses** is not offered for deletion by default - the board keeps its own
  copy, but "Update from library" would no longer find it. Deleting it anyway is a deliberate
  extra choice.
- **"Used by no board"** means no board *KiCadSanity knows* (`unused-is-not-removable`): the page
  says how many boards it knows, and boards it does not know may use the part.
- **Undo** puts every removed file back. Deletion is not held up by uncommitted changes in the
  library (`no-toll-gates-undo-instead`); git, once committed, is the second way back.

## 7. Phases

| Phase | What | Done when |
|---|---|---|
| **V1 Entries** | `libview.py`: the entries of §3 from the catalogue, with usage; `kcs libview <library>` prints them | every symbol, footprint and loose model of Kicad-Libs and MyKiCadLibrary is in exactly one entry (or shared, marked so) |
| **V2 Pictures** | `pictures.py`: symbol / footprint SVGs and 3D stills, in the background, cached by content | all of Kicad-Libs drawn once; a changed part redrawn, nothing else |
| **V3 Parts tab** | the list of §5: checkboxes, folds with pictures, hover to enlarge, filters, paging | the pictures show while they are being made (a placeholder until each is ready) |
| **V4 Viewer** | zoomable symbol / footprint, turnable 3D (glTF), stills, "Open in KiCad" | |
| **V5 Delete** | the improvement of §6, with undo | removing the parts no board uses from a copy of Kicad-Libs leaves every board's links intact |

V1 first, and shown to the user as `kcs libview` before any picture is made - as with the component
record, the grouping must be right before it is drawn.

**Progress.** V1 built 2026-10-03: `libview.py`, `kcs libview <library> [NAME...] [--unused]
[--json]`, `tests/test_libview.py`. Kicad-Libs: 472 entries - 104 parts, 354 footprints on
their own, 14 loose model files; every symbol and footprint in exactly one entry (4 footprints
shared). A symbol naming a KiCad footprint keeps where KiCad finds it, for its picture. Three
symbols' Footprint fields still name a merged sub-library (`Shared_Opto:LED_4492`): the
entry links the footprint and says the field is out of date. MyKiCadLibrary holds
`EC1110120201_with_knurled_SHAFT` twice (`Symbols/` and a `LIB_...` download folder).

V2-V4 built 2026-10-03: `pictures.py` (symbols and footprints exported in one batch each;
3D stills from scratch boards made in one run of KiCad's Python, `workers/scratch_boards.py` -
starting it costs ~2 s, per footprint that was the whole time; tall parts zoomed out; glTF on
demand for the viewer), `ui_libview.py` (the library page's Parts tab, first and default: an
entry per part with three pictures - footprints on KiCad's dark background - that grow under
the mouse; a click opens the viewer: symbol and footprint with a zoom slider, the 3D model
turnable). Pictures for all of Kicad-Libs: 55 s the first time (104 symbols, 402 footprints,
154 3D stills), nothing after. Found on the way: a batch spoiled by one symbol KiCad cannot
load (now drawn one by one when that happens), and a derived symbol whose base is in another
file of a folder library (now found, and its units renamed so KiCad loads it). Next: V5,
deleting chosen parts.

2026-10-04 (the user: "shrink each item's vertical space - more like the Symbols view but with the
expansion mechanism; 100 items per view"): the Parts tab is a table - one compact row per part
(checkbox, arrow, part, sub-library, value, footprint, 3D, used by), the arrow folds out the
pictures and details under the row, 100 rows a page. V5 built: `libview.plan_delete` and
'Delete chosen…' (with 'also parts boards use'), a job like the other improvements; a delete
relies on the undo copy, not git (`fixes.apply(undo_is_enough=True)`). What goes is worked out
first, so a footprint shared with a part that stays (because a board uses it) stays too - a
bug the test caught. Dry run on Kicad-Libs: the 444 entries no board uses -> 464 files
(78 symbols, 372 footprints, 14 model files), none used by a kept part or a board.

## 8. Speed

- Entries come from the catalogue the dashboard already builds (no extra reading).
- Pictures: ~1 s for all footprint SVGs of a library, a few seconds for its symbols, ~0.5-2 s
  per 3D still and per glTF; made once, in the background, by order of what is on screen.
- The page never waits for a picture: a placeholder until it is ready.

## 9. Testing

- Entries: small synthetic libraries - a symbol with its footprint, a footprint shared by two
  symbols, a footprint no symbol names, a derived symbol (`extends`), a loose model.
- Pictures: the cache name changes when the part changes and not otherwise; a failed drawing
  gives a "could not be drawn" placeholder, never a broken page.
- Deletion: a shared footprint is kept; a used part is not offered without the extra choice;
  undo puts every file back byte for byte; the boards' links are untouched (`kcs parts` before
  and after).
- The page: the user-driven UI tests (tick, delete chosen, see the plan, make it, undo).

## 10. Decisions (2026-10-03: yes to every proposal below)

In short: entries as in §3; a part a board uses is deleted only behind an extra tick that lists
the boards; deletion works with uncommitted changes, undo being the way back; a footprint only
the deleted symbol names goes with it, shown; the 3D model turnable in the page plus stills;
pictures for the whole library made in the background when its page is first opened; the user's
libraries only.

### The questions as they were asked

1. **What an entry is**: a symbol with its footprint and model, plus footprints no symbol names,
   plus loose model files (§3) - is that the grouping? (Proposed: yes.)
2. **Deleting a part a board uses**: not offered at all, or offered behind an extra "delete it
   anyway" tick that lists the boards? (Proposed: behind the extra tick.)
3. **Deletion and git**: allowed with uncommitted changes in the library, undo being the way
   back (proposed - as every other write), or only for files committed in git?
4. **A footprint named by the chosen symbol and nothing else**: removed with it automatically
   (proposed: yes, and shown), or always a separate tick?
5. **The 3D viewer**: turnable in the page (glTF, proposed) plus stills, or stills only plus
   "Open in KiCad"?
6. **Pictures**: made for the whole library in the background when its page is first opened
   (proposed), or only when an entry is unfolded?
7. **KiCad's own libraries**: this view for the user's libraries only (proposed), or also browsable for
   KiCad's stock libraries (thousands of parts - pictures on demand only)?
