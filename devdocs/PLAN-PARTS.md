# KiCadSanity — Plan: getting parts into libraries (symbols, footprints, 3D models)

Status: **proposal for review**, 2026-09-19. Companion to `PLAN.md` (the tool as a whole) and
`CHECKS-AND-FIXES.md` (what is checked and fixed today). Decisions still open are in §11.

## 1. The goal

Today a part gets into a library by hand: search a vendor site, download a zip, unpack it,
copy a symbol here and a footprint there, find a STEP file somewhere else, place it by eye,
hope the pin numbers match the pads. It is tedious, and it is where wrong footprints come from.

The aim: **say which part you want; KiCadSanity finds what exists, fetches it, checks it,
shows you what it found and what it is unsure about, and adds it to the right library on a
branch** — and afterwards tells every board that uses the part that a better version exists.

Principles (unchanged from the rest of the tool):

1. **Nothing is written without a preview.** Find → fetch → check all happen in a cache and on
   copies. Adding to a library is the same Preview → Apply, git-gated, on a branch.
2. **Checks decide, not trust in the source.** A part from anywhere goes through the same checks;
   the source only sets how much a person is asked to look at.
3. **The tool never claims what it cannot know.** It can prove pins match pads and that a model
   sits on its pads. It cannot prove a footprint matches the datasheet — so parts carry a
   status: *checked automatically* vs *verified by a person*, and only a person sets the second.
4. **Where it came from is recorded** (source, URL, date, licence) for every part.
5. **Generic.** No source is hard-wired as "the" source; API keys and preferences live in the
   machine-local config.

## 2. What already exists and gets reused

| Need | Already there |
|---|---|
| Read/write symbols, footprints, boards losslessly | `sexpr` |
| Embed a STEP file in a footprint (KiCad's checksum quirk solved) | `embed` |
| STEP bounding box | `stepgeom` |
| Place a model from an outline (EasyEDA imports) | `modelalign` |
| Download a STEP by EasyEDA/JLC model id, cached | `modelfetch` |
| Render a board to a picture | `kicad-cli pcb render` (used in Phase 0) |
| Put parts into a library, single nickname, register it in KiCad | `promote`, `register` |
| Safe writes, branch guard for shared libraries | `fixes.apply`, `gitops.shared_default_branch` |
| Judge a library change independently | `audit` |
| Library completeness (symbol↔footprint↔3D), pin-number clashes | `libchecks` |
| Tell boards "the library's copy is different now" and update them | P-FP-12 + F-REFRESH |
| Decisions a person must make, in the UI | Decisions tab |

So the new work is: **sources**, **intake** (turning what a source gives into clean KiCad
parts), **the checks specific to new parts**, **3D auto-placement with a visual check**, and
the **UI** around them.

## 3. The pipeline

```
 ask            find                 fetch            convert/normalise      check
"MPN / LCSC#  → which sources have → into the cache → to KiCad 10 symbol,  → the checks of §5,
 / a file"      symbol/fp/3D?        (never the       footprint, STEP;       each pass / warn /
                                      library)         names, fields          fail with a reason
                                                                                  │
   propagate            add                          preview                     ▼
 boards using it  ←  Apply: written to the  ←  what would be added, what was checked, what a
 get P-FP-12 /       library on a branch,      person should look at; pictures of the symbol,
 "use library's"     provenance recorded       the footprint and the 3D model ON the footprint
```

A "part" in this plan = one symbol + one footprint + (where it has a body) one 3D model, linked:
the symbol's Footprint field names the footprint, the footprint embeds the model. Any of the
three may already exist (very often the footprint is a stock KiCad one) — then it is reused,
not duplicated.

## 4. Sources

What I found when checking (2026-09); each is confirmed in a spike before being built on.

| Tier | Source | How | Licence / terms | Notes |
|---|---|---|---|---|
| 0 | **KiCad's own libraries** (installed) | local search | CC-BY-SA 4.0 + exception | Always searched first. Most passives, connectors, packages and their 3D models are here; often the answer is "stock footprint + generic symbol + your MPN fields". |
| 1 | **A file you downloaded** (zip/folder from SnapMagic, Ultra Librarian, SamacSys, a manufacturer; a loose STEP) | "Add from file…" / a watched *inbox* folder | the site's terms, recorded per part | No API needed, works for every site incl. those behind a login. The zips have known layouts, so unpacking is automatic. **This alone removes most of the tedium.** |
| 2 | **LCSC / EasyEDA** by C-number or MPN | their component API (the tool already downloads STEP models from it) | unofficial API; content terms unclear for redistribution | Huge coverage, exactly the parts JLCPCB assembles. Conversion: **not** by vendoring `easyeda2kicad` (it is AGPL-3.0; this tool is MIT). Spike: feed the downloaded component to **KiCad's own EasyEDA importer** (KiCad imports `.efoo`/EasyEDA files natively) through `pcbnew`; fallback: call `easyeda2kicad` as an optional external program if the user has it installed. |
| 3 | **Vendor libraries on GitHub/GitLab** (Seeed `OPL_Kicad_Library` — has the XIAO series; Espressif, Raspberry Pi, SparkFun, Digi-Key's …) | clone/update into the cache, index, search by name | per repository (recorded) | A short, editable list in config. Quality varies → the checks matter. |
| 4 | **Sources with an API key** (SnapMagic has a free and a premium API; Component Search Engine; distributor APIs — Digi-Key, Mouser, Nexar — for MPN, datasheet URL, lifecycle) | key in the local config | per provider | Later. Distributor APIs are for *metadata and validation* (is this MPN real, what is the package, is it obsolete), not for CAD data. |
| — | Sites that need a login and have no API (GrabCAD, 3D ContentCentral, TraceParts) | not automated | — | Covered by tier 1: download by hand, drop the file in. |

Rules for every source adapter: read-only; polite (cached, rate-limited, identifies itself);
everything lands in the cache with its origin; a failure of one source never blocks the others.

## 5. The "suitable checks" for a new part

Each check gives **pass / warn / fail + a sentence a person can act on**. *Fail* blocks adding;
*warn* is shown and must be accepted.

**Symbol**
- parses, KiCad 10 format (older → KiCad's own upgrader); KiCad re-reads the result
- every pin has a number; no number shared by differently named pins (existing L-SYM-04)
- pin count plausible for the package; power pins typed as power (warn — typical of generated symbols that every pin is "input"/"unspecified": seen in the real library)
- reference prefix fits (R, C, U, J…); Value, Datasheet, Description filled
- fields normalised: MPN, Manufacturer, LCSC (PLAN D12), source-specific clutter dropped
- name does not clash with a DIFFERENT part already in the library (the `audit` lesson)

**Footprint**
- parses, KiCad 10 format; pads have numbers; SMD/through-hole type set
- courtyard present and closed, fab outline present, silkscreen not over pads
- paste sane (the EasyEDA paste-zone trap → existing F-PASTE logic), mask sane
- **a stock KiCad footprint that matches pad-for-pad** (position/size within tolerance)? →
  proposed instead of adding a new one (policy: the same standard footprints everywhere)
- measurements summary for the human check: pitch, pad size, row spacing, body size

**Symbol ↔ footprint**
- every pin number has a pad, every electrical pad has a pin (mounting/thermal pads listed)
- the symbol's Footprint field points at the footprint that is being added (or the stock one)

**3D model**
- STEP parses, has geometry, size sane vs the footprint (not in inches, not 1000× off)
- placed by §6; **score** of how well it sits on the footprint; rendered pictures
- embedded, not referenced by path (PLAN D7); file size warning above a threshold

**Provenance and licence**
- source, URL, date, licence recorded; redistribution unclear → warn when the target library
  has a remote (it would be shared)

**What no check can do**: confirm the land pattern against the datasheet. The preview therefore
puts the measurement summary next to the datasheet link, and the part is added with status
*checked automatically*. A person flips it to *verified* (one click, recorded with name/date).
Libraries then show "N parts not yet verified by a person" — which is the honest picture.

## 6. 3D models placed automatically (the first thing to build)

The problem: a STEP file has its own origin and its own idea of "up" and "front".

1. **Footprint frame**: body extent from the courtyard / fab outline (else from the pads), its
   centre, the board surface, SMD or through-hole.
2. **Candidates**: the model's bounding box in the axis-aligned orientations (Z-up as delivered
   first, then Y-up/X-up families); for each, rotation about Z in 90° steps.
3. **Score** each: how well the model's footprint-plane rectangle covers the body extent
   (overlap ratio), penalty for hanging over the courtyard, for a body taller than it is wide
   where the package is flat, for through-hole pins not pointing down.
4. **Place** the best: centred on the body extent, bottom on the board (SMD) / seating plane on
   the board (through-hole: the largest flat cross-section, else bottom at 0).
5. **What bounding boxes cannot tell: 180° (and mirror-like) ambiguity** — a module that is
   symmetric except for its USB connector looks the same both ways round. So the top 2–4
   candidates are **rendered** (`kicad-cli pcb render` of a scratch board holding just this
   footprint: top view + angled view) and the UI shows them side by side: *"Which one is
   right?"* — one click. If one candidate wins clearly (asymmetric pads/body), it is preselected
   and the others are offered as "not right? try these".
6. **Fine adjust** stays possible: offset/rotation fields with re-render, or "open in KiCad's
   footprint editor".
7. The result (embedded file + offset + rotation) goes through Preview → Apply into the LIBRARY
   footprint; boards pick it up via P-FP-12 / F-REFRESH.

This replaces "position it by eye" with "pick the right picture", which is the part that is
genuinely hard to do blind and easy to do with eyes.

## 7. The library side

- **Where a part goes**: the project's home library, or the library chosen in the dialog; the
  single-nickname layout (`<Nick>.kicad_sym` + `<Nick>.pretty`, models embedded) — PLAN D16/D7.
- **Names**: symbol = MPN (or the series name for generics); footprint = the stock name when a
  stock footprint is used, else package-style name, never an importer's id.
- **Provenance** in a sidecar `parts-provenance.toml` in the library (not in BOM fields): per
  part → source, URL, retrieved, licence, checks passed, status (auto / verified by, date).
- **Shared libraries**: only on a branch (guard exists); the Apply step can create the branch
  and, later, the pull request — with the `audit` output and the part's pictures as its text.
- **Updating existing parts**: "check sources for a newer/better version" = fetch again, compare
  semantically (`audit`'s signatures): identical / cosmetic / pads-or-pins differ → a Decision.
- **Filling gaps**: the library view already knows symbols without a footprint and footprints
  without a 3D model. Each gap gets a *"Find one…"* action that enters this pipeline with the
  part already known — the 45 symbols without footprints and ~190 footprints without models in
  the work library become a worklist instead of a statistic.

## 8. What it looks like in the dashboard

- **Library tab → "Add a part…"**: a box for MPN / LCSC number / file. Results grouped by source:
  what each has (symbol ✓ footprint ✓ 3D ✗), licence, and "already in your library" / "stock
  KiCad has this footprint".
- **Preview page for a part**: picture of the symbol, of the footprint, the 3D candidates;
  the check list (pass/warn/fail with reasons); measurement summary beside the datasheet link;
  where it will be written; **Add to library** (disabled on a fail).
- **Library tab → gaps worklist** ("no footprint", "no 3D model", "not verified by a person").
- **Inbox**: files dropped in the inbox folder appear as "3 downloads waiting" with the same
  preview.
- Project side: nothing new — boards learn about changed library parts through the existing
  Decisions / F-REFRESH path.

## 9. Phases

Each phase is usable on its own and ends with tests against real parts.

| Phase | What | Proves |
|---|---|---|
| **A. 3D model onto a library footprint** | "Add 3D model…" on a footprint: pick a STEP file → auto-place (§6) → rendered candidates → Preview → Apply (embedded). CLI `kcs model add`. First real use: the XIAO RP2350 STEP. | placement + rendering + embedding into library footprints |
| **B. Intake from files** | "Add from file…" + inbox folder: vendor zips and loose files → normalise → the checks of §5 → preview → add, with provenance. Stock-footprint matching. | the check set, naming, provenance, the preview page |
| **C. LCSC / EasyEDA source** | search by C-number/MPN; fetch symbol + footprint + model; conversion via KiCad's own importer (spike first). | a fully automatic source end to end |
| **D. Git-hosted vendor libraries + KiCad stock search** | configurable list, cached clones, one search box over all tiers. | multi-source search and ranking |
| **E. Upkeep** | gaps worklist, "newer version at source?", verified-by-a-person status, PR creation with audit + pictures. | the library stays healthy over time |
| **F. Keyed APIs** | SnapMagic and distributor metadata, when wanted. | — |

Spikes before building (small, throwaway, results written to `PHASE0-RESULTS.md` style notes):
S1 render a lone footprint with a model via a scratch board and `kicad-cli pcb render`
(time per picture, camera angles) · S2 KiCad's EasyEDA importer reachable from `pcbnew` for a
single component · S3 layouts of the common vendor zips · S4 how reliable orientation scoring
is over ~20 real parts (so the "clear winner" threshold is set from data, not guessed).

### Progress

**2026-09-19 — Phase A built (first version), spike S1 done.**

- Framework (`src/kicadsanity/parts/`): `record` — `PartRecord` / `Artifact` (symbol | footprint |
  model) / `Check` (pass | warn | fail) / `Provenance`, and the library's
  `parts-provenance.toml` ledger (file NAME + sha256 only — never the user's paths: it is
  committed to shared repositories). `fixes.apply` now writes non-KiCad files too (TOML is
  checked as TOML). Symbols and footprints will use the same record → checks → plan path.
- `place3d`: 6 ways up × 4 turns; the **bottom slab** of the model (lowest 15 % of its height)
  decides both *which way up* (parts sit on their wide side) and *what is centred on the body*
  (so an overhanging connector does not pull a module off its pads). Body from `F.Fab`, else
  `F.CrtYd`, else pads.
- `render` + `workers/scratch_board.py`: a scratch board with the one footprint, model by path
  (nothing embedded for a preview), `kicad-cli pcb render` top + angled.
  **S1 result: 8 pictures in ~5 s**; pictures make a wrong orientation obvious at a glance.
- `addmodel.look / pictures / plan`, CLI `kcs model add <library> <footprint> <file.step>
  [--pictures DIR] [--pick N] [--apply]`, dashboard: library → Footprints → *Add a 3D model to
  a footprint* (upload → checks → "Which picture is right?" with the pad-1 hint → preview →
  Apply; branch guard and git gate as everywhere).
- Checks so far: M-FORMAT, M-GEOMETRY, M-FILESIZE, M-SIZE (wrong part / wrong units), M-FIT,
  M-REPLACES (an existing model; its embedded data is removed with it), M-BODY.
- Proven on the real case: Seeed's `xiao-rp2350-v3.step` (drawn Y-up, origin off-centre) onto
  `XIAO-RP2350-SMD-SIMPLE`: right way up ranked 1st/2nd (twins: USB left / USB right), the
  castellations land on the pads, KiCad re-reads the embedded result. On a scratch clone only.
- Still open in Phase A: fine adjustment in the UI (offset / rotation fields with re-render);
  S4 (how often is the top candidate right, over ~20 real parts); through-hole seating is a
  heuristic that has not met a real through-hole part yet.

**2026-09-19 — Phase B built (first version), spike S3 done on real downloads.**

- S3, from two real zips: **Component Search Engine / SamacSys** `LIB_<part>.zip` →
  `<part>/KiCad/{.kicad_sym (2021 format), .kicad_mod (LEGACY `(module`), .lib, .dcm, .mod}`,
  `<part>/3D/<part>.stp`, `part_info.txt` (Manufacturer, PartNumber …), `license.txt` ("will
  not distribute … except within your own company"); the footprint NAMES its model and carries
  the vendor's transform. **Ultra Librarian** → `KiCADv6/<timestamp>.kicad_sym`,
  `KiCADv6/footprints.pretty/` with `-L` / `-M` density variants, STEP at the top, no model
  reference in the footprint. Also common: zips that hold only a STEP file.
- `parts/intake.py`: `unpack` (zip-slip safe, into the cache; newest KiCad flavour only; vendor
  recognised from tell-tale files; licence text kept) → conversion by **KiCad's own**
  `sym upgrade` / `fp upgrade` → field names normalised (MPN, Manufacturer; shop price/stock
  links dropped), symbol's Footprint → `<Nick>:<footprint>` → checks → the vendor's model
  placement first, computed ones as alternatives, all drawn → `plan` (symbol into
  `<Nick>.kicad_sym`, footprint + embedded model into `<Nick>.pretty`, three ledger entries).
- Checks: P-CONTENT, S-READ / F-READ, S-PINS, S-CLASH, X-PINPAD (pins without pads block; pads
  without pins are named), F-COURTYARD, F-FAB, F-TYPE, L-CLASH (a DIFFERENT part of the same
  name blocks; an identical one is "already there" and nothing is added twice), P-FOOTPRINT,
  M-NONE / M-GEOMETRY, P-LICENCE (the vendor's redistribution terms, quoted).
- CLI `kcs part add <library> <zip|folder|file> [--pictures DIR] [--pick N] [--apply]`;
  dashboard: library tab → *Add a part from a download* (upload → what was found → checks →
  pictures → preview → Apply).
- Proven on both real zips into a scratch library: toggle switch (through-hole, vendor
  placement: pins through the board) and SOT-6 (placed by geometry) — both right in KiCad's
  pictures. Tall parts are zoomed out in the angled view.
- Not yet: the watched *inbox* folder; matching a new footprint against KiCad's stock
  footprints ("use the standard one instead"); SnapMagic's layout is handled generically but
  has not met a real SnapMagic zip; M-SIZE / M-FIT are not yet run in the intake path.

**2026-09-19 — Phase C built (first version), spike S2 done.**

- **S2 result: no converter is needed.** `kicad-cli sym upgrade` and `kicad-cli fp upgrade`
  read EasyEDA Std JSON directly (KiCad's own importer; also reachable as
  `PCB_IO_MGR.EASYEDA` in `pcbnew`). The AGPL question does not arise.
- `parts/lcsc.py`: `fetch("C21189")` → EasyEDA's component API (unofficial) → the symbol and
  footprint documents as they came, the STEP by the model id inside the footprint
  (`modelfetch`), and a `kcs-source.json` marker (vendor, product URL, licence note, MPN /
  manufacturer / LCSC / datasheet) → a cache folder that goes through the SAME intake as a
  downloaded zip. Network and STEP download are injectable (tests are offline, with a
  hand-made EasyEDA document that KiCad's importer accepts).
- What KiCad's importer leaves behind is repaired on the way in (`F-CLEAN`): empty reference
  text, paste-as-zones with the pads' paste switched off (`fixes.repair_paste`, shared with
  F-PASTE), missing SMD / through-hole type. Symbols: `U?` → `U`, `Supplier Part` (+ Supplier
  LCSC) → `LCSC`, datasheet filled; `S-TYPES` warns when every pin is "unspecified" (typical).
- 3D: EasyEDA centres the model's bounding box on a point (not the model origin) → first
  placement = "centred on EasyEDA's body outline" (the importer keeps the outline zones),
  computed ones as alternatives.
- **`F-STANDARD` (policy: standard footprints):** if a stock rule proposes a KiCad
  footprint and it agrees pad for pad — same pad NUMBER at the same place, any quarter turn,
  within 0.25 mm; a match needing renumbering is no match — the symbol points at the stock
  footprint and the bespoke one is not added. Real: `C21189` → symbol `0603WAF0000T5E` on
  `Resistor_SMD:R_0603_1608Metric`, fields MPN / LCSC / Datasheet, nothing else added.
  `C5159510` (MEMS microphone, no standard equivalent) → symbol + cleaned footprint + model.
- CLI: `kcs part add <library> C21189`; dashboard: *Add a part from a download* → "or LCSC
  part number" → Fetch.
- Not yet: search by MPN / keyword (needs a search endpoint — phase D, together with the
  vendor repositories); `F-STANDARD` only knows the stock rules (0402–0805 R/C, SOT-23, JST
  SH, SOD-882) — a geometric search over all stock footprints would find far more.

**2026-09-19 — Search by MPN / keyword built (start of Phase D).**

- `parts/search.py`, tiers in the order a person should consider them: **your libraries** →
  **KiCad's own** → **LCSC / JLCPCB**. Words are ANDed over name, description, keywords, MPN,
  LCSC; a hit in the name ranks highest; yours before KiCad's.
- Local index without a full parse (KiCad's libraries are ~100 MB): regex over the
  `.kicad_sym` text, derived symbols inherit their parent's footprint, cached per file by size
  and time under `cache/index/`. First search ≈ 6 s (builds the index), then ≈ instant.
- Online: **JLCPCB's part search** (unofficial) answers with LCSC numbers, MPN, manufacturer,
  package, description, stock, basic / extended, datasheet — relevant ranking; **EasyEDA's
  search** is the fallback (fuzzy: results that do not contain the words are dropped). Both
  endpoints tried for real. A source that fails is reported; local results still come.
- CLI `kcs find <words…> [--offline] [--json]`; dashboard: the library's panel is now *Find or
  add a part* — search box, "Already here" table (use it from KiCad), LCSC results with
  **Add…** → the fetch → check → pictures → preview → Apply flow.
- Still to come in Phase D: vendor git repositories addable from the app (they become one
  more local tier in this same search); geometric search over ALL stock footprints for
  F-STANDARD; for a stock-symbol hit, "make me a symbol with this MPN on that stock symbol and
  footprint" (PLAN D4: stock generics + fields).

**2026-09-19 — Part repositories, addable from the app (Phase D, PP4).**

- `parts/repos.py` + `[sources]` (name → git URL) in the machine-local configuration.
  `add(url)` clones one commit deep into `cache/sources/git/<name>` (https / git@ / ssh only;
  `core.symlinks=false`, `core.longpaths=true`; nothing in a clone is ever executed), refuses
  a repository with no KiCad parts; `update` = `fetch --depth 1` + `reset --hard FETCH_HEAD`
  (a shallow history cannot be fast-forwarded — found by the test); `remove` forgets it and
  deletes the clone; the licence file's first lines are kept for provenance.
- Search: a fourth tier, *part repositories*, between KiCad's libraries and LCSC (hits show
  `<repository>/<library>:<symbol>`). The index regex now also reads two-space-indented
  vendor files and the older `ki_description`.
- `bundle(repo, library, symbol)` → a folder for the intake: that symbol **with the symbols it
  extends**, the footprint it names (found anywhere in the clone), that footprint's STEP model
  (by the model reference's file name), and `kcs-source.json` with URL @ commit and licence.
- CLI `kcs source list | add <url> [--name N] | update [name] | remove <name>`;
  `kcs part add <library> "<repository>/<library>:<symbol>"`. Dashboard: *Find or add a part* →
  *Part repositories (n)* (add by URL, Update, Remove) and **Add…** on repository hits.
- Real: `https://github.com/Seeed-Studio/OPL_Kicad_Library` cloned in 2 s (1 symbol library,
  195 footprints, CC BY-SA 4.0); `kcs find xiao rp2350` lists the user's own part first, then
  Seeed's `XIAO-RP2350-SMD` / `-DIP`; adding the SMD one went through the intake (symbol +
  footprint, all pins "passive" → S-TYPES warning). Its footprint references models on
  someone else's machine (`${AMZPATH}/…`, other XIAO variants) and the repository has no
  RP2350 STEP — reported as such; *Add a 3D model* with the user's own STEP completes it.
- Fixed on the way: the local configuration writer did not escape backslashes; the test
  fixture isolated the configuration but not the cache.

## 10. Risks

- **Licence/terms of scraped or unofficial sources** (tier 2 especially): parts fetched for your
  own design are one thing, committing them to a shared company repository is another. Mitigated
  by recording provenance, warning on shared targets, and keeping tier 1 (your own downloads)
  as a first-class path.
- **False confidence**: automatic checks passing ≠ footprint correct. Mitigated by the
  auto/verified status and by always showing measurements beside the datasheet.
- **Unofficial APIs change**: adapters are isolated; a broken source degrades to "not
  available", never to wrong data (everything still goes through the checks).
- **3D orientation guessed wrong**: never applied silently unless the winner is clear by the
  threshold from spike S4; pictures are always shown.
- **AGPL contamination**: no AGPL code is copied into this MIT project; external tools only as
  optional separate programs.

## 11. Decisions (2026-09-19)

| # | Decision |
|---|---|
| PP1 | **Order: 3D models first** — but built on the general framework (part record, provenance, checks, preview → plan → apply, source registry) so symbols and footprints slot into the same path, not a 3D-only side road. |
| PP2 | Parts from LCSC / EasyEDA **may go into the shared work library** (provenance still recorded). |
| PP3 | No separate "verified by a person" workflow for now. What matters: **every addition is reviewable before it is committed** — which Preview → Apply → uncommitted change on a branch → `git diff` / pictures already gives. (The status field stays in the design as optional, not built.) |
| PP4 | Sources: SnapMagic and **Component Search Engine** (componentsearchengine.com / SamacSys) are wanted, plus the others listed. **Vendor repositories must be addable from the app** as the user finds them (URL → cached clone → indexed), not a fixed list. |
| PP5 | Pull requests from the tool: **not now**. |
| PP6 | **Datasheet-assisted checking is wanted** (read the land-pattern drawing / package dimensions from the PDF and compare with the footprint) — planned as its own phase G after the intake path works; it feeds the same check list (a "datasheet says / footprint has" table), never silently edits. |

## 12. Questions as originally asked

1. **Start with Phase A (3D models)**, then B (files), then C (LCSC)? — proposed.
2. **LCSC/EasyEDA parts in the shared work library**: acceptable to your company, or keep such
   parts in a personal library until someone has verified them?
3. **"Verified by a person"** status: wanted as described (one click, name + date, shown as a
   count per library)?
4. **Which vendor repositories** matter to you beyond Seeed (Espressif? Raspberry Pi? others)?
5. **Pull requests from the tool** (needs `gh` logged in) — wanted in Phase E, or keep pushing
   by hand?
6. **Datasheet-assisted checking** (reading the land-pattern drawing out of the PDF to compare
   with the footprint) — interesting later, or out of scope?

### 2026-09-24: vendors that need a login

SnapMagic and Ultra Librarian have no anonymous search-and-download API (their APIs are for
distributors / partners, keyed), and Component Search Engine's downloads need a login too.
What is built instead: a part search on the dashboard now shows "Search elsewhere" links that
open each vendor's search for the same query in a new tab, and the part-adder panel offers
"Recent downloads with KiCad parts in them" - zips from the last two weeks in the user's
Downloads folder that hold a symbol or footprint - one click to run the intake on one. LCSC /
JLCPCB stays the only direct fetch (and had IM69D129FV01XTMA1 as C43314439). A keyed vendor
API can be added as a source adapter like `repos.py` if the user has a key.
