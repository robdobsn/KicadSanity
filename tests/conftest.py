"""Shared test fixtures.

The board tests start from ``tests/boards/`` (``main``: a small board as KiCad's EasyEDA
importer writes one, built by ``tests/boards/make_test_board.py``), and from boards of your
own: those live OUTSIDE this repository and are never copied into it.
``tests/fixtures.local.toml`` (git-ignored; see ``fixtures.example.toml``) says where they
are and which git commit to read them at. Pinning to a commit keeps expected results stable
even after the live boards get fixed. Every board is copied into pytest's temp folder, so
tests can modify them freely without touching the originals.
"""

from __future__ import annotations

import re
import subprocess
import tomllib
import zipfile
from pathlib import Path

import pytest

pytest_plugins = ["nicegui.testing.user_plugin"]  # simulated-user fixture for UI tests

LOCAL = Path(__file__).parent / "fixtures.local.toml"
TEST_BOARD = Path(__file__).parent / "boards" / "I2C Sensor Breakout V1.0"


@pytest.fixture(autouse=True)
def _isolated_kicadsanity_home(tmp_path_factory, monkeypatch):
    """No test may read or write the user's own KiCadSanity configuration, state or cache."""
    home = tmp_path_factory.mktemp("kicadsanity-home")
    monkeypatch.setenv("KCS_CONFIG_HOME", str(home))
    # (a short path: clones and unpacked zips nest deeply, and Windows stops at 260 characters)
    monkeypatch.setenv("KCS_CACHE_HOME", str(tmp_path_factory.mktemp("kcs-cache")))
    # ... nor their API keys: no test may ask a distributor anything with the user's key
    monkeypatch.delenv("KCS_MOUSER_API_KEY", raising=False)
    monkeypatch.setenv("KCS_SECRETS_FILE", str(home / "no-secrets-here.toml"))


def git(path: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)


def commit_all(path: Path, message: str = "baseline") -> None:
    if not (path / ".git").exists():
        git(path, "init", "-b", "main")
        git(path, "config", "user.email", "t@example.com")
        git(path, "config", "user.name", "T")
    git(path, "add", ".")
    git(path, "commit", "-m", message)


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """(env, library folder): a scratch KiCad config seeded from the real one, and a library.

    KICAD_CONFIG_HOME points KiCadSanity AND kicad-cli at the scratch config, so neither the
    user's libraries nor their KiCad settings are touched.
    """
    import shutil

    from kicadsanity import kicadenv

    real = kicadenv.discover()
    config = tmp_path / "kicad-config" / real.install.version
    config.mkdir(parents=True)
    for name in ("sym-lib-table", "fp-lib-table"):
        if (real.config_dir / name).is_file():
            shutil.copy2(real.config_dir / name, config / name)
        # the scratch config must not know the user's own non-stock libraries; KiCad's own stay,
        # whether as one nested table (a fresh install) or row by row (carried over from 9)
        if (config / name).is_file():
            kept = [
                line
                for line in (config / name).read_text(encoding="utf-8").splitlines()
                if "(lib " not in line or '(type "Table")' in line
                or re.search(r"\$\{KICAD\d+_(SYMBOL|FOOTPRINT)_DIR\}", line)
            ]
            (config / name).write_text("\n".join(kept) + "\n", encoding="utf-8")
    (config / "kicad_common.json").write_text('{"environment": {"vars": null}}')
    monkeypatch.setenv("KICAD_CONFIG_HOME", str(config.parent))

    library = tmp_path / "PartsLib"
    (library / "PartsLib.kicad_symdir").mkdir(parents=True)  # the canonical form: one file each
    (library / "PartsLib.kicad_symdir" / "EXISTING.kicad_sym").write_text(
        '(kicad_symbol_lib\r\n\t(version 20251024)\r\n\t(generator "kicad_symbol_editor")\r\n'
        '\t(symbol "EXISTING"\r\n\t\t(property "Reference" "U")\r\n\t)\r\n)\r\n',
        encoding="utf-8",
        newline="",
    )
    commit_all(library)
    return kicadenv.discover(), library


def _real_boards_config() -> dict | None:
    if not LOCAL.is_file():
        return None
    return tomllib.loads(LOCAL.read_text(encoding="utf-8")).get("real_boards")


@pytest.fixture(scope="session")
def _extracted_boards(tmp_path_factory) -> Path | None:
    cfg = _real_boards_config()
    if not cfg:
        return None
    repo = Path(cfg["repo"])
    if not (repo / ".git").exists():
        pytest.skip(f"fixture repository not found: {repo}")
    out = tmp_path_factory.mktemp("real_boards")
    archive = out / "boards.zip"
    subprocess.run(
        ["git", "-C", str(repo), "archive", "--format=zip", "-o", str(archive), cfg["commit"]]
        + list(cfg["projects"].values()),
        check=True,
        capture_output=True,
    )
    with zipfile.ZipFile(archive) as z:
        z.extractall(out)
    archive.unlink()
    return out


class _Boards(dict):
    """A test that asks for a board the local file does not name is skipped, not failed."""

    def __missing__(self, key):
        pytest.skip(f"no board named {key!r} in tests/fixtures.local.toml")


@pytest.fixture
def imported_boards(_extracted_boards, tmp_path) -> dict[str, Path]:
    """``{name: <project dir>}``: the test board as ``main``, and every board named in
    fixtures.local.toml - a private copy of each, per test."""
    import shutil

    result = _Boards(main=shutil.copytree(TEST_BOARD, tmp_path / "main"))
    if _extracted_boards is None:
        return result
    for key, folder in _real_boards_config()["projects"].items():
        if key == "main":
            pytest.fail('tests/fixtures.local.toml: "main" is the test board - name yours '
                        "something else")  # fmt: skip
        dest = tmp_path / key
        shutil.copytree(_extracted_boards / folder, dest)
        result[key] = dest
    return result
