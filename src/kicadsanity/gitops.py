"""Git state of a folder, via the git CLI (so existing credentials just work).

``status()`` is read-only and offline. ``fetch()`` contacts the remote and is only called
on request or by the background refresher.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path

GREEN, AMBER, RED, GREY = "green", "amber", "red", "grey"


@dataclass
class GitStatus:
    path: Path
    is_repo: bool = False
    root: Path | None = None
    branch: str = ""
    has_commits: bool = False
    remote_url: str = ""
    upstream: str = ""
    ahead: int = 0
    behind: int = 0
    modified: list[str] = field(default_factory=list)  # tracked files with changes (under path)
    untracked: list[str] = field(default_factory=list)  # untracked files/folders (under path)
    error: str = ""

    @property
    def clean(self) -> bool:
        return self.is_repo and self.has_commits and not self.modified and not self.untracked

    @property
    def lamp(self) -> str:
        """green: clean and level with upstream - amber: local changes or ahead -
        red: behind or diverged - grey: not a repo, no baseline commit, or a branch that is
        not on the remote (nothing to compare with)."""
        if not self.is_repo or not self.has_commits or not self.upstream:
            return GREY
        if self.behind:
            return RED
        if self.ahead or self.modified or self.untracked:
            return AMBER
        return GREEN

    @property
    def summary(self) -> str:
        if not self.is_repo:
            return "not a git repository"
        if not self.has_commits:
            return f"no commits yet ({len(self.untracked)} untracked)"
        bits = []
        if not self.upstream:
            # plain words: a branch nobody has pushed, or a repository with no remote at all
            bits.append("not pushed yet" if self.remote_url else "no remote")
        if self.ahead:
            bits.append(f"ahead {self.ahead}")
        if self.behind:
            bits.append(f"behind {self.behind}")
        if self.modified:
            bits.append(f"{len(self.modified)} modified")
        if self.untracked:
            bits.append(f"{len(self.untracked)} untracked")
        return ", ".join(bits) or "up to date"

    @property
    def label(self) -> str:
        """Branch and state together, for a column: 'main · up to date'."""
        return f"{self.branch} · {self.summary}" if self.branch else self.summary

    def gate_open(self) -> bool:
        """May a fixer write here? Needs a baseline commit and nothing uncommitted (PLAN D2)."""
        return self.clean


def _git(path: Path, *args: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(path), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def status(path: Path) -> GitStatus:
    """State of ``path`` within its repository (changes elsewhere in the repo are ignored)."""
    st = GitStatus(path=path)
    if not path.exists():
        st.error = "path does not exist"
        return st
    try:
        top = _git(path, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.TimeoutExpired) as e:
        st.error = str(e)
        return st
    if top.returncode != 0:
        return st
    st.is_repo = True
    st.root = Path(top.stdout.strip())
    st.has_commits = _git(path, "rev-parse", "--verify", "-q", "HEAD").returncode == 0
    st.branch = _git(path, "branch", "--show-current").stdout.strip()
    st.remote_url = _git(path, "remote", "get-url", "origin").stdout.strip()

    # porcelain v1, limited to this folder; "??" = untracked, anything else = tracked change
    out = _git(path, "status", "--porcelain", "--untracked-files=normal", "--", ".").stdout
    for line in out.splitlines():
        if len(line) < 4:
            continue
        code, name = line[:2], line[3:].strip().strip('"')
        (st.untracked if code == "??" else st.modified).append(name)

    if st.has_commits:
        up = _git(path, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}")
        if up.returncode == 0:
            st.upstream = up.stdout.strip()
            counts = _git(path, "rev-list", "--left-right", "--count", "HEAD...@{upstream}")
            if counts.returncode == 0:
                ahead, behind = counts.stdout.split()
                st.ahead, st.behind = int(ahead), int(behind)
    return st


def head(path: Path) -> str:
    """The commit HEAD points at ("" outside a repository or before the first commit)."""
    done = _git(path, "rev-parse", "HEAD")
    return done.stdout.strip() if done.returncode == 0 else ""


def shared_default_branch(path: Path) -> str | None:
    """The branch name if ``path`` is in a repository that HAS A REMOTE and is on its default
    branch (main/master, or whatever origin/HEAD points at); otherwise None.

    Writing library changes straight onto a shared default branch bypasses review, so callers
    refuse unless told otherwise. A local-only repository is nobody else's business, and so is
    one whose ``kicad-library.toml`` says ``review_branches = false``.
    """
    folder = path if path.is_dir() else path.parent
    while not folder.is_dir() and folder != folder.parent:
        folder = folder.parent
    try:
        if not _git(folder, "remote").stdout.strip():
            return None
        current = _git(folder, "branch", "--show-current").stdout.strip()
        head = _git(folder, "symbolic-ref", "--short", "refs/remotes/origin/HEAD").stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    defaults = {"main", "master"} | ({head.split("/", 1)[-1]} if head else set())
    if current not in defaults or not review_branches(folder):
        return None
    return current


def review_branches(folder: Path) -> bool:
    """Do changes to the library ``folder`` is in go on a branch for review first? Its
    ``kicad-library.toml`` (the nearest one up, within the repository) says
    ``review_branches = false`` when not (2026-10-21: "nobody is using them but me")."""
    import tomllib

    for d in (folder, *folder.parents):
        manifest = d / "kicad-library.toml"
        if manifest.is_file():
            try:
                data = tomllib.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return True
            return data.get("review_branches", True) is not False
        if (d / ".git").exists():
            break
    return True


def uncommitted(paths: list[Path]) -> list[Path]:
    """Those of ``paths`` that differ from what is committed (modified, new, or not in a
    repository at all). Asked of git each time: the answer changes when the user commits."""
    found = []
    for path in paths:
        if not path.parent.is_dir():
            continue  # a removed file whose folder went with it: nothing left to commit here
        try:
            out = _git(path.parent, "status", "--porcelain", "--", path.name)
        except (OSError, subprocess.TimeoutExpired):
            found.append(path)
            continue
        if out.returncode != 0 or out.stdout.strip():
            found.append(path)
    return found


# KiCad 10's own working files beside a project: its local history (a nested git
# repository, which git would otherwise record as a submodule pointer), its backup zips, the
# per-user editor state (.kicad_prl: visible layers, last-used settings) and the footprint
# cache it rebuilds. None belongs in a project's repository (2026-10-17).
KICAD_IGNORE = (".history/", "*-backups/", "*.kicad_prl", "fp-info-cache")


def ignore_lines(root: Path) -> list[str]:
    """The lines of the repository's .gitignore (empty when there is none)."""
    try:
        return (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def kicad_ignore_missing(root: Path) -> list[str]:
    """Which of KiCad's working folders the repository's .gitignore does not cover."""
    have = {line.strip().rstrip("/") for line in ignore_lines(root) if line.strip()}
    return [p for p in KICAD_IGNORE if p.rstrip("/") not in have]


def tracked_paths(root: Path, *pathspecs: str) -> list[str]:
    """Paths git tracks under ``root`` that match the pathspecs (e.g. ``.history``)."""
    try:
        out = _git(root, "ls-files", "--", *pathspecs)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [p for p in out.stdout.splitlines() if p]


def fetch(path: Path, timeout: int = 60) -> tuple[bool, str]:
    """Update remote-tracking branches. Returns (ok, message)."""
    try:
        result = _git(path, "fetch", "--quiet", "--prune", timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    return result.returncode == 0, (result.stderr or result.stdout).strip()
