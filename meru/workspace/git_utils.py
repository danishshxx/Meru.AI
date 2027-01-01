"""Small, argument-array-only Git helpers.

All Git calls are read-only except the explicit worktree helpers.  No shell is
used, so repository paths cannot be interpreted as shell syntax.
"""

from __future__ import annotations

import hashlib
import subprocess
import tempfile
from pathlib import Path, PureWindowsPath
from typing import Optional, Sequence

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


def is_unborn_head(root: Path) -> bool:
    """Return True for a Git repository whose HEAD has no commits yet."""
    if not is_git_repo(root):
        return False
    return not has_commits(root)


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


def git_status_short(root: Path, *, timeout: int = 20) -> str:
    """Return ``git status --short`` output, or an explanatory message."""
    try:
        result = _run_git(root, ["status", "--short", "--untracked-files=all"], timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"[git status unavailable: {exc}]"
    if result.returncode != 0:
        return (result.stderr or result.stdout or "[git status unavailable]").strip()
    return result.stdout.rstrip()


def git_untracked_files(root: Path, *, timeout: int = 30) -> list[str]:
    try:
        result = _run_git(
            root,
            ["ls-files", "--others", "--exclude-standard", "-z"],
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    if result.returncode != 0:
        return []
    return sorted({item.replace("\\", "/") for item in result.stdout.split("\x00") if item})


def _is_excluded_path(rel: str, exclude_prefixes: Sequence[str]) -> bool:
    normalised = rel.replace("\\", "/").strip("/")
    for prefix in exclude_prefixes or ():
        clean = str(prefix).replace("\\", "/").strip("/")
        if clean and (normalised == clean or normalised.startswith(clean + "/")):
            return True
    return False


def _has_unsafe_path(raw: object) -> bool:
    if not isinstance(raw, str):
        return True
    text = raw.strip()
    if not text:
        return True
    if text.startswith(("/", "\\")):
        return True
    try:
        if Path(text).is_absolute():
            return True
    except (OSError, ValueError):
        return True
    try:
        if PureWindowsPath(text).drive:
            return True
    except (OSError, ValueError):
        return True
    parts = text.replace("\\", "/").split("/")
    return any(part == ".." for part in parts)


def _safe_repo_path(root: Path, rel: str) -> Optional[Path]:
    """Resolve ``rel`` inside ``root`` while rejecting symlinks and escapes."""
    if _has_unsafe_path(rel):
        return None
    try:
        root_resolved = Path(root).resolve()
    except (OSError, ValueError):
        return None
    parts = [
        part
        for part in rel.replace("\\", "/").split("/")
        if part and part != "."
    ]
    if not parts:
        return None
    cursor = root_resolved
    for part in parts:
        cursor = cursor / part
        try:
            if cursor.is_symlink():
                return None
        except OSError:
            return None
    try:
        resolved = cursor.resolve()
        resolved.relative_to(root_resolved)
    except (OSError, ValueError):
        return None
    return resolved


def worktree_base(root: Path) -> Path:
    """Official per-repository base directory for isolated Meru worktrees."""
    root_resolved = Path(root).expanduser().resolve()
    digest = hashlib.sha1(str(root_resolved).encode("utf-8")).hexdigest()[:8]
    return (
        Path(tempfile.gettempdir())
        / "meru-worktrees"
        / f"{root_resolved.name}-{digest}"
    ).resolve()


def _synthetic_file_diff(root: Path, rel: str, *, max_bytes: int = 1_000_000) -> str:
    target = _safe_repo_path(root, rel)
    if target is None:
        return ""
    try:
        if not target.is_file() or target.stat().st_size > max_bytes:
            return ""
        data = target.read_bytes()
    except OSError:
        return ""
    if b"\x00" in data[:2048]:
        return f"Binary file {rel} changed"
    content = data.decode("utf-8", errors="replace")
    lines = content.splitlines()
    body = "\n".join("+" + line for line in lines)
    header = (
        f"diff --git a/{rel} b/{rel}\n"
        "new file mode 100644\n"
        "--- /dev/null\n"
        f"+++ b/{rel}\n"
        f"@@ -0,0 +1,{len(lines)} @@"
    )
    return header + ("\n" + body if body else "")


def git_review_diff(
    root: Path,
    *,
    max_chars: int = 120_000,
    exclude_prefixes: Sequence[str] = (".meru",),
) -> str:
    """Return tracked diff plus synthetic diffs for untracked text files."""
    chunks: list[str] = []
    if is_git_repo(root):
        try:
            result = _run_git(root, ["diff", "HEAD"], timeout=30)
            if result.returncode == 0 and result.stdout.strip():
                chunks.append(result.stdout.rstrip())
        except (OSError, subprocess.SubprocessError):
            pass
    for rel in git_untracked_files(root):
        if _is_excluded_path(rel, exclude_prefixes):
            continue
        chunk = _synthetic_file_diff(root, rel)
        if chunk:
            chunks.append(chunk)
    text = "\n".join(chunks)
    if len(text) > max_chars:
        return text[:max_chars] + "\n... [diff truncated by Meru]"
    return text


def git_review_stat(
    root: Path,
    *,
    exclude_prefixes: Sequence[str] = (".meru",),
) -> str:
    """Return ``git diff --stat HEAD`` with untracked text files included."""
    chunks: list[str] = []
    if is_git_repo(root):
        try:
            result = _run_git(root, ["diff", "--stat", "HEAD"], timeout=30)
            if result.returncode == 0 and result.stdout.strip():
                chunks.append(result.stdout.rstrip())
        except (OSError, subprocess.SubprocessError):
            pass
    lines: list[str] = []
    total_lines = 0
    for rel in git_untracked_files(root):
        if _is_excluded_path(rel, exclude_prefixes):
            continue
        target = _safe_repo_path(root, rel)
        if target is None:
            continue
        try:
            if not target.is_file() or target.stat().st_size > 1_000_000:
                continue
            data = target.read_bytes()
        except OSError:
            continue
        if b"\x00" in data[:2048]:
            lines.append(f" {rel} | Bin 0 -> {len(data)} bytes")
            continue
        count = len(data.decode("utf-8", errors="replace").splitlines())
        total_lines += count
        graph = "+" * min(max(count, 1), 40)
        lines.append(f" {rel} | {count} {graph}")
    if lines:
        chunks.append(
            "\n".join(
                [
                    *lines,
                    f" {len(lines)} file(s) changed (untracked), {total_lines} insertions(+)",
                ]
            )
        )
    return "\n".join(chunks).strip()


def build_diff_for_paths(
    root: Path,
    paths: Sequence[str],
    *,
    max_chars: int = 120_000,
) -> str:
    """Build a diff for explicit changed files (works outside Git too).

    Tracked files use ``git diff HEAD -- <path>``; untracked/plain files are
    rendered as new-file additions so policy line limits still see their size.
    """
    chunks: list[str] = []
    repo = is_git_repo(root)
    root_path = Path(root)
    for raw in paths or ():
        raw_text = str(raw)
        if _has_unsafe_path(raw_text):
            continue
        rel = raw_text.replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        rel = rel.strip("/")
        if not rel:
            continue
        safe_target = _safe_repo_path(root_path, rel)
        if safe_target is None:
            continue
        patch = ""
        if repo:
            try:
                result = _run_git(root, ["diff", "HEAD", "--", rel], timeout=20)
                if result.returncode == 0 and result.stdout.strip():
                    patch = result.stdout.rstrip()
            except (OSError, subprocess.SubprocessError):
                patch = ""
        if not patch:
            patch = _synthetic_file_diff(root_path, rel)
        if patch:
            chunks.append(patch)
    text = "\n".join(chunks)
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
