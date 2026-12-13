# KiCadSanity

Keeps on top of a growing number of KiCad 10+ projects and the symbol / footprint /
3D-model libraries they depend on. It checks them, shows what it finds in a dashboard, and
can make the improvements itself: clean up an imported (e.g. EasyEDA) project, bring a
library into one consistent form, find and add parts, check that the parts are listed as
RoHS, and prove that a change leaves the manufactured board untouched.

It runs on your own machine, against your own folders. The command is `kcs`.

How to set up and change a KiCad project so it works with KiCadSanity:
[docs/GUIDELINES.md](docs/GUIDELINES.md).

Status: new and in active development. It has been tried on a handful of real boards and
libraries, not yet widely; expect rough edges. The design notes are in
[devdocs/](devdocs/): [PLAN.md](devdocs/PLAN.md) (the tool as a whole),
[CHECKS-AND-FIXES.md](devdocs/CHECKS-AND-FIXES.md) (every check and improvement, with what
was learned building it), [PLAN-LIBRARIES.md](devdocs/PLAN-LIBRARIES.md),
[PLAN-COMPONENTS.md](devdocs/PLAN-COMPONENTS.md) (one record per component),
[PLAN-LIBVIEW.md](devdocs/PLAN-LIBVIEW.md) (a library's parts, pictured),
[PLAN-PARTS.md](devdocs/PLAN-PARTS.md), [PLAN-STANDARDS.md](devdocs/PLAN-STANDARDS.md)
(standard parts across boards), [PLAN-OUTPUTS.md](devdocs/PLAN-OUTPUTS.md) and
[PHASE0-RESULTS.md](devdocs/PHASE0-RESULTS.md) (how KiCad 10 files really behave).
What KiCad 10 and its tools do that is not obvious from their documentation:
[KICAD-NOTES.md](devdocs/KICAD-NOTES.md).

## Quick start

Needs KiCad 10 or later, git and [uv](https://docs.astral.sh/uv/).

```
uv sync
uv run kcs setup             # what it would set up, from what KiCad already knows
uv run kcs setup --apply     # ... and save it
uv run kcs ui                # the dashboard, in your browser
```

`uv sync` fetches a suitable Python itself (3.12 or later) and makes the `.venv`.

`kcs setup` looks at KiCad's own settings: the library folders behind the libraries in
KiCad's library list (not KiCad's stock ones), and the folders of the projects KiCad opened
lately. It shows what it would add, then checks the setup (below); `--apply` saves it. Name
folders yourself with `--library <folder>` and `--root <folder holding projects>`
(both repeatable). In the dashboard, **Settings** does the same: *Suggest folders from KiCad*,
or paste folders by hand. Everything is scanned again when you close the dialog.

### Checking the KiCad setup

```
uv run kcs doctor            # what to fix, and the setup fingerprint
uv run kcs doctor -v         # ... and everything that is fine
uv run kcs doctor --fingerprint
```

Two computers give the same results only when KiCad is set up the same way on both.
`kcs doctor` (or **Settings > KiCad setup > Check**) looks at:

- **the KiCad install**: which one is used and why, its exact release (10.0.7 and 10.0.8
  can give different DRC results), whether `kicad-cli` runs and KiCad's Python loads `pcbnew`.
  With several installs, name the one to use: `kcs setup --kicad <folder> --apply`;
- **path variables**: undefined, pointing at a missing folder, set in the environment rather
  than in KiCad, two names for one folder (a board stores whichever name it was given,
  and a computer that has only the other cannot open it);
- **library tables**: libraries KiCad cannot find, rows registered by a full path (they work on
  one computer only), rows that reach a library through another variable than the one its
  manifest names;
- **fonts** the boards use that are not installed (KiCad draws another font, and a board
  saved like that keeps the other font's shapes);
- **KiCadSanity's settings**: folders that are missing or hold no libraries, projects KiCad
  opened lately that KiCadSanity does not know.

Each finding says what to do. The **fingerprint** sums up what results depend on - the exact
KiCad release, the variables and library rows that reach your libraries, missing fonts -
with every machine-specific path left out. The same fingerprint on two computers: set up
alike. `--fingerprint` lists what went into it, so two lists can be compared line by line.
Recorded fabrication outputs keep the exact KiCad release, and a comparison of two made by
different releases says so.

The dashboard listens on `127.0.0.1` only (port 8642, `--port` for another): it starts
programs and edits files, so it is never reachable from another machine.

If a command stops with `uv trampoline failed to canonicalize script path`, the checkout has
been moved or renamed since the `.venv` was made: `uv sync --reinstall` rebuilds it.

## What it does

**Looks.** Every library and project is scanned: where each symbol, footprint and 3D model
comes from, what is missing or inconsistent, the git state and branch of each repository,
and (on request) KiCad's own ERC and DRC. Projects are read again by themselves when their
files change. A project in a pre-KiCad-10 file format is offered an upgrade.

**One record per component.** For every part on a board: its symbol, its footprint and each
3D model - where it comes from, whether the board's own copy is the same as the library's
(and if not, how it differs), whether the same part is also in another library, and anything
odd about it. Every number on the dashboard is a total of these records; click one to see the
parts it counts.

**Shows a library's parts.** Each part with its symbol, footprint and 3D model as pictures
(hover to enlarge, click for a viewer), which boards use it or that none does, and a tick-box
to remove the parts you decide are not needed - shown first, done in one go, undoable.

**Improves.** A proposed change is an *improvement*. It is worked out first and shown - what
would change and why - and nothing is written until you say so. It then either *can be made*
or *cannot be made yet*, with the reason. Afterwards the page says what was done, and the
change can be undone. Improvements run in the server, not in the dialog: close the dialog,
reload the tab, and the work and its result are still there. A step with many entries can be
done all in one go.

**Cleans up imports.** For a board imported from EasyEDA: links footprints to their symbols,
fills in footprint fields, fetches and places 3D models, repairs courtyards and solder paste,
gives symbols electrical pin types, swaps in KiCad's standard footprints where every pad
lines up and DRC agrees, and moves the project's own parts into a home library.

**Keeps libraries in one form.** One symbol per file (`.kicad_symdir`), one footprint per
file, its 3D model a file in `<Nick>.3dshapes` linked through the library's path variable
(never embedded: an embedded model is copied into every board and makes it big and slow to
save), a manifest (`kicad-library.toml`) that says where each sub-library belongs and names
that variable, everything registered in KiCad. A guided restructure takes a library
there step by step; duplicates can be merged, entities renamed or moved, and every known
board is pointed at the result.

**Finds and adds parts.** Search by manufacturer part number or keyword - locally, in part
repositories you name, and at LCSC - then add the symbol, footprint and 3D model to a
library, checked on the way in.

**Checks RoHS.** For every part number on a board it asks LCSC, JLCPCB's parts list, and
Mouser (with your own API key) what is listed. It reports *listed as RoHS, certificate on
file*, *no certificate on file*, *not listed as RoHS*, or why a part could not be checked.
This is the supplier's declaration: evidence for a compliance file, never a guarantee by
the tool. Where a part falls short, it suggests replacements of the same kind, package and
value - never one that differs in pin count, pitch or the value itself.

**Proves a change.** The fabrication outputs of a design - gerbers, drill, placement, BOM,
netlists - can be recorded and compared, file by file, with differences told in the file's
own terms ("U1 pin 3: moved 0.1 mm", "R5: Value 10k -> 4k7"). A replacement part is applied
to a throwaway copy first and judged there by ERC, DRC with schematic parity, and that
comparison, before anything is written to the project.

**Standard parts.** A library can name the part to use for each common value (`standard-parts.toml`:
kind, package, value, part number, `LCSC Part #`, footprint); the lists of all libraries are merged
and every board's parts are judged against them - standard, special (the instance says why),
non-standard, retired - with the count of distinct part numbers a pick-and-place run needs,
per board and for a set of boards ticked on the Projects table.
Design notes: [PLAN-STANDARDS.md](devdocs/PLAN-STANDARDS.md).

**Standard field names.** Distributor part numbers are read whatever the field is called, and
can be renamed to one standard: `LCSC Part #`, `Mouser #`, `Farnell #`.

## What it will and will not touch

- Scanning changes nothing: not your projects, your libraries or KiCad's configuration.
- Nothing is written without being shown first and asked for (`--apply`, or *Make it*).
- Before a file is changed, a copy is kept. `kcs undo --last`, or *Undo last change*, takes
  the newest change back; the last 40 are kept. The files need not be committed first.
- The one thing that stops a write is a file that is **open in KiCad**: close it first.
- A shared library (one with a git remote) is not changed on its default branch unless you
  say so (`--on-default-branch`): make a branch for it.
- KiCad's own library list is only edited with an explicit yes, with KiCad closed, and a
  backup is left beside it.
- Nothing is committed for you, except by `kcs tidy --commit`. Changes are left for you to
  review with `git diff`.

## Commands

Everything the dashboard does is available from the command line. `<project>` is a project
folder or its `.kicad_pro`; `<library>` is a library folder. Every command has `--help`.

### Looking

| Command | What it does |
|---|---|
| `kcs ui [--port N] [--no-browser]` | The dashboard |
| `kcs overview [--rules] [--md FILE] [--json]` | All libraries and projects; `--rules` adds KiCad's ERC / DRC |
| `kcs scan <project> [--rules] [--fresh] [--json]` | All checks on one project; a project unchanged since its last scan gives that scan's result back (`--fresh`: scan afresh) |
| `kcs parts <project> [refs…] [--detail] [--json]` | Every component of a board: symbol, footprint, 3D models - same as the library's? - and totals |
| `kcs lib <library> [--json]` | All checks on one library, with completeness scores |
| `kcs libview <library> [names…] [--unused] [--json]` | A library's parts with symbol, footprint and 3D model together, and who uses each |
| `kcs usage <library> [--all]` | What the known boards use from a library, and what none does |
| `kcs audit <library> [--base REV] [-v]` | Compare a library's pads and pins with an earlier git revision |
| `kcs env` | The KiCad install, path variables and registered libraries it sees |
| `kcs doctor [-v] [--quick] [--fingerprint] [--json]` | Check the KiCad setup: install, path variables, library tables, fonts; exit 1 when something must be fixed |

### Improving a project

| Command | What it does |
|---|---|
| `kcs import <project> [--library DIR] [--diff] [--apply] [--yes]` | **Start here for an imported project.** Every improvement, plus moving its parts into the home library and registering that in KiCad, as one plan |
| `kcs fix <project> [--only F-…] [--library-copy REFS] [--diff] [--apply]` | Plan the improvements; `--apply` makes them (`--library-copy Q1,U2`: take those footprints fresh from their library where they differ in more than rounding - a person's call, as on the Decisions tab) |
| `kcs promote <project> [--library DIR] [--apply] [--yes]` | Move a project's library-less symbols and footprints into its home library |
| `kcs upgrade <project> [--apply]` | Rewrite a project's files in the current KiCad format, with KiCad's own converter |
| `python scripts/upgrade_projects.py [--dry-run] [--commit] [--remove-legacy]` | Every project under the roots to the current format, each repository on one branch (`--branch`, default `kicadsanity-tidy`); a KiCad 5 project (`.pro`) is opened in KiCad for you to save, since nothing but KiCad reads a legacy schematic |
| `kcs override add\|drop\|fold <project> [symbol\|footprint] <lib_id>` | A project's own version of a library part |
| `kcs rename-project <project> <name> [--to DIR] [--files-only] [--apply]` | Rename a project - files, folder and the name inside them - and optionally move it |
| `kcs undo [--last]` | What was written lately; `--last` takes the newest change back |

### Parts, RoHS and outputs

| Command | What it does |
|---|---|
| `kcs find <words…> [--offline] [--json]` | Search for a part by number or keyword, locally and at LCSC |
| `kcs part add <library> <download or LCSC number>` | Add a part (symbol, footprint, model) to a library, from a downloaded zip, folder or file, or by its LCSC number |
| `kcs model add <library> <footprint> <step file>` | Add a 3D model to a library footprint, placed and checked |
| `kcs source list\|add\|update\|remove` | Part repositories (git) that are searched like a library |
| `kcs standards [list] [--json]` | The standard-parts list, merged from every library's `standard-parts.toml`, with conflicts and which standards lack a library symbol |
| `kcs standards check <project> [--all] [--json]` | Every placed part against the list: standard, special, non-standard, retired, other - and the board's distinct part numbers (feeder slots) |
| `kcs standards fix <project> [--apply] [--no-rules] [--outputs-may-change]` | Put the standard parts in (part numbers, maker, value spelling; symbol, footprint and wiring stay), proved on a copy first; also `kcs fix --only F-STD` |
| `kcs standards special <project> <refs> "<reason>" [--apply]` | Mark parts as deliberately not the standard, with the reason, on their schematic symbols |
| `kcs standards feeders <project> [<project>…] [--json]` | Distinct part numbers (pick-and-place feeder slots) per board, and for several boards built together: the union, what all share, what each adds |
| `kcs standards candidates [<project>…] [--json]` | What could be standardised, from every known board: a value several boards use with no standard, a part boards use for a value whose standard is another part, a part spelt several ways |
| `kcs standards exempt <project> ["<reason>"] [--lift] [--apply]` | Leave a board out of the standard-parts checks, candidates and feeder figures (a board made in volume on its own line); written to the project's `kicadsanity.toml` so it travels with it |
| `kcs standards symbols <library> [--apply]` | A library symbol for every passive standard that has none, cloned from a sibling of the same kind, with the part-number fields and the mark; other kinds are pointed at `kcs part add` |
| `kcs standards mark <library> [--apply]` | The `Standard` field, `standard` keyword and `[STD]` description prefix on every listed symbol, taken off every other |
| `kcs rohs <project> [--refresh] [--md FILE] [--json]` | What is listed for every part on a board. Exit 0 all listed, 2 some not, 3 some unchecked, 4 all listed but a certificate the library asks for is missing |
| `kcs rohs-certificate <library> <MPN> <file> [--manufacturer M] [--issued D] [--note N] [--apply]` | A RoHS certificate held for a part no distributor lists: copied into the library's `rohs-certificates/` and registered in `rohs-certificates.toml`; every board using that maker's number then reads it as certified |
| `kcs sync status [<project>...] [--json]` | Every board: libraries of its own, parts from them, parts with no library, 3D models read from the project folder (PLAN-SYNC) |
| `kcs sync record <project> [--apply]` | Write the board's sync record (`kicad-parts.lock`): the library version of every part whose board copy equals the library's; later scans then say which side changed (P-SYNC-02..05, 08) |
| `kcs sync adopt <project> [--apply] [--outputs-may-change]` | F-ADOPT: the board's own libraries emptied into its home library - each part matched to a shared one (same pins drawn the same / same pads) or moved in from the board's copy - the board relinked and proved on a copy, its libraries and table rows removed |
| `kcs sync archive <project> ["<reason>"] [--lift] [--apply]` | An archived board (never built again): left out of the sync rule |
| `kcs replace <project> <refs> <LCSC number> [--value V] [--apply] [--no-rules]` | Put another part in a part's place, proved on a copy first (`--value`: a new value too, a design change such as 47R -> 33R; `--no-rules`: outputs only, no ERC / DRC) |
| `kcs outputs record\|list\|compare\|pin\|unpin\|forget <project>` | Fabrication outputs recorded and compared; `record --git REV` records the project as it was at a commit |
| `kcs gerbers <reference> <files or project>` | Fabrication files from two tools (EasyEDA's and KiCad's) compared as boards: pads, tracks, holes, outline, paste and mask openings, and pours with their cut-outs, on every copper layer, each set lined up on its own; a KiCad project is exported first |

### Libraries

| Command | What it does |
|---|---|
| `kcs restructure <library>` | The guided restructure: its steps and where each stands |
| `kcs manifest <library> [--propose] [--write]` | The library's policy file, `kicad-library.toml` |
| `kcs split <library> <file> [--apply] [--yes]` | One symbol file into one symbol per file |
| `kcs consolidate <library> <sub-library> [--to TARGET] [--apply]` | Move a whole sub-library into its target |
| `kcs legacy <library> [--apply]` | Fold legacy `.lib` files into the symbol target, then remove them |
| `kcs register <library> [--yes]` | Register unregistered sub-libraries in KiCad |
| `kcs libop merge\|rename\|move\|relink … [--project <board>]` | Merge duplicates, rename or move one entity; relink every known board, or one |
| `kcs table remove\|repoint symbol\|footprint <nickname>` | Mend an entry in KiCad's library list |
| `kcs link-models <library> [--apply]` | Make footprints' 3D models files in the library's `.3dshapes` folder, linked through its path variable (embedded models are taken out) |
| `kcs libvar <library> [--apply]` | Define the library's path variable (the manifest's `variable`) in KiCad's settings |
| `kcs courtyards <library> [--apply]` | Real courtyards in place of import markers |
| `kcs pintypes <library> [--apply]` | Electrical pin types for imported symbols |
| `kcs libfix types\|fpfields\|stockfp\|fieldnames <library> [--apply]` | One-purpose library improvements: SMD / through-hole on footprints without a type; `Nick:Name` on symbols naming a footprint of this library without its nickname or under an old one; KiCad's stock footprint on symbols pointing at an imported copy; standard part-number field names. Sub-libraries marked `keep` or `later` are left alone |
| `kcs waive <library or project> <check> <target\|*> "<why>" [--lift] [--apply]` | A finding judged acceptable, with why: written to the library's `kicad-library.toml` or the project's `kicadsanity.toml`, shown as a note from then on and no longer counted |
| `kcs tidy <library> list\|upgrade-footprints [--apply] [--commit]` | Old-format footprints rewritten by KiCad's converter, every pad checked unchanged (the restructure covers legacy symbol files) |

### Settings

| Command | What it does |
|---|---|
| `kcs setup [--library DIR] [--root DIR] [--project PRO] [--kicad DIR] [--apply]` | First run: the folders KiCad already knows (or those given) and the KiCad to use, then the setup check |
| `kcs config show\|add-library\|add-root\|add-project\|hide\|set-home` | The machine-local configuration (`set-home <folder> <library>`: where parts of the projects under that folder are promoted to) |
| `kcs settings export <bundle.zip> [--with-records]` | KiCadSanity's settings, decisions, RoHS answers (and recorded outputs) in one zip, with the KiCad library rows and path variables that point into your folders |
| `kcs settings import <bundle.zip> [--to <folder>] [--kicad] [--apply]` | The same on another computer: every path moved to `--to`, KiCad's rows and variables added with `--kicad` |
| `kcs dev roundtrip <files…>` | Check that KiCad files are parsed and written back without loss |

## Configuration

Where your libraries and projects are is machine-local and never part of this repository:

| | Windows | Elsewhere |
|---|---|---|
| Settings | `%APPDATA%\KiCadSanity\kicadsanity.local.toml` | `~/.config/kicadsanity/` |
| Cache, undo copies, recordings | `%LOCALAPPDATA%\KiCadSanity\cache\` | `~/.cache/kicadsanity/` |

Projects in a folder named `archive`, `archived` or `old` are left off the dashboard; add one
by hand in Settings if it is wanted after all.

`KCS_CONFIG_HOME` and `KCS_CACHE_HOME` move the two folders.

The KiCad used is the newest KiCad 10 or later found (Windows: `Program Files\KiCad\<version>`;
macOS: `/Applications/KiCad/KiCad.app`; Linux: the package under `/usr`), unless one is named:
`[kicad] install = "<folder>"` in the settings file (`kcs setup --kicad <folder>`), or the
environment variable `KCS_KICAD`. KiCad's own settings folder can be moved with
`KICAD_CONFIG_HOME`, as in KiCad itself. KiCadSanity is used daily on Windows; macOS and Linux
installs are found, but have been tried less.

### Moving to another computer

1. On the old computer: commit and push every repository (the boards' `kicadsanity-tidy`
   branches, the libraries), then `kcs settings export kcs-settings.zip --with-records`.
2. On the new one: install KiCad 10 and this tool, clone the repositories under one folder
   (any path), and copy the zip across.
3. Close KiCad, then `kcs settings import kcs-settings.zip --to <that folder> --kicad`; read
   what it will do, and add `--apply`.

Every path that began with the old computer's common folder is moved to the new one. The
Mouser API key, the undo history and the caches that rebuild themselves are left behind;
copy `config.local.toml` by hand if the key is wanted. A library repository without a remote
(no `git push`) has to be copied as a folder.

### A Mouser API key (optional)

With a key for Mouser's Search API, parts that carry a Mouser number, and parts LCSC does not
know, are asked about at Mouser. The key is looked for in this order:

1. the environment variable `KCS_MOUSER_API_KEY`
2. `[mouser] api_key = "…"` in the settings file above
3. a line `mouser-search-api-key = "…"` in a file `config.local.toml`, in the settings
   folder or beside this README (git-ignored)

The key is sent to Mouser with each question and appears nowhere else: not in the cache, a
report, a log or an error message.

## Development

```
uv run pytest
uv run ruff check src tests
```

Tests never read your own configuration, cache or API keys. The fix, swap, promotion and
import tests start from `tests/boards/`: a small board as KiCad's EasyEDA importer writes
one, built from public EasyEDA library parts by `tests/boards/make_test_board.py`. Boards of
your own can be added from their own repository, read at a pinned git commit: create
`tests/fixtures.local.toml` (see `tests/fixtures.example.toml`). The board tests and the
output comparison need KiCad's `kicad-cli`, and with them the whole suite takes a good half
hour; `uv run pytest tests/test_sexpr.py` (or any one file) is the quick check.

The tool is generic: no person's or organisation's names, paths or libraries belong in the
code, the defaults or any shared file.

Licence: MIT.
