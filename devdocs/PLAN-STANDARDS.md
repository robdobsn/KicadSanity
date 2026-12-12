# KiCadSanity — Plan: standard parts across boards

Status: **decided**, 2026-10-07 (the user: answers to every open point in §12). Companion to
`PLAN-PARTS.md` (finding and adding parts), `PLAN-COMPONENTS.md` (one record per component)
and `PLAN-LIBVIEW.md` (a library's parts and who uses them). The investigation this plan comes
from is the Claude doc *Standard parts for Shared boards* (7 October 2026); its numbers are
repeated here so this file stands on its own.

## 1. The goal

A small number of boards will be built on a pick-and-place machine with a limited number of
feeder slots. The boards should therefore share as many parts as possible: one 100nF, one 10k,
one LDO, one USB connector - the same part number everywhere, unless a board has a reason to
differ. Every standard part must be listed as RoHS **with a certificate on file** at the
distributor; a supplier's "RoHS to the best of our knowledge" statement does not count, and
JLCPCB's "basic part" label does not count either.

2026-10-07: *"I am thinking of making a number of these PCBs using a PnP machine with a
limited number of slots so I need to rationalize components. Ideally parts like 100nF, 1uF,
10uF capacitors at 0603 would be used across as many boards as possible assuming that they
are not 'special' in any way (higher voltage than 'normal', lower ESR, etc). Resistors the
same thing 1K, 10K, 100K, etc."*

So the tool needs: a **list** of standard parts, a **mark** on the library symbols that KiCad
can show, a **check** that says where a board uses a non-standard part without reason, an
**improvement** that puts the standard part in, and a **number** - feeder slots per board and
for a set of boards built together.

## 2. Where the boards stand (7 October 2026)

891 placed parts on the 15 known boards (`kcs overview --json`). **84 different 0603 resistor
and capacitor part numbers for 45 different values.** The same value bought as two or three
parts, and spelt two ways:

| 0603 value | Boards | Pieces | Part numbers in use |
|---|---|---|---|
| 100nF | 10 | 56 | CL10B104KB8NNNC 50V (7 boards); CL10B104KO8NNNC 16V (sound boards) |
| 4.7uF | 9 | 18 | CL10A475KP8NNNC 10V (5); CL10A475KO8NNNC 16V (2) |
| 1uF | 7 | 39 | CL10A105KB8NNNC (6); CL10B105KO8NNNC (car) |
| 10uF | 6 | 29 | CL10A106KP8NNNC 10V (4); MQ8 6.3V (car); MA8 25V (robot-main) |
| 10nF | 4 | 16 | one part, spelt "10nF" and "0.01uF" |
| 10k | 8 | 66 | UNI-ROYAL 0603WAF 1%; Yageo RC0603FR 1%; UNI-ROYAL 0603WAJ 5% |
| 100k | 4 | 43 | three part numbers |
| 3.3k | 5 | 18 | three part numbers, spelt "3k3" and "3.3k" |

Distinct 0603 R+C part numbers per board: car 35, pi-hat 16, mini-board 15,
current-voltage-power 14, sound-main 10, force 9, photogate 7,
thermocouple 6, VL53L5CX-module 4, robot-main 3 (0402), sound-mic 1. Beyond passives:
2N7002K under three numbers on five boards, AP2112K-3.3 under two spellings, STM32F030K6
under two spellings, 1TS003B in two actuation forces, four addressable-LED parts.

## 3. The standard set

Checked 2026-10-07 with `rohs.lookup` (LCSC's product data; "certified" = at least one
certificate document listed, not the badge).

**Capacitors - Samsung CL10, 0603** (all certified, 4 certificates each):

| Value | Part | LCSC # | Rating |
|---|---|---|---|
| 100nF | CL10B104KB8NNNC | C1591 | 50V X7R |
| 1uF | CL10A105KB8NNNC | C15849 | 50V X5R |
| 4.7uF | CL10A475KO8NNNC | C19666 | 16V X5R |
| 10uF | CL10A106KP8NNNC | C19702 | 10V X5R |
| 22uF | CL10A226MP8NUNE | C86295 | 10V X5R |
| 10nF | CL10B103KB8NNNC | C1589 | 50V X7R |

**Resistors - Yageo RC0603FR-07, 1%, 0603** (every value certified, 3 certificates each; the
UNI-ROYAL 0603WAF family that most boards use today has certificates for only 5 of these 13):

| Value | Part | LCSC # |
|---|---|---|
| 0R | RC0603FR-070RL | C100044 |
| 33R | RC0603FR-0733RL | C108661 |
| 100R | RC0603FR-07100RL | C105588 |
| 330R | RC0603FR-07330RL | C105881 |
| 1k | RC0603FR-071KL | C22548 |
| 2.2k | RC0603FR-072K2L | C114662 |
| 3.3k | RC0603FR-073K3L | C108078 |
| 4.7k | RC0603FR-074K7L | C99782 |
| 5.1k | RC0603FR-075K1L | C105580 |
| 10k | RC0603FR-0710KL | C98220 |
| 22k | RC0603FR-0722KL | C114065 |
| 47k | RC0603FR-0747KL | C105579 |
| 100k | RC0603FR-07100KL | C14675 |

**Semiconductors and connectors:**

| Role | Part | LCSC # | Certificates |
|---|---|---|---|
| 3.3V LDO 600mA | AP2112K-3.3TRG1 | C51118 | 5 |
| N-MOSFET small signal | 2N7002K-7 (Diodes) | C85047 | 5 |
| N-MOSFET logic level | FDV301N | C15310 | 4 |
| ESD, single line | ESD5341N-ES | C5199191 | 1 |
| ESD, USB 3-line | SP0503BAHTG | C7074 | flag only (accepted) |
| Schottky 1A | B5819W (GOODWORK) | C2943878 | 2 |
| Signal diode | 1N4448W-7-F | C124191 | 5 |
| Addressable LED | SK6805-EC15 | C2890035 | 1 |
| USB-C | TYPE-C 16PIN 2MD(073) | C2765186 | 2 |
| QW/ST top entry | SM04B-SRSS-TB(LF)(SN) | C160404 | 3 |
| QW/ST side entry | BM04B-SRSS-TB(LF)(SN) | C160390 | 3 |
| Tactile button | SKRPACE010 | C139797 | flag only (accepted) |
| Power switch | 1TS003B-1600-3500A-CT | C255808 | 1 |
| Ferrite bead | MPZ2012S601AT000 | C21519 | 2 |
| MCU, small | STM32F030K6T6 | C46830 | 3 |

0402 parts (robot-main only) are outside the standard set and stay so.

Found on the way, to be fixed on the boards: current-voltage-power and force say
MPN 2N7002K with LCSC # C15310, which is the FDV301N (the user: the part wanted is 2N7002K-7,
C85047); mini-board, pi-hat and robot-main say NCE3401AY-ES with numbers for ESE3401AY / AO3401A;
robot-main's 2N7002K C3008053 and SD103AW C5345965, and car's 1N4448W C5805633, are listed only.

## 4. What already exists and gets reused

| Need | Already there |
|---|---|
| Every placed part with value, footprint, MPN, `LCSC #` | the component record (`components.py`, PLAN-COMPONENTS) |
| Distributor part number read whatever the field is called, written as `LCSC #` | `fieldnames.py`, `partfields.py` |
| RoHS status with certificate / listed / not listed, cached per number | `rohs.py` (`lookup`, `PartInfo.status`, `find_by_mpn`) |
| Put another part in a part's place, proved on a copy | `replace.py` (`plan_replacement`, `NewPart`), `proof.py`, `kcs replace` |
| Imported footprint -> stock KiCad footprint, pads must line up, DRC judges | `swap.py` (F-SWAP), `data/stock_rules.toml` |
| A library policy file, read on every scan | `manifest.py` (`kicad-library.toml`) |
| Library symbol edits with preview, gate, undo | `fixes.py`, `libops.py` |
| Who uses a library part | `libview.py` |
| Writing KiCad's own configuration with a yes first | `register.py`, `kicadenv.py` |

## 5. The list: `standard-parts.toml`

Lives in a library folder beside `kicad-library.toml` (Kicad-Libs first; any library may carry
one). KiCadSanity reads every library's file and merges them. A value claimed by two libraries
with different part numbers is a **conflict**: reported on the dashboard, never resolved
silently. One entry per standard:

```toml
# Standard parts: the part to use for this kind, package and value unless a board says why not.
[[standard]]
kind = "C"                      # reference prefix: R, C, L, D, Q, U, J, SW, FB, Y ...
package = "0603"                # matched against the footprint name (0603 / 1608Metric)
value = "100nF"                 # canonical spelling; see [values]
mpn = "CL10B104KB8NNNC"
lcsc = "C1591"
footprint = "Capacitor_SMD:C_0603_1608Metric"   # the standard footprint too (2026-10-07)
note = "50V X7R"
since = 2026-10-07
previous = [{ mpn = "CL10B104KO8NNNC", lcsc = "C66501", until = 2026-10-07 }]   # when replaced (§7)

[[retired]]                     # a former standard, kept so boards still on it can be told
kind = "R"
package = "0603"
value = "10k"
mpn = "0603WAF1002T5E"
lcsc = "C25804"
retired = 2026-10-07
retired_reason = "no RoHS certificate at LCSC"   # set: boards still on it get P-STD-06
successor = "RC0603FR-0710KL"

[[standard]]
kind = "U"
role = "LDO 3.3V 600mA"         # non-passives match on MPN family, not value
mpn = "AP2112K-3.3TRG1"
aliases = ["AP2112K-3.3"]       # spellings that mean the same part
lcsc = "C51118"
footprint = "Package_TO_SOT_SMD:SOT-23-5"

[values]                        # what counts as the same value
same = [["10nF", "0.01uF", "10n"], ["3.3k", "3k3", "3.3K", "3K3"], ["4.7uF", "4u7", "4.7u"]]
```

Matching: a placed part matches a standard when its kind, package and normalised value agree
(passives), or its MPN or an alias agrees (others). Normalisation lives in one function
(`standards.same_value`): units and multipliers (n/u/p, k/M/R), case, "3k3" style, trailing
F / Ω / ohm. The canonical spelling is the first in each `same` list.

## 6. The mark on the library symbol

For every symbol in the list: a hidden field **`Standard`** = `yes`, the word `standard`
added to `ki_keywords`, and the Description prefixed `[STD]`. The field is what tools read;
the keyword and prefix are what a person sees in KiCad with no setup. A symbol that drops
off the list loses all three. Written by an improvement (F-STDMARK, §9) like every library
change: shown first, applied with a yes, undoable.

What KiCad does with it (KiCad 9/10, from the Schematic Editor manual and `eeschema.json`):

- the symbol chooser's search matches name, keywords, description **and every other field**,
  across all libraries at once - `standard 10k` finds the standard 10k wherever it lives;
- any field can be a column (right-click the header, *Select Columns*); saved in
  `eeschema.json` under `lib_tree.columns`. KiCadSanity offers to add `Standard` and
  `LCSC #` there, with the same yes-first flow as registering a library;
- whole libraries can be pinned to the top of the tree (`pinned_symbol_libs`, global or in
  the `.kicad_pro`); single symbols cannot, and KiCad has no other ranking;
- KiCad keeps no list and needs none: a `Standard` field in Kicad-Libs and one in
  MyKiCadLibrary behave the same. The list is KiCadSanity's.

**Special parts.** A placed part that is deliberately not standard carries a **`Special`**
field on the instance in the schematic, with the reason (`25V`, `C0G`, `2kV`, `low ESR`,
`0.1%`). It documents the choice and switches the check off for that instance. `kcs` can add
it (`kcs special <project> <ref> "<reason>"`), and the Decisions card offers it as *Leave it,
it is special because …*.

## 7. The list changes over time

2026-10-07: *"I assume it will still be possible to add new 'standard' components and
change the components that are currently 'standard' at any time. This is an important feature
as things might need to change over time. I would like KiCadSanity to help with this by
showing when things are consistent with the standard parts, finding things that should be
standardised, etc."*

The list is a plain file in a git-tracked library, so it can be edited by hand at any time;
the tool's job is to make each kind of change easy and to say what it means for the boards.

**Three kinds of change**, each a dashboard action and a `kcs standards` subcommand, each
shown first and written with a yes (the file edit is one undoable write like any other):

| Change | How | What follows |
|---|---|---|
| **Add** a standard | from a candidate (below), from a part on a board, from a library symbol, or by LCSC number (`kcs part add` fetches it if the library lacks it) | RoHS checked first - a part that is not *certified* is refused as a standard, with the reason; F-STDMARK marks the symbol; boards using other parts for that value start showing P-STD-01 |
| **Replace** a standard (a new part number for the same kind/package/value) | pick the new part; the old one may be kept as `previous` with a date | boards on the old part show P-STD-01 with "was the standard until <date>"; F-STD moves them; the old symbol loses its mark |
| **Retire** a standard (the value is no longer standard at all) | remove the entry | the symbol loses its mark; boards using it show nothing (it is now simply "other"), unless `retired_reason` says to flag it (a part found non-RoHS, say) - then P-STD-06 |

Every change is a git commit in the library when the user commits it, so the history of the list
is the library's history. `kcs standards log` prints it from git.

**Finding what should be standardised** - candidates, worked out from the component records
on every scan and shown on the Standards page and as P-STD-05:

- a kind/package/value with no standard that is used on **two or more boards**, ranked by
  boards × pieces (today: 10k on 8 boards would top it, were it not standard);
- a value used on one board in quantity (ten or more pieces);
- a part number used on several boards for a value that has a standard **different** from it
  (the UNI-ROYAL 10k today: the strongest sign the list and the boards disagree, and the
  question is which should move);
- an MPN family split across spellings or numbers (AP2112K-3.3 / AP2112K-3.3TRG1): a
  candidate for `aliases`.

Each candidate card says: the value, the boards and pieces, the part numbers in use with
their RoHS state, and the certified one with the deepest stock as the proposed standard. *Make
it standard* adds it (the Add row above); *Not a standard* remembers the dismissal in
`state.json` so it is not asked again until the facts change.

**Consistency, per board and overall** - what "consistent with the standard parts" looks like:

- every placed part is in exactly one state: **standard** (the standard part on the standard
  footprint), **special** (has a `Special` reason), **candidate** (matches a candidate, no
  standard yet), **non-standard** (a standard exists and this is not it - P-STD-01), or
  **other** (nothing to say: a one-off, an IC with no standard role);
- the Projects table shows the five as chips, and a board is "consistent" when it has no
  non-standard parts; the Standards page shows the same across all boards, and which boards
  a change to the list would touch, before it is made;
- the overall figure: how many of the boards' distinct part numbers are standards, and the
  feeder count a combined build needs (§10).

## 8. Checks

| Id | Sev | Finding | Fix |
|---|---|---|---|
| **P-STD-01** | W | A placed part matches a standard (kind, package, value - or MPN alias) but is not the standard part number, and the instance has no `Special` field. Names the standard, and the date if the standard changed | F-STD |
| **P-STD-02** | I | A standard part on a footprint other than the standard's (`Shared:C0603` for a `Capacitor_SMD:C_0603_1608Metric` standard) | F-SWAP (existing) |
| **P-STD-03** | W | A placed part's MPN and `LCSC #` name different parts (the 2N7002K / C15310 case) | decision: which is meant |
| **P-STD-04** | W | A standard part's value spelt otherwise than the canonical spelling | F-VALUE |
| **P-STD-05** | I | A candidate for standardisation (§7) touches this board | *Make it standard* / *Not a standard* |
| **P-STD-06** | W | A retired standard with a `retired_reason` is still on the board | F-STD to its successor, if one is named |
| **P-STD-07** | W | The standard part, but placed from its own copy of a symbol rather than the list's library symbol (photogate: the standard 100R on an embedded-only `0402WGF1000TCE_2`) | F-STD relinks it when the drawing is the same; otherwise `kcs standards redraw` |
| **P-STD-07** | I | A standard part whose schematic symbol is another part's library symbol (after F-STD) | F-RELINK to the standard's symbol (not built) |
| **L-STD-01** | W | A library symbol on the list without the mark, or marked but not on the list | F-STDMARK |
| **L-STD-02** | E | Two libraries' lists claim the same kind/package/value with different parts | decision |
| **L-STD-03** | W | A standard part is no longer *certified* at LCSC, or out of stock (re-checked on every scan, cached with the RoHS TTL) | report; *Replace* with a certified one |
| **L-STD-04** | I | A standard no board uses | report; *Retire* offered |

P-STD-01 is a warning, never an error: a non-standard part is a cost, not a fault.

## 9. Improvements

- **F-STD** - put the standard part in the place of a matching non-standard one. This *is*
  `kcs replace`: `replace.plan_replacement` with the standard's `NewPart` (MPN, `LCSC #`,
  manufacturer, Value in canonical spelling), proved on a copy by ERC, DRC with schematic
  parity and the fabrication-outputs comparison, then preview -> gate -> apply. Where the
  footprint differs too, the plan carries the F-SWAP for the same refs (the standard names
  its footprint, §5), judged together. Many refs in one go (a whole board's 100nF at once).
- **F-STDMARK** - the library side of §6: field, keyword, Description prefix on the listed
  symbols; removed from delisted ones.
- **F-VALUE** - the Value text rewritten in the canonical spelling where it differs only in
  spelling (`0.01uF` -> `10nF`, `3k3` -> `3.3k`). Schematic only; the part is unchanged.
- Field repair for P-STD-03 is a Decisions card: *MPN is right* / *LCSC # is right*, each a
  one-field edit.

## 10. The dashboard

- **Projects table**: a **feeders** column - distinct part numbers on the board - with chips
  for standard / special / other (the component-record counts, PLAN-COMPONENTS C4); a number
  is clickable to the Parts tab filtered to those parts.
- **A set of boards**: tick boards on the Projects table -> "feeders for these together", the
  union of distinct part numbers, split the same way, and the list of what each board adds
  beyond the shared set. This is the number the PnP decides on.
- **Parts tab** and **library view**: `Standard` as a column; a `Special` reason shown as a
  chip with its text.
- **Standards page** (its own tab on the dashboard, since the list spans libraries and boards):
  the merged list with each standard's state (certified / lost its certificate / out of stock
  on the last check), how many boards and pieces use it, its history; the candidates of §7
  ranked, each with *Make it standard* / *Not a standard*; the Add / Replace / Retire actions,
  each previewing which boards it touches; conflicts between libraries' files.
- `kcs standards [--json]` prints the merged list with its state; `kcs standards check
  <project>` the P-STD findings; `kcs feeders <project>... [--json]` the slot counts.

## 11. Phases

| Phase | What | Done when |
|---|---|---|
| **S1 List** | `standards.py`: read and merge `standard-parts.toml` files; `same_value`; `kcs standards`; the file for Kicad-Libs written with §3 | the file loads, every entry resolves to a symbol in a library or is reported missing; `same_value` has a test per family of spellings |
| **S2 Mark** | F-STDMARK + L-STD-01/02; the `eeschema.json` column offer | Kicad-Libs' listed symbols carry the field, keyword and prefix; KiCad's chooser shows the column after the offer is accepted |
| **S3 Check** | P-STD-01..04, L-STD-03, the `Special` field, `kcs special` | `kcs standards check sound-main` names its UNI-ROYAL and 16V-100nF parts and nothing special |
| **S4 Improve** | F-STD on the replace machinery, many refs at once, with the footprint swap; F-VALUE | a board's passives moved to the standard set on a copy with no ERC/DRC/outputs change beyond the fields |
| **S5 Feeders** | the counts of §10 on the Projects table, the ticked-set union, `kcs feeders` | the figure for sound-main + force + photogate together agrees with a hand count |
| **S6 Living list** | §7: candidates (P-STD-05) ranked from the component records; Add / Replace / Retire as previews on the file; `previous` / `retired` and P-STD-06; L-STD-03/04; the Standards page; `kcs standards log` | adding a standard from a candidate marks the symbol and lights P-STD-01 on the other boards in the next scan; replacing one moves a board with F-STD and the old symbol loses its mark; the candidates list for today's boards puts 10k, 100nF and 1uF (if unlisted) at the top |

S1 first, as a file and a printout: the list must be right before anything is written to a
library. S6 can start as soon as S3's records exist: the candidates are a report before they
are a button. S4 runs on a board the user chooses (sound-main is the obvious one: ten part
numbers, four of them non-standard).

**Progress.** S1 built 2026-10-07: `standards.py` (`read`, `merge` with conflicts and
problems, `same_value` / `parse_value` / `canonical`, `package_of`, `judge` -> a `Verdict`
with the five states, `symbol_file`), `Kicad-Libs/standard-parts.toml` with the 34 parts of
§3 and the `[values].same` groups, `kcs standards [list|check <project>] [--json]`, and
`tests/test_standards.py`. The component record now carries the instance's `Special` field.
Found on the way: two value-spelling traps (`2.2k` is not `22k`: dots stay in value keys; the
JST symbol file has a space in its name, so symbols are found by punctuation-blind part
number) and that **24 of the 34 standards have no symbol in any library yet** - the Yageo
resistors and five of the six Samsung capacitors exist on boards only as KiCad `Device:R` /
`Device:C` or as other makers' symbols. S2 therefore starts with `kcs part add` for those
(the LCSC numbers are in the file), then the mark. First check: sound-main has 55
parts, 23 part numbers, 27 non-standard (its UNI-ROYAL resistors and 16V 100nF), 20 standard,
8 other; mini-board 108 parts, 43 numbers, 67 standard, 41 other, 0 non-standard.

S2 built 2026-10-07: `standards.plan_mark` (F-STDMARK: field, keyword, `[STD]` prefix on;
off a delisted symbol), `standards.plan_symbols` (F-STDSYM: a new one-symbol file for a
value-kind standard without one, cloned from a sibling of the same kind on the same
footprint, Value = part number, `Manufacturer Part`, `Manufacturer` from LCSC, `LCSC #`,
marked), `kcs standards symbols|mark <library> [--apply]` through the usual gate and undo.
Display: the file spells resistor values without the ohm sign (hard to type; the user,
2026-10-07); `display_value` adds it for people and the spelling check ignores it
(`100k` = `100kΩ` = `100K`; `0R` = `0Ω`). Done on Kicad-Libs: 18 passive symbols
cloned; the 6 others added with `kcs part add` (their EasyEDA footprints replaced by the
stock ones the boards already use where pin numbering is unambiguous - SOT-23-5, D_SOD-123,
LQFP-32, R_0805; the 1TS003B keeps its imported footprint with its 3D model); pin types set
with `kcs pintypes`; 34 of 34 standards now have a marked symbol. Found on the way: the
parts intake wrote the distributor field as `LCSC`, not the standard `LCSC #` - fixed in
`parts/intake.py`, and the six symbols renamed with F-FIELDNAMES. Left for the user: the five
imported EasyEDA footprints no symbol now uses (`SOT-25-5_...`, `SOD-123_L2.8...`, `L0805`,
`TQFP-32_...P0.50` - misnamed, it is 0.8 mm pitch) stay until the user decides.

S3 and S4 built 2026-10-07: `standards.issues_for` gives a scan P-STD-01 (one finding per
standard, the refs together), -02, -03, -04 and -06 plus a `standards` block (states, feeder
count); `scan.scan_project` adds them when component records are built, so the dashboard shows
them. `standards.plan_in_project` is **F-STD** inside `fixes.plan_project` (in DEFAULT_FIXERS:
the Improvements tab previews it like the rest), built on `replace.apply` - numbers and maker
on the symbol and its footprint, Value spelt as `display_value` (with the ohm sign, as the user's
boards have it) - with the maker's name read from the standard's library symbol, no network.
`kcs standards fix <project>` plans it alone and proves it with `proof.prove`; `kcs standards
special <project> <refs> "<reason>"` writes the `Special` field (`plan_special`). First run on
sound-main: 27 parts over 6 standards; ERC and DRC unchanged; the proof stopped on
pos.csv (R11/R12 27Ω → 33Ω) - the board was behind the schematic, where the user had changed the
USB series resistors to 33Ω on purpose (fewer values); `--outputs-may-change` added for exactly
that case; applied: 47 standard, 8 other, 0 non-standard. **Open:** the schematic symbols still
link to the old part's library symbol (`Shared:0603WAF1002T5E` with the fields of
RC0603FR-0710KL); a relink to the standard's symbol (`libops relink` machinery) is the next
improvement, P-STD-07.

S5 built 2026-10-08: every component record carries its state (`c["standard"]`); the Parts
tab has a Standard column and "Standard parts" chips; the Projects table has a **Feeders**
column (distinct part numbers, then a chip per state, each opening the Parts tab at those
parts) and multi-select: tick boards and a line under the table says the feeders a run of
them needs together, what all share and what each adds (`standards.feeders_together`,
`ui.feeders_line`); `kcs standards feeders <project>...` prints the same. First figure:
sound-main + force + photogate + thermocouple = 48 feeders, 5 parts shared by all;
force (9) and thermocouple (8) still carry non-standard parts F-STD would fold in.

S6, first half, built 2026-10-08: `standards.candidates` (shared / quantity / disagree /
aliases, ranked by boards then pieces; aliases grouped by distributor number), `kcs standards
candidates [<project>...]` over every configured board, and `ui_standards.section` under the
Projects table: the merged list with boards and pieces per standard and whether its symbol
exists, conflicts, and the candidates with the part most boards use as the proposal. Read-only.
First run over 13 boards: 19 candidates - 12 of them "boards disagree with the list" (the
UNI-ROYAL parts F-STD has not yet moved), then 20k / 2.2M / 2.7k / 732k on two boards each
with no standard. Found on the way: CTL and Distance-Sensor fail in `components.components`
with `KeyError: ''` (not standards-related, to look at). **Still to build in S6:** the Add /
Replace / Retire actions on the file with their previews, `previous` / `retired` bookkeeping
and P-STD-06 on the dashboard, `kcs standards log`, L-STD-03/04 on every scan.

Also 2026-10-08 (the user: "Robot-main is already using a lot of non-standard parts but it is also
manufactured in larger volumes so the PnP compatibility approach is not necessary for Robot-main"):
a board can be **exempt** - `kcs standards exempt <project> "<reason>"` writes
`[standards] exempt = true` into the project's `kicadsanity.toml` (a new, git-tracked file
for the project's own notes to the tool); the scan then raises no P-STD findings for it, the
candidates and the ticked-set feeder figure leave it out, and the Projects table says
"exempt". Robot-main is exempt. The AP2112K-3.3 stays the LDO standard with no retirement entry
for Robot-main's ME6211 (same day).

Review of the sensor boards, 2026-10-18 (the user: R, C, L first; CTL boards and robot-main are not part
of the pick-and-place set - the CTL boards are now exempt like robot-main). New standards, every one
certified at LCSC: 470R `RC0603FR-07470RL` C114669, 2.7k `RC0603FR-072K7L` C114612, 20k
`RC0603FR-0720KL` C105575, 2.2M `RC0603FR-072M2L` C137747, 0805 0R `RC0805JR-070RL` C96345, 732k
`RC0603FR-07732KL` C246003 (TPS61022 feedback on Mini and PiHat), and the TPS61022 boost inductor
by part number: Bourns `SRP4020TA-1R0M` C913245 in place of TAI-TECH's TMPC0402HP-1R0MG-Z02
(C357131: no certificate document) - the same ratings, and Bourns' land pattern is the Sunlord
footprint the boards use, so the outputs did not change; its symbol is KiCad's `Device:L` with
the part's fields. An R/C/L/FB with a `role` and no `value` is now matched by part number (a
power inductor's footprint name says no package: `L_Sunlord_MWSA0402S` read as "0402"). 41
standards. Value changes the user chose, made with the new `kcs replace --value`: current-voltage-power
SPI series R5/R7-R10 47R -> 33R, C19/C24 (+-5V) 4.7uF 25V -> the 16V standard, C3 (ADR4540
output) 2.2uF -> 4.7uF; force R8/R9 (HX717 input filter) 51R -> 100R. Special: current-voltage-power's
0.1% dividers (R13/14/17/18/29/32 1k, R15/19/31 22k, R27/28 20k) and C16/C17 (25V on Vin) - F-STD
would otherwise have put 1% parts in. F-STD then on six boards: **no sensor board has a
non-standard part**; the eight boards together need 134 -> 117 feeders. Left open: force R10/R11
(13.3k/22k set the HX717 AVDD at about 3.3V from a 3.3V supply - a design question), and
sound-main's 3.3uH, which stays: Raspberry Pi require the polarity-marked Abracon
AOTA-B201610S3R3-101-T for the RP235x regulator (0 at LCSC, 9,020 at Mouser on 2026-10-18).
Fixed on the way: a part known only by a standard's LCSC number is that standard; F-STD wrote
the list's spelling on the board while the schematic kept its own (`10k` / `10kΩ`) and filled
in maker's numbers on the board only - both made schematic parity worse; the feeder count took
a standard known by its MPN and by its LCSC number as two parts; the state reads "non-standard".
Found on current-voltage-power: its board said 22k for R23/R24/R33 where the schematic (and BOM)
said 2.2k - the position file now agrees.

## 12. Decisions (2026-10-07)

1. **4.7uF**: the 16V part, CL10A475KO8NNNC (C19666).
2. **Resistors**: 1% 0603. UNI-ROYAL was the first choice; the RoHS check showed only 5 of 13
   values certified against 13 of 13 for Yageo RC0603FR-07, so **Yageo** is the family.
3. **1uF**: stay on the 50V CL10A105KB8NNNC (C15849) - back in stock.
4. **SP0503BAHTG and SKRPACE010** (LCSC's RoHS flag without a certificate document): both
   accepted as they are.
5. **2N7002K / C15310 on current-voltage-power and force**: the part wanted is 2N7002K-7, C85047.
6. **0402**: not part of the standard set; robot-main keeps its own parts.
7. **The list names the footprint** as well as the part, so F-STD and F-SWAP act together.
8. **The mark is a field** (`Standard`), usable in any library, not a separate pinned library.
9. **The list lives in Kicad-Libs**; other libraries may carry one; KiCadSanity merges them,
   KiCad simply searches the fields.
10. **Special** is marked on the schematic instance, with the reason.
11. **The list is alive**: standards can be added, replaced or retired at any time; the tool
    keeps the history, says which boards each change touches, flags boards left on a former
    standard, and proposes candidates from what the boards already share (§7).

## 13. Sources

Part data: the 15 boards via `kcs overview --json`, 2026-10-07. RoHS: LCSC product pages
through `rohs.lookup`, 2026-10-07. KiCad chooser behaviour: KiCad 9 Schematic Editor manual
(symbol chooser: search, columns, pinned libraries) and `eeschema.json` / `kicad_common.json`
on the user's machine.

## The loaded feeder set (2026-10-21)

The user: "One clear goal for standard parts is to establish a set of parts that can be left on
feeders of a PnP machine and used to populate many of the parts on boards ... to minimize
feeder swapping and maximise productivity", without compromising any board's function. So a
standard is a part on the machine's loaded feeders, and what counts is how much of each board
those feeders place.

- **The machine** is configuration (`[pnp]` in the machine-local config, Settings: machine and
  feeders it holds - 48 on the machine in use). It is the budget the core set and the
  consolidation suggestions are measured against.
- **Tier** on a list entry: `tier = "core"` (the default: always loaded) or `"kit"` (loaded for
  a run of the boards that need it). `standards.budget(merged, slots)`: core and kit feeders,
  the slots left.
- **Coverage** in each board's standards block: `placed`, `on_loaded` (placements on core
  standards), `extra` / `extra_numbers` (feeders to load beyond the core set). The Projects
  table's "On loaded feeders" column ("87% · +7"); the ticked-boards line adds what a run needs
  beyond the loaded set and whether the machine's free slots hold it.
- The Library tab's Standard column: standard, standard (kit), retired.
- First figures (8 sensor boards): 572 placements, 74% on the 41 standards; 110
  distinct parts; 15 non-standard parts on two or more boards; 36 used once in the whole set.
- Consolidation review, first families (P-MOSFETs, Schottky and signal diodes, N-MOSFETs):
  see the decisions recorded with the user's answers.

