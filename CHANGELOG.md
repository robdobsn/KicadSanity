# Changelog

## 0.1.0 (unreleased)

The first release. KiCadSanity has been used since September 2026 on about twenty boards
(EasyEDA imports and native KiCad 10 projects) and their shared libraries.

### New in this release

- **`kcs setup`**: the first run. It offers the library folders behind the libraries already
  in KiCad's library list, and the folders of the projects KiCad opened lately. It shows what
  it would add and checks the setup; `--apply` saves it. `--library`, `--root`, `--project`
  name folders by hand, and `--kicad` names the KiCad to use. In the dashboard:
  *Settings > Suggest folders from KiCad*.
- **`kcs doctor`**: checks that the KiCad setup gives the same results as on another computer.
  It covers the install and its exact release, whether `kicad-cli` and KiCad's Python with
  `pcbnew` work, path variables (undefined, missing, set in the environment, two names for one
  folder), library table rows (missing, registered by full path, reached through another
  variable than the library's manifest names) and fonts the boards use that are not installed.
  Each finding says what to do. A **setup fingerprint** leaves out machine-specific paths, so
  two computers can be compared. In the dashboard: *Settings > KiCad setup > Check*.
- **The KiCad to use** can be named: `[kicad] install` in the settings, or `KCS_KICAD`.
  The macOS app bundle and a Linux package under `/usr` are found.
- **Exact KiCad release** (`10.0.8`, not `10.0`) is kept with recorded fabrication outputs. A
  comparison of outputs exported by two different releases says so. An in-place KiCad update
  now invalidates kept scan results.

### Tests

- **A test board in the repository** (`tests/boards/`): a small I2C sensor breakout as KiCad's
  EasyEDA importer writes one, built by a script from public EasyEDA library parts, with
  layout traps for the standard-footprint swap that KiCad's DRC must catch. The fix, swap,
  promotion and import tests now run for everyone; before, they needed a private board.
- The test sandbox keeps KiCad's own libraries when the library list names them one by one
  (a list carried over from KiCad 9); it had dropped them, and with them every swap.

### Faster

- Scanning one project is about 7x faster (57 s to 8 s for a small board with two libraries
  configured). Each library file looked up its KiCad nickname by resolving every row of
  KiCad's library table again, which is a system call per row on Windows.

### Quieter

- P-SYNC-05 (part not in the board's sync record) is one finding per board, not one per part:
  "58 symbols and 26 footprints not in the sync record yet". A board that had never been
  recorded listed every part it used (an EasyEDA import: 90 of its 102 notes). A part whose
  board copy differs from the library's still gets a finding of its own, saying how it differs.

### Fixed

- Project discovery stopped with an error on a folder entry Windows cannot read (a WSL symlink
  inside a build folder under a project root). Such entries are now skipped.
- `kcs settings import` keeps this computer's own `[kicad] install` setting, as it keeps the
  Mouser key.
