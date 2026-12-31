"""Safe worktree lifecycle helpers for ``meru apply`` and ``meru clean``.

All filesystem and Git operations are argument-array based (``shell=False``) and
pass through the same containment checks used by ``meru diff``.  Payloads are
fully redacted with :class:`SecretRedactor`.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from meru.config import MeruConfig
from meru.core.exceptions import ConfigError, MeruError
from meru.core.redaction import SecretRedactor, redact_text, redact_value
from meru.reporting.diff_view import (
    RUN_ID_RE,
    RunPathError,
    _filter_state_lines,
    _state_prefixes_for,
    find_latest_run_dir,
    validate_run_directory,
)
from meru.workspace.git_utils import _run_git, has_commits, is_git_repo, worktree_base

_BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:/[A-Za-z0-9._-]+)*$")
_PROTECTED_BRANCHES = {"main", "master", "head"}
_CONFIRM_REQUIRED = "Confirmation required. Re-run with --yes."

ConfirmCallback = Callable[[str], bool]


class WorktreeLifecycleError(MeruError):
    """Raised when a worktree operation is refused by a safety check."""


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def _strictly_inside(child: Path, parent: Path) -> bool:
    child = Path(child).expanduser().resolve()
    parent = Path(parent).expanduser().resolve()
    return child != parent and _inside(child, parent)


def _allowed_worktree_bases(
    root: Path, allowed_worktree_roots: Optional[Iterable[Path]] = None
) -> tuple[Path, ...]:
    if allowed_worktree_roots is not None:
        bases: list[Path] = []
        for item in allowed_worktree_roots:
            try:
                bases.append(Path(item).expanduser().resolve())
            except (OSError, ValueError):
                continue
        return tuple(bases)
    try:
        return (worktree_base(root),)
    except (OSError, ValueError):
        return ()


def _path_within_allowed_bases(
    path: Path,
    root: Path,
    allowed_worktree_roots: Optional[Iterable[Path]] = None,
) -> tuple[bool, str]:
    try:
        candidate = Path(path).expanduser()
        root_path = root.resolve()
        if not candidate.is_absolute():
            candidate = root_path / candidate
        if candidate.is_symlink():
            return False, "Worktree path is a symbolic link."
        resolved = candidate.resolve()
    except (OSError, ValueError):
        return False, "Invalid worktree path."
    bases = _allowed_worktree_bases(root_path, allowed_worktree_roots)
    for base in bases:
        if resolved != base and _inside(resolved, base):
            return True, ""
    return False, "Worktree path is outside the allowed Meru worktree directory."


def _error_payload(
    base: dict[str, Any],
    message: str,
    redactor: Optional[SecretRedactor] = None,
) -> dict[str, Any]:
    payload = dict(base)
    payload["ok"] = False
    payload["message"] = message
    payload["error"] = message
    return redact_value(payload, redactor or SecretRedactor())


def _run_id_or_latest(
    root: Path,
    config: MeruConfig,
    run_id: Optional[str],
) -> str:
    if run_id is not None:
        validate_run_directory(root, config, run_id)
        return run_id
    found = find_latest_run_dir(root, config)
    validated = validate_run_directory(root, config, found.name)
    return validated.name


def _load_report(
    run_dir: Path,
    run_id: str,
) -> tuple[Optional[dict[str, Any]], str]:
    report_path = run_dir / "report.json"
    try:
        if report_path.is_symlink():
            return None, "run metadata path escapes the run directory."
        if not report_path.exists():
            return None, f"Run metadata report.json not found for run {run_id}."
        resolved = report_path.resolve()
        if resolved == run_dir.resolve() or not _inside(resolved, run_dir.resolve()):
            return None, "run metadata path escapes the run directory."
        if not resolved.is_file():
            return None, "run metadata path is not a regular file."
        loaded = json.loads(resolved.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"Cannot read run metadata: {exc}"
    if not isinstance(loaded, dict):
        return None, "Run metadata report.json must contain a JSON object."
    return loaded, ""


def _worktree_metadata(report: dict[str, Any]) -> tuple[bool, str, str]:
    worktree = report.get("worktree")
    if not isinstance(worktree, dict):
        return False, "", ""
    created = worktree.get("created")
    if created is not True:
        return False, "", ""
    path = worktree.get("path")
    branch = worktree.get("branch")
    return True, str(path) if isinstance(path, str) else "", (
        str(branch) if isinstance(branch, str) else ""
    )


def validate_branch_name(branch: str) -> str:
    """Validate a report branch name against unsafe Git merge inputs."""
    if not isinstance(branch, str):
        raise WorktreeLifecycleError("Worktree branch name is missing.")
    if branch != branch.strip():
        raise WorktreeLifecycleError(
            "Worktree branch name must not have leading or trailing whitespace."
        )
    if any(ord(char) < 32 or ord(char) == 127 for char in branch):
        raise WorktreeLifecycleError(
            "Worktree branch name must not contain control characters."
        )
    text = branch
    if not text or len(text) > 200:
        raise WorktreeLifecycleError("Worktree branch name is invalid.")
    if text.startswith("-") or ".." in text or "@{" in text:
        raise WorktreeLifecycleError(f"Unsafe worktree branch name: {text!r}")
    if not _BRANCH_RE.fullmatch(text):
        raise WorktreeLifecycleError(f"Unsafe worktree branch name: {text!r}")
    for part in text.split("/"):
        if not part or part in {".", ".."} or part.startswith("-") or part.startswith("."):
            raise WorktreeLifecycleError(f"Unsafe worktree branch name: {text!r}")
        if part.endswith(".lock") or part.endswith("."):
            raise WorktreeLifecycleError(f"Unsafe worktree branch name: {text!r}")
    if text.lower() in _PROTECTED_BRANCHES:
        raise WorktreeLifecycleError(f"Refusing to operate on protected branch: {text}")
    return text


def _current_branch(root: Path) -> str:
    try:
        result = _run_git(root, ["symbolic-ref", "-q", "--short", "HEAD"], timeout=10)
    except (OSError, Exception):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def _is_meru_branch(branch: str) -> bool:
    return branch.startswith("meru/")


def _git_status_entries(path: Path) -> list[str]:
    try:
        result = _run_git(
            path,
            ["status", "--porcelain=v1", "--untracked-files=all"],
            timeout=20,
        )
    except (OSError, Exception) as exc:
        raise WorktreeLifecycleError(f"Git status failed: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "git status failed").strip()
        raise WorktreeLifecycleError(f"Git status failed: {detail[:500]}")
    return [line for line in result.stdout.splitlines() if line.strip()]


def _filtered_status(path: Path, prefixes: tuple[str, ...]) -> list[str]:
    entries = _git_status_entries(path)
    text = "\n".join(entries)
    filtered = _filter_state_lines(text, prefixes=prefixes)
    return [line for line in filtered.splitlines() if line.strip()]


def _status_prefixes(root: Path, config: MeruConfig, workspace: Path) -> tuple[str, ...]:
    return _state_prefixes_for(config, root, workspace)


def list_registered_worktrees(root: Path) -> list[dict[str, str]]:
    """Parse ``git worktree list --porcelain`` into path/head/branch records."""
    try:
        result = _run_git(root, ["worktree", "list", "--porcelain"], timeout=20)
    except (OSError, Exception) as exc:
        raise WorktreeLifecycleError(f"Cannot list Git worktrees: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "git worktree list failed").strip()
        raise WorktreeLifecycleError(f"Cannot list Git worktrees: {detail[:500]}")
    records: list[dict[str, str]] = []
    current: dict[str, str] = {}

    def flush() -> None:
        nonlocal current
        if current.get("path"):
            records.append(current)
        current = {}

    for line in result.stdout.splitlines():
        if not line.strip():
            flush()
            continue
        if line.startswith("worktree "):
            if current.get("path"):
                flush()
            current["path"] = line[len("worktree ") :].strip()
            current.setdefault("branch", "")
            current.setdefault("head", "")
        elif line.startswith("HEAD "):
            current["head"] = line[len("HEAD ") :].strip()
        elif line.startswith("branch "):
            ref = line[len("branch ") :].strip()
            if ref.startswith("refs/heads/"):
                current["branch"] = ref[len("refs/heads/") :]
            else:
                current["branch"] = ref
        elif line == "detached":
            current.setdefault("branch", "")
    flush()
    return records


def _normalised_path(value: str) -> Optional[Path]:
    try:
        return Path(value).expanduser().resolve()
    except (OSError, ValueError):
        return None


def _worktree_registered(root: Path, path: Path) -> bool:
    target = _normalised_path(str(path))
    if target is None:
        return False
    for record in list_registered_worktrees(root):
        if _normalised_path(record.get("path", "")) == target:
            return True
    return False


def _check_worktree_branch(worktree_path: Path, branch: str) -> tuple[bool, str]:
    try:
        result = _run_git(worktree_path, ["rev-parse", "--abbrev-ref", "HEAD"], timeout=15)
    except (OSError, Exception) as exc:
        return False, f"Cannot inspect worktree branch: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "git rev-parse failed").strip()
        return False, f"Cannot inspect worktree branch: {detail[:500]}"
    current = result.stdout.strip()
    if current != branch:
        return (
            False,
            f"Worktree at {worktree_path} is on branch '{current}', not the recorded branch '{branch}'.",
        )
    return True, ""


def _ahead_count(root: Path, branch: str) -> tuple[int, str]:
    try:
        result = _run_git(root, ["rev-list", "--count", f"HEAD..{branch}"], timeout=20)
    except (OSError, Exception) as exc:
        return 0, f"Cannot inspect worktree branch: {exc}"
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "git rev-list failed").strip()
        return 0, detail[:500]
    try:
        return int(result.stdout.strip() or "0"), ""
    except ValueError:
        return 0, "Invalid git rev-list count."


def _identity_config_args(repo_path: Path) -> list[str]:
    """Return transient ``git -c`` identity fallbacks when the user has none."""
    args: list[str] = []
    for key, fallback in (("user.name", "Meru"), ("user.email", "meru@localhost")):
        value = ""
        try:
            result = _run_git(repo_path, ["config", "--get", key], timeout=10)
            if result.returncode == 0:
                value = result.stdout.strip()
        except (OSError, Exception):
            value = ""
        if not value:
            args.extend(["-c", f"{key}={fallback}"])
    return args


def _snapshot_worktree(
    worktree_path: Path,
    run_id: str,
    branch: str,
    prefixes: tuple[str, ...],
) -> tuple[bool, bool, str]:
    """Auto-commit uncommitted worktree changes on the worktree branch only."""
    dirty = _filtered_status(worktree_path, prefixes)
    if not dirty:
        return True, False, ""
    try:
        add = _run_git(worktree_path, ["add", "-A"], timeout=60)
    except (OSError, Exception) as exc:
        return False, False, f"git add failed in worktree: {exc}"
    if add.returncode != 0:
        detail = (add.stderr or add.stdout or "git add failed").strip()
        return False, False, f"git add failed in worktree: {detail[:500]}"
    try:
        commit = _run_git(
            worktree_path,
            [
                *_identity_config_args(worktree_path),
                "commit",
                "-m",
                f"meru: snapshot worktree changes for run {run_id} ({branch})",
            ],
            timeout=120,
        )
    except (OSError, Exception) as exc:
        return False, False, f"git commit failed in worktree: {exc}"
    if commit.returncode != 0:
        detail = (commit.stderr or commit.stdout or "git commit failed").strip()
        if "nothing to commit" in detail.lower():
            return True, False, ""
        return False, False, f"git commit failed in worktree: {detail[:500]}"
    return True, True, ""


def _remove_worktree(root: Path, path: Path) -> tuple[bool, str]:
    try:
        result = _run_git(
            root, ["worktree", "remove", "--force", "--", str(path)], timeout=120
        )
    except (OSError, Exception) as exc:
        return False, f"git worktree remove failed: {exc}"
    output = (result.stdout + result.stderr).strip()
    return result.returncode == 0, output


def _delete_branch(root: Path, branch: str) -> tuple[bool, str]:
    try:
        branch = validate_branch_name(branch)
    except WorktreeLifecycleError as exc:
        return False, str(exc)
    if not _is_meru_branch(branch):
        return False, "Refusing to delete non-Meru branch."
    protected = _PROTECTED_BRANCHES | {_current_branch(root).lower()}
    if branch.lower() in protected:
        return False, "Refusing to delete protected or active branch."
    try:
        result = _run_git(root, ["branch", "-D", "--", branch], timeout=120)
    except (OSError, Exception) as exc:
        return False, f"git branch -D failed: {exc}"
    output = (result.stdout + result.stderr).strip()
    return result.returncode == 0, output


def _branch_checked_out_elsewhere(root: Path, branch: str, skip_path: Optional[Path]) -> bool:
    skip = _normalised_path(str(skip_path)) if skip_path is not None else None
    for record in list_registered_worktrees(root):
        if record.get("branch") != branch:
            continue
        record_path = _normalised_path(record.get("path", ""))
        if skip is not None and record_path == skip:
            continue
        return True
    return False


def _confirm_gate(
    yes: bool,
    confirm: Optional[ConfirmCallback],
    prompt: str,
) -> tuple[bool, str]:
    if yes:
        return True, ""
    if confirm is not None:
        try:
            accepted = bool(confirm(prompt))
        except Exception:
            accepted = False
        if not accepted:
            return False, "Aborted by user."
        return True, ""
    if sys.stdin.isatty():
        try:
            answer = input(f"{prompt}\nType 'yes' to continue: ").strip().lower()
        except EOFError:
            return False, "Aborted by user."
        if answer == "yes":
            return True, ""
        return False, "Aborted by user."
    return False, _CONFIRM_REQUIRED


def _base_apply_payload(run_id: Optional[str]) -> dict[str, Any]:
    return {
        "ok": False,
        "command": "apply",
        "run_id": str(run_id or ""),
        "branch": "",
        "worktree_path": "",
        "merged": False,
        "committed": False,
        "worktree_removed": False,
        "worktree_kept": False,
        "removed": False,
        "branch_deleted": False,
        "message": "",
        "error": "",
    }


def apply_run_worktree(
    root: Path,
    *,
    run_id: Optional[str] = None,
    yes: bool = False,
    keep_worktree: bool = False,
    allowed_worktree_roots: Optional[Iterable[Path]] = None,
    confirm: Optional[ConfirmCallback] = None,
    redactor: Optional[SecretRedactor] = None,
) -> dict[str, Any]:
    """Merge a completed run's worktree into the current branch safely."""
    redactor = redactor or SecretRedactor()
    base = _base_apply_payload(run_id)
    root_path = Path(root).expanduser().resolve()
    try:
        config = MeruConfig.load(root_path)
    except (ConfigError, MeruError, OSError, ValueError) as exc:
        return _error_payload(base, str(exc), redactor)

    try:
        actual_run_id = _run_id_or_latest(root_path, config, run_id)
    except RunPathError as exc:
        return _error_payload(base, str(exc), redactor)
    base["run_id"] = actual_run_id
    try:
        run_dir = validate_run_directory(root_path, config, actual_run_id)
    except RunPathError as exc:
        return _error_payload(base, str(exc), redactor)

    report, error = _load_report(run_dir, actual_run_id)
    if report is None:
        return _error_payload(base, error, redactor)
    created, raw_path, raw_branch = _worktree_metadata(report)
    base["worktree_path"] = raw_path
    base["branch"] = raw_branch
    if not created:
        return _error_payload(
            base,
            f"Run {actual_run_id} is not a worktree run; nothing to apply.",
            redactor,
        )
    if not raw_path:
        return _error_payload(base, "Run metadata has no worktree path.", redactor)
    try:
        branch = validate_branch_name(raw_branch)
    except WorktreeLifecycleError as exc:
        return _error_payload(base, str(exc), redactor)
    base["branch"] = branch

    if not is_git_repo(root_path) or not has_commits(root_path):
        return _error_payload(
            base, "Main repository is not a Git repository with a commit.", redactor
        )
    current_branch = _current_branch(root_path)
    if current_branch.strip().lower() in {"", "head"}:
        return _error_payload(
            base,
            "Main repository is in detached HEAD state. Checkout a branch "
            "(for example: git checkout <branch>) before running `meru apply`.",
            redactor,
        )
    if branch == current_branch:
        return _error_payload(
            base,
            f"Worktree branch '{branch}' is the current main-repository branch.",
            redactor,
        )

    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        candidate = root_path / candidate
    allowed, reason = _path_within_allowed_bases(
        candidate, root_path, allowed_worktree_roots
    )
    if not allowed:
        return _error_payload(base, reason, redactor)
    try:
        if candidate.is_symlink():
            return _error_payload(base, "Worktree path is a symbolic link.", redactor)
        resolved_worktree = candidate.resolve()
    except (OSError, ValueError):
        return _error_payload(base, "Invalid worktree path.", redactor)
    base["worktree_path"] = str(resolved_worktree)
    try:
        exists = resolved_worktree.is_dir()
    except OSError:
        exists = False
    if not exists:
        return _error_payload(
            base,
            f"Worktree for run {actual_run_id} no longer exists: {resolved_worktree}",
            redactor,
        )
    try:
        registered = _worktree_registered(root_path, resolved_worktree)
    except WorktreeLifecycleError as exc:
        return _error_payload(base, str(exc), redactor)
    if not registered:
        return _error_payload(
            base,
            f"Path is not a registered Git worktree of this repository: {resolved_worktree}",
            redactor,
        )
    branch_ok, branch_error = _check_worktree_branch(resolved_worktree, branch)
    if not branch_ok:
        return _error_payload(base, branch_error, redactor)

    main_prefixes = _status_prefixes(root_path, config, root_path)
    try:
        main_dirty = _filtered_status(root_path, main_prefixes)
    except WorktreeLifecycleError as exc:
        return _error_payload(base, str(exc), redactor)
    if main_dirty:
        return _error_payload(
            base,
            "Main repository has uncommitted changes. Commit or stash them before running "
            "`meru apply`.",
            redactor,
        )

    worktree_prefixes = _status_prefixes(root_path, config, resolved_worktree)
    try:
        worktree_dirty = _filtered_status(resolved_worktree, worktree_prefixes)
    except WorktreeLifecycleError as exc:
        return _error_payload(base, str(exc), redactor)

    ahead_before, ahead_error = _ahead_count(root_path, branch)
    if ahead_error and not worktree_dirty:
        return _error_payload(base, ahead_error, redactor)
    if not worktree_dirty and ahead_before == 0:
        return _error_payload(
            base,
            f"Worktree branch '{branch}' has no changes to apply.",
            redactor,
        )

    prompt = redact_text(
        f"Merge worktree branch '{branch}' from {resolved_worktree} "
        f"into '{current_branch}'?",
        redactor,
    )
    accepted, cancel_reason = _confirm_gate(yes, confirm, prompt)
    if not accepted:
        return _error_payload(base, cancel_reason, redactor)

    committed = False
    if worktree_dirty:
        ok, committed, snapshot_error = _snapshot_worktree(
            resolved_worktree, actual_run_id, branch, worktree_prefixes
        )
        if not ok:
            return _error_payload(base, snapshot_error, redactor)

    ahead, ahead_error = _ahead_count(root_path, branch)
    if ahead_error:
        return _error_payload(base, ahead_error, redactor)
    if ahead <= 0:
        return _error_payload(
            base,
            f"Worktree branch '{branch}' has no changes to apply.",
            redactor,
        )

    try:
        merge = _run_git(
            root_path,
            [
                *_identity_config_args(root_path),
                "merge",
                "--no-ff",
                "--no-edit",
                "-m",
                f"Merge Meru run {actual_run_id} (branch {branch})",
                "--",
                branch,
            ],
            timeout=120,
        )
    except (OSError, Exception) as exc:
        return _error_payload(base, f"git merge failed: {exc}", redactor)

    payload = dict(base)
    payload["committed"] = committed
    if merge.returncode != 0:
        detail = (merge.stdout + merge.stderr).strip()
        aborted = False
        try:
            in_merge = _run_git(
                root_path, ["rev-parse", "--verify", "-q", "MERGE_HEAD"], timeout=10
            )
            if in_merge.returncode == 0:
                abort = _run_git(root_path, ["merge", "--abort"], timeout=60)
                aborted = abort.returncode == 0
        except (OSError, Exception):
            aborted = False
        message = (
            "Merge conflict detected; git merge --abort restored the main repository."
            if aborted
            else f"git merge failed: {detail[:1000]}"
        )
        payload["aborted_merge"] = aborted
        payload["merge_output"] = detail[:2000]
        return _error_payload(payload, message, redactor)

    payload["ok"] = True
    payload["merged"] = True
    removed_worktree = False
    branch_deleted = False
    cleanup_notes: list[str] = []
    if keep_worktree:
        payload["worktree_kept"] = True
        payload["worktree_removed"] = False
        payload["removed"] = False
        cleanup_notes.append("Worktree and branch kept (--keep-worktree).")
    else:
        allowed_remove, remove_reason = _path_within_allowed_bases(
            resolved_worktree, root_path, allowed_worktree_roots
        )
        if not allowed_remove:
            cleanup_notes.append(f"Worktree not removed: {remove_reason}")
        else:
            removed, output = _remove_worktree(root_path, resolved_worktree)
            removed_worktree = removed
            if not removed:
                cleanup_notes.append(f"Could not remove worktree: {output[:500]}")
            if _is_meru_branch(branch) and not _branch_checked_out_elsewhere(
                root_path, branch, skip_path=resolved_worktree
            ):
                deleted, delete_output = _delete_branch(root_path, branch)
                branch_deleted = deleted
                if not deleted:
                    cleanup_notes.append(f"Branch not deleted: {delete_output[:500]}")
            elif not _is_meru_branch(branch):
                cleanup_notes.append(
                    f"Branch '{branch}' is not a Meru worktree branch; branch kept."
                )
        payload["worktree_removed"] = removed_worktree
        payload["removed"] = removed_worktree
        payload["branch_deleted"] = branch_deleted
        payload["worktree_kept"] = not removed_worktree
    message = f"Merged '{branch}' into '{current_branch}'."
    if not keep_worktree:
        message += " Worktree removed." if removed_worktree else " Worktree kept."
    if cleanup_notes:
        message += " " + " ".join(cleanup_notes)
    payload["message"] = message
    payload["error"] = ""
    return redact_value(payload, redactor)


def _base_clean_payload(mode: str, run_id: Optional[str], dry_run: bool) -> dict[str, Any]:
    return {
        "ok": False,
        "command": "clean",
        "mode": mode,
        "run_id": str(run_id or ""),
        "dry_run": bool(dry_run),
        "targets": [],
        "removed": [],
        "removed_count": 0,
        "branch_deleted": [],
        "message": "",
        "error": "",
    }


def _clean_target(
    root: Path,
    config: MeruConfig,
    worktree_path: Path,
    branch: str,
    *,
    dry_run: bool,
    allow_branch_delete: bool,
) -> tuple[dict[str, Any], str]:
    target: dict[str, Any] = {
        "path": str(worktree_path),
        "branch": branch,
        "removed": False,
        "branch_deleted": False,
        "error": "",
    }
    if dry_run:
        target["removed"] = False
        return target, ""
    try:
        exists = worktree_path.is_dir()
    except OSError:
        exists = False
    if exists:
        removed, output = _remove_worktree(root, worktree_path)
    else:
        removed, output = True, "Worktree path already absent."
    target["removed"] = removed
    if not removed:
        target["error"] = output[:500]
        return target, target["error"]
    if allow_branch_delete and _is_meru_branch(branch):
        try:
            branch = validate_branch_name(branch)
        except WorktreeLifecycleError as exc:
            target["error"] = str(exc)
            return target, target["error"]
        if branch.lower() in _PROTECTED_BRANCHES or branch.lower() == _current_branch(root).lower():
            target["error"] = "Branch is protected or active; not deleted."
            return target, target["error"]
        if _branch_checked_out_elsewhere(root, branch, skip_path=worktree_path):
            target["error"] = "Branch is checked out in another worktree; not deleted."
            return target, target["error"]
        deleted, delete_output = _delete_branch(root, branch)
        target["branch_deleted"] = deleted
        if not deleted:
            target["error"] = delete_output[:500]
            return target, target["error"]
    return target, ""


def clean_worktrees(
    root: Path,
    *,
    run_id: Optional[str] = None,
    all_worktrees: bool = False,
    dry_run: bool = False,
    yes: bool = False,
    allowed_worktree_roots: Optional[Iterable[Path]] = None,
    confirm: Optional[ConfirmCallback] = None,
    redactor: Optional[SecretRedactor] = None,
) -> dict[str, Any]:
    """Remove a single run worktree or all official Meru worktrees."""
    redactor = redactor or SecretRedactor()
    mode = "all" if all_worktrees else "run"
    base = _base_clean_payload(mode, run_id, dry_run)
    root_path = Path(root).expanduser().resolve()
    if all_worktrees and run_id is not None:
        return _error_payload(
            base, "Use either --run or --all, not both.", redactor
        )
    try:
        config = MeruConfig.load(root_path)
    except (ConfigError, MeruError, OSError, ValueError) as exc:
        return _error_payload(base, str(exc), redactor)
    if not is_git_repo(root_path):
        return _error_payload(base, "Workspace is not a Git repository.", redactor)

    targets: list[dict[str, Any]] = []
    if all_worktrees:
        try:
            records = list_registered_worktrees(root_path)
        except WorktreeLifecycleError as exc:
            return _error_payload(base, str(exc), redactor)
        for record in records:
            raw_path = record.get("path", "")
            try:
                candidate = Path(raw_path).expanduser()
                if not candidate.is_absolute():
                    candidate = root_path / candidate
                resolved = candidate.resolve()
            except (OSError, ValueError):
                continue
            if candidate.is_symlink():
                continue
            allowed, _reason = _path_within_allowed_bases(
                candidate, root_path, allowed_worktree_roots
            )
            if not allowed:
                continue
            if allowed_worktree_roots is None and not _strictly_inside(
                resolved, worktree_base(root_path)
            ):
                continue
            branch = str(record.get("branch", "") or "").strip()
            if branch:
                try:
                    branch = validate_branch_name(branch)
                except WorktreeLifecycleError:
                    continue
            targets.append(
                {
                    "path": str(resolved),
                    "branch": branch,
                    "removed": False,
                    "branch_deleted": False,
                    "error": "",
                }
            )
    else:
        try:
            actual_run_id = _run_id_or_latest(root_path, config, run_id)
        except RunPathError as exc:
            return _error_payload(base, str(exc), redactor)
        base["run_id"] = actual_run_id
        try:
            run_dir = validate_run_directory(root_path, config, actual_run_id)
        except RunPathError as exc:
            return _error_payload(base, str(exc), redactor)
        report, error = _load_report(run_dir, actual_run_id)
        if report is None:
            return _error_payload(base, error, redactor)
        created, raw_path, raw_branch = _worktree_metadata(report)
        if not created or not raw_path:
            return _error_payload(
                base,
                f"Run {actual_run_id} is not a worktree run; nothing to clean.",
                redactor,
            )
        try:
            branch = validate_branch_name(raw_branch)
        except WorktreeLifecycleError as exc:
            return _error_payload(base, str(exc), redactor)
        candidate = Path(raw_path).expanduser()
        if not candidate.is_absolute():
            candidate = root_path / candidate
        allowed, reason = _path_within_allowed_bases(
            candidate, root_path, allowed_worktree_roots
        )
        if not allowed:
            return _error_payload(base, reason, redactor)
        try:
            if candidate.is_symlink():
                return _error_payload(base, "Worktree path is a symbolic link.", redactor)
            resolved = candidate.resolve()
        except (OSError, ValueError):
            return _error_payload(base, "Invalid worktree path.", redactor)
        if not _strictly_inside(resolved, worktree_base(root_path)) and allowed_worktree_roots is None:
            return _error_payload(
                base,
                "Worktree path is outside the allowed Meru worktree directory.",
                redactor,
            )
        try:
            registered = _worktree_registered(root_path, resolved)
        except WorktreeLifecycleError as exc:
            return _error_payload(base, str(exc), redactor)
        if not registered:
            return _error_payload(
                base,
                f"Path is not a registered Git worktree of this repository: {resolved}",
                redactor,
            )
        branch_ok, branch_error = _check_worktree_branch(resolved, branch)
        if not branch_ok:
            return _error_payload(base, branch_error, redactor)
        targets.append(
            {
                "path": str(resolved),
                "branch": branch,
                "removed": False,
                "branch_deleted": False,
                "error": "",
            }
        )

    if dry_run:
        base["ok"] = True
        base["targets"] = redact_value(targets, redactor)
        base["message"] = (
            "Dry run: no worktrees were removed."
            if targets
            else "No Meru worktrees found to clean."
        )
        return redact_value(base, redactor)

    if not targets:
        base["ok"] = True
        base["targets"] = []
        base["message"] = "No Meru worktrees found to clean."
        return redact_value(base, redactor)

    prompt_lines = [f"Remove {len(targets)} Meru worktree(s)?"]
    for target in targets:
        prompt_lines.append(f"- {target['path']} ({target['branch'] or 'detached'})")
    accepted, cancel_reason = _confirm_gate(
        yes, confirm, redact_text("\n".join(prompt_lines), redactor)
    )
    if not accepted:
        base["targets"] = redact_value(targets, redactor)
        return _error_payload(base, cancel_reason, redactor)

    removed_records: list[dict[str, Any]] = []
    branch_deleted: list[str] = []
    errors: list[str] = []
    for target in targets:
        result, err = _clean_target(
            root_path,
            config,
            Path(target["path"]),
            target.get("branch", ""),
            dry_run=False,
            allow_branch_delete=True,
        )
        removed_records.append(result)
        if result.get("removed"):
            pass
        if result.get("branch_deleted"):
            branch_deleted.append(str(result.get("branch", "")))
        if err:
            errors.append(f"{target['path']}: {err}")
    base["targets"] = redact_value(removed_records, redactor)
    base["removed"] = redact_value(
        [item for item in removed_records if item.get("removed")], redactor
    )
    base["removed_count"] = len(base["removed"])
    base["branch_deleted"] = redact_value(branch_deleted, redactor)
    if errors:
        base["error"] = "; ".join(errors)
        base["message"] = f"Cleaned {base['removed_count']} of {len(targets)} worktree(s)."
        return redact_value(base, redactor)
    base["ok"] = True
    base["message"] = f"Removed {base['removed_count']} Meru worktree(s)."
    return redact_value(base, redactor)


def format_cooldown_label(seconds: float) -> str:
    """Format remaining cooldown seconds as ``Xm Ys``."""
    try:
        total = max(0, int(seconds))
    except (TypeError, ValueError, OverflowError):
        total = 0
    minutes, remainder = divmod(total, 60)
    return f"{minutes}m {remainder}s"


__all__ = [
    "WorktreeLifecycleError",
    "apply_run_worktree",
    "clean_worktrees",
    "format_cooldown_label",
    "list_registered_worktrees",
    "validate_branch_name",
]
