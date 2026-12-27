"""Small, argument-array-only Git helpers.

All Git calls are read-only except the explicit worktree helpers.  No shell is
used, so repository paths cannot be interpreted as shell syntax.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Optional

from meru.core.models import GitSnapshot
from meru.orchestration.executor import safe_subprocess_env


def _run_git(
    root: Path,
    args: list[str],
    *,
    timeout: int = 20,
) -> subprocess.CompletedProcess[str]:
    env = safe_subprocess_env({"GIT_TERMINAL_PROMPT": "0"})
    return subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        shell=False,
        env=env,
    )


def is_git_repo(root: Path) -> bool:
    try:
        result = _run_git(root, ["rev-parse", "--is-inside-work-tree"], timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.strip().lower() == "true"


def has_commits(root: Path) -> bool:
    try:
        result = _run_git(root, ["rev-parse", "--verify", "HEAD"], timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def list_git_files(root: Path) -> Optional[list[str]]:
    """List tracked and untracked non-ignored files using Git's ignore engine."""
    try:
        result = _run_git(
            root,
            ["ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return sorted({item for item in result.stdout.split("\x00") if item})


def _parse_status_line(line: str) -> Optional[str]:
    if len(line) < 4:
        return None
    payload = line[3:]
    if " -> " in payload:
        payload = payload.split(" -> ", 1)[1]
    return payload.strip().replace("\\", "/") or None


def git_snapshot(root: Path) -> GitSnapshot:
    if not is_git_repo(root):
        return GitSnapshot(is_repo=False, error="Not a Git repository")
    snapshot = GitSnapshot(is_repo=True)
    try:
        branch = _run_git(root, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=10)
        commit = _run_git(root, ["rev-parse", "--short", "HEAD"], timeout=10)
        status = _run_git(
            root, ["status", "--porcelain=v1", "--untracked-files=all"], timeout=20
        )
        diff = _run_git(root, ["diff", "--stat", "HEAD"], timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        snapshot.error = f"Git inspection failed: {exc}"
        return snapshot

    snapshot.branch = branch.stdout.strip() if branch.returncode == 0 else ""
    snapshot.commit = commit.stdout.strip() if commit.returncode == 0 else ""
    entries = [line for line in status.stdout.splitlines() if line.strip()]
    snapshot.status_entries = entries
    changed: list[str] = []
    for line in entries:
        parsed = _parse_status_line(line)
        if parsed:
            changed.append(parsed)
    snapshot.changed_files = sorted(set(changed))
    snapshot.dirty = bool(entries)
    snapshot.diff_stat = diff.stdout.strip() if diff.returncode == 0 else ""
    return snapshot


def git_diff_patch(root: Path, *, max_chars: int = 60_000) -> str:
    try:
        result = _run_git(root, ["diff", "HEAD"], timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"[git diff unavailable: {exc}]"
    text = result.stdout
    if len(text) > max_chars:
        return text[:max_chars] + "\n... [diff truncated by Meru]"
    return text


def create_worktree(root: Path, path: Path, branch: str) -> tuple[bool, str]:
    if path.exists():
        return False, f"Worktree path already exists: {path}"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = _run_git(
            root,
            ["worktree", "add", "-b", branch, str(path), "HEAD"],
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"git worktree add failed: {exc}"
    output = (result.stdout + result.stderr).strip()
    return result.returncode == 0, output


def remove_worktree(root: Path, path: Path) -> tuple[bool, str]:
    try:
        result = _run_git(root, ["worktree", "remove", "--force", str(path)], timeout=120)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"git worktree remove failed: {exc}"
    return result.returncode == 0, (result.stdout + result.stderr).strip()
