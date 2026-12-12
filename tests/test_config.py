"""Machine-local configuration: where projects are looked for."""

from pathlib import Path

from kicadsanity import config


def _project(folder: Path, name: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    pro = folder / f"{name}.kicad_pro"
    pro.write_text("{}")
    return pro


def test_archived_and_backup_folders_are_left_off_the_dashboard(tmp_path):
    """2026-09-28: old revisions go under Robot-main/archive - findable, not listed."""
    live = _project(tmp_path / "Robot-main" / "BOT-R1D-05112024", "BOT-R1D-05112024")
    _project(tmp_path / "Robot-main" / "archive" / "Bot-RC1", "Bot-RC1")
    _project(tmp_path / "Robot-main" / "Archive" / "Bot-R1D", "Bot-R1D")
    _project(tmp_path / "Robot-main" / "BOT-R1D-05112024-backups", "BOT-R1D-05112024")
    other = _project(tmp_path / "Other", "Other")
    cfg = config.LocalConfig(path=tmp_path / "x.toml", roots=[tmp_path])
    assert config.discover_projects(cfg) == sorted([live.resolve(), other.resolve()])
    # an archived project can still be listed on purpose
    wanted = tmp_path / "Robot-main" / "archive" / "Bot-RC1" / "Bot-RC1.kicad_pro"
    cfg.add("projects", wanted)
    assert wanted.resolve() in config.discover_projects(cfg)
