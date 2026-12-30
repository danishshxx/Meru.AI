"""Build a redacted diff view for the latest (or selected) Meru run."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable, Optional

from meru.config import MeruConfig
from meru.core.exceptions import ConfigError, MeruError
from meru.core.redaction import SecretRedactor, redact_text
from meru.workspace.git_utils import (
    git_review_diff,
    git_review_stat,
    git_status_short,
    is_git_repo,
    worktree_base,
)

RUN_ID_RE = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")

_STATE_PREFIXES = (".meru",)


class RunPathError(MeruError):
    """Raised when a run path or metadata file escapes the state directory."""


def _redact_value(value: Any, redactor: SecretRedactor) -> Any:
    if isinstance(value, str):
        return redact_text(value, redactor)
    if isinstance(value, dict):
        return {
            redact_text(str(key), redactor): _redact_value(item, redactor)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_redact_value(item, redactor) for item in value]
    return value


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
    except ValueError:
        return False
    return True


def _filter_state_lines(text: str, prefixes: tuple[str, ...] = _STATE_PREFIXES) -> str:
    kept: list[str] = []
    for line in (text or "").splitlines():
        # status --short lines look like " M path" / "?? path"
        payload = line[3:].strip() if len(line) > 3 else line.strip()
        if " -> " in payload:
            payload = payload.split(" -> ", 1)[1]
        normalised = payload.replace("\\", "/").strip("/")
        if any(
            normalised == prefix or normalised.startswith(prefix + "/")
            for prefix in prefixes
        ):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _run_dir_stamp(path: Path) -> int:
    candidates = [
        path / "report.json",
        path / "flight_recorder.json",
        path,
    ]
    for candidate in candidates:
        try:
            if candidate.exists():
                return candidate.stat().st_mtime_ns
        except OSError:
            continue
    return 0


def resolve_state_runs_dir(config: MeruConfig, root: Path) -> Path:
    """Validate and return the canonical ``<state>/runs`` directory."""
    try:
        state_root = config.state_path(root).resolve()
    except (ConfigError, MeruError, OSError, ValueError) as exc:
        raise RunPathError(f"Invalid state directory: {exc}") from exc
    runs_candidate = state_root / "runs"
    try:
        if runs_candidate.is_symlink():
            raise RunPathError("state runs directory escapes the state directory.")
        runs_resolved = runs_candidate.resolve()
    except RunPathError:
        raise
    except (OSError, ValueError) as exc:
        raise RunPathError("state runs directory escapes the state directory.") from exc
    if runs_resolved == state_root or not _inside(runs_resolved, state_root):
        raise RunPathError("state runs directory escapes the state directory.")
    return runs_resolved


def validate_run_directory(
    root: Path,
    config: MeruConfig,
    run_id: str,
    *,
    require_exists: bool = True,
) -> Path:
    """Validate a run ID and resolve its directory inside ``<state>/runs``."""
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise RunPathError(
            "invalid run ID format (expected YYYYMMDD-HHMMSS-xxxxxx)."
        )
    runs_dir = resolve_state_runs_dir(config, root)
    candidate = runs_dir / run_id
    try:
        if candidate.is_symlink():
            raise RunPathError("run path escapes the state runs directory.")
        resolved = candidate.resolve()
    except RunPathError:
        raise
    except (OSError, ValueError) as exc:
        raise RunPathError("run path escapes the state runs directory.") from exc
    if resolved == runs_dir or not _inside(resolved, runs_dir):
        raise RunPathError("run path escapes the state runs directory.")
    if require_exists:
        try:
            exists = resolved.is_dir()
        except OSError:
            exists = False
        if not exists:
            raise RunPathError(f"run '{run_id}' not found in {runs_dir}")
    return resolved


def find_latest_run_dir(root: Path, config: MeruConfig) -> Path:
    """Return the newest valid run directory (numeric run-ID names only)."""
    runs_dir = resolve_state_runs_dir(config, root)
    try:
        is_dir = runs_dir.is_dir()
    except OSError:
        is_dir = False
    if not is_dir:
        raise RunPathError("No runs found. Run meru build first.")
    try:
        children = list(runs_dir.iterdir())
    except OSError as exc:
        raise RunPathError(f"Cannot list runs directory: {exc}") from exc
    directories: list[Path] = []
    for path in children:
        if not RUN_ID_RE.fullmatch(path.name):
            continue
        try:
            if path.is_symlink() or not path.is_dir():
                continue
        except OSError:
            continue
        directories.append(path)
    if not directories:
        raise RunPathError("No runs found. Run meru build first.")
    return max(directories, key=_run_dir_stamp)


def _error(
    run_id: str,
    message: str,
    redactor: Optional[SecretRedactor] = None,
) -> dict[str, Any]:
    payload = {
        "ok": False,
        "run_id": run_id,
        "message": message,
        "error": message,
        "available": False,
        "diff": "",
        "stat": "",
        "status": "",
    }
    return _redact_value(payload, redactor or SecretRedactor())


def _state_prefixes_for(
    config: MeruConfig, root_path: Path, workspace_root: Path
) -> tuple[str, ...]:
    try:
        state_path = config.state_path(root_path).resolve()
        relative = state_path.relative_to(workspace_root.resolve()).as_posix().strip("/")
        if relative and relative != ".":
            return (relative,)
    except (ConfigError, MeruError, OSError, ValueError):
        pass
    return _STATE_PREFIXES


def _allowed_worktree_bases(
    root_path: Path, allowed_worktree_roots: Optional[Iterable[Path]] = None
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
        return (worktree_base(root_path),)
    except (OSError, ValueError):
        return ()


def collect_run_diff(
    root: Path,
    *,
    run_id: Optional[str] = None,
    stat: bool = False,
    allowed_worktree_roots: Optional[Iterable[Path]] = None,
) -> dict[str, Any]:
    """Return a fully redacted diff payload for a run.

    The result always contains ``ok`` and ``message``.  On success it includes
    ``run_id``, ``workspace_root``, ``is_worktree``, ``diff``, ``stat`` and
    ``status`` strings, all redacted with :class:`SecretRedactor`.
    """
    redactor = SecretRedactor()
    root_path = Path(root).expanduser().resolve()
    try:
        config = MeruConfig.load(root_path)
    except (ConfigError, MeruError, OSError, ValueError) as exc:
        return _error(str(run_id or ""), str(exc), redactor)

    try:
        if run_id is not None:
            run_dir = validate_run_directory(root_path, config, run_id)
        else:
            found = find_latest_run_dir(root_path, config)
            run_dir = validate_run_directory(root_path, config, found.name)
            run_id = found.name
    except RunPathError as exc:
        return _error(str(run_id or ""), str(exc), redactor)

    report_path = run_dir / "report.json"
    report: dict[str, Any] = {}
    try:
        if report_path.is_symlink():
            return _error(
                str(run_id), "run metadata path escapes the run directory.", redactor
            )
        if report_path.exists():
            resolved_report = report_path.resolve()
            if resolved_report == run_dir or not _inside(resolved_report, run_dir.resolve()):
                return _error(
                    str(run_id), "run metadata path escapes the run directory.", redactor
                )
            if not resolved_report.is_file():
                return _error(
                    str(run_id), "run metadata path is not a regular file.", redactor
                )
            loaded = json.loads(resolved_report.read_text(encoding="utf-8-sig"))
            if isinstance(loaded, dict):
                report = loaded
    except (OSError, ValueError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return _error(str(run_id), f"Cannot read run metadata: {exc}", redactor)

    worktree = report.get("worktree") if isinstance(report.get("worktree"), dict) else {}
    if worktree:
        if "created" in worktree:
            is_worktree = bool(worktree.get("created"))
        else:
            is_worktree = bool(worktree.get("path"))
    else:
        is_worktree = False
    if is_worktree:
        workspace_text = str(worktree.get("path") or report.get("workspace_root") or "")
    else:
        workspace_text = str(report.get("workspace_root") or root_path)
    if not workspace_text:
        workspace_text = str(root_path)

    candidate_workspace = Path(workspace_text).expanduser()
    if not candidate_workspace.is_absolute():
        candidate_workspace = root_path / candidate_workspace
    try:
        workspace_root = candidate_workspace.resolve()
    except (OSError, ValueError):
        return _error(
            str(run_id), f"Invalid workspace path for run {run_id}.", redactor
        )

    allowed_bases = _allowed_worktree_bases(root_path, allowed_worktree_roots)
    allowed = workspace_root == root_path or any(
        workspace_root != base and _inside(workspace_root, base)
        for base in allowed_bases
    )
    if not allowed:
        return _error(
            str(run_id),
            f"Workspace path for run {run_id} is outside the allowed Meru worktree directory.",
            redactor,
        )

    try:
        workspace_is_dir = workspace_root.is_dir()
    except OSError:
        workspace_is_dir = False
    if is_worktree and not workspace_is_dir:
        return _error(
            str(run_id),
            f"Worktree for run {run_id} no longer exists: {workspace_root}",
            redactor,
        )
    if not workspace_is_dir:
        return _error(
            str(run_id),
            f"Run workspace no longer exists: {workspace_root}",
            redactor,
        )

    if not is_git_repo(workspace_root):
        payload = _error(
            str(run_id),
            f"Workspace is not a Git repository; cannot compute git diff for run {run_id}.",
            redactor,
        )
        payload.update(
            {
                "run_id": str(run_id),
                "workspace_root": str(workspace_root),
                "is_worktree": is_worktree,
            }
        )
        return _redact_value(payload, redactor)

    state_prefixes = _state_prefixes_for(config, root_path, workspace_root)
    status_text = _filter_state_lines(
        git_status_short(workspace_root), prefixes=state_prefixes
    )
    diff_text = git_review_diff(workspace_root, exclude_prefixes=state_prefixes)
    stat_text = git_review_stat(workspace_root, exclude_prefixes=state_prefixes)

    payload = {
        "ok": True,
        "run_id": str(run_id),
        "repo_root": str(root_path),
        "workspace_root": str(workspace_root),
        "is_worktree": is_worktree,
        "available": True,
        "message": "",
        "mode": "stat" if stat else "diff",
        "status": status_text,
        "diff": diff_text,
        "stat": stat_text,
        "files_changed": list(report.get("files_changed") or []),
    }
    return _redact_value(payload, redactor)
