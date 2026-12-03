"""Configuration for the local orchestrator.

Configuration is read from ``<repo>/.meru/config.json`` and a small set of
environment variables.  Meru deliberately does not load ``.env`` files: those
commonly contain secrets and are outside the orchestrator's trust boundary.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from meru.core.exceptions import ConfigError


def _as_bool(value: str | bool | None, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _as_int(value: Any, default: int, minimum: int = 0) -> int:
    try:
        return max(minimum, int(value))
    except (TypeError, ValueError):
        return default


@dataclass
class MeruConfig:
    state_dir: str = ".meru"
    max_files: int = 500
    max_total_bytes: int = 512_000
    max_file_bytes: int = 100_000
    max_context_chars: int = 12_000
    max_prompt_chars: int = 24_000
    max_output_chars: int = 100_000
    agent_timeout_seconds: int = 900
    verification_timeout_seconds: int = 300
    max_retries: int = 2
    max_tasks: int = 5
    max_run_seconds: int = 3600
    default_agent: str = "auto"
    use_worktree: bool = True
    allow_agent_shell: bool = False
    verification_commands: list[list[str]] = field(default_factory=list)
    extra_exclude_patterns: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, root: Path) -> "MeruConfig":
        root = root.resolve()
        data: dict[str, Any] = {}
        config_file = root / ".meru" / "config.json"
        if config_file.is_file():
            try:
                loaded = json.loads(config_file.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError) as exc:
                raise ConfigError(f"Cannot read {config_file}: {exc}") from exc
            if not isinstance(loaded, dict):
                raise ConfigError(f"{config_file} must contain a JSON object")
            data = loaded

        allowed = {f.name for f in fields(cls)}
        data = {k: v for k, v in data.items() if k in allowed}

        # Environment overrides (never read .env).
        env = os.environ
        if "MERU_STATE_DIR" in env:
            data["state_dir"] = env["MERU_STATE_DIR"]
        if "MERU_AGENT" in env:
            data["default_agent"] = env["MERU_AGENT"]
        if "MERU_AGENT_TIMEOUT" in env:
            data["agent_timeout_seconds"] = _as_int(env["MERU_AGENT_TIMEOUT"], 900, 1)
        if "MERU_VERIFY_TIMEOUT" in env:
            data["verification_timeout_seconds"] = _as_int(env["MERU_VERIFY_TIMEOUT"], 300, 1)
        if "MERU_MAX_RETRIES" in env:
            data["max_retries"] = _as_int(env["MERU_MAX_RETRIES"], 2, 0)
        if "MERU_MAX_CONTEXT_CHARS" in env:
            data["max_context_chars"] = _as_int(env["MERU_MAX_CONTEXT_CHARS"], 12_000, 1_000)
        if "MERU_MAX_FILES" in env:
            data["max_files"] = _as_int(env["MERU_MAX_FILES"], 500, 1)
        if "MERU_USE_WORKTREE" in env:
            data["use_worktree"] = _as_bool(env["MERU_USE_WORKTREE"], True)
        if "MERU_ALLOW_AGENT_SHELL" in env:
            data["allow_agent_shell"] = _as_bool(env["MERU_ALLOW_AGENT_SHELL"], False)

        config = cls(**data)
        # A retry budget above two is not permitted by the POC safety policy.
        config.max_retries = min(_as_int(config.max_retries, 2, 0), 2)
        config.max_tasks = min(_as_int(config.max_tasks, 5, 1), 20)
        config.max_context_chars = max(1_000, _as_int(config.max_context_chars, 12_000, 1_000))
        config.max_output_chars = max(1_000, _as_int(config.max_output_chars, 100_000, 1_000))
        config.verification_commands = _normalise_commands(config.verification_commands)
        config.extra_exclude_patterns = [
            str(p) for p in (config.extra_exclude_patterns or []) if str(p).strip()
        ]
        return config

    def state_path(self, root: Path) -> Path:
        root = root.resolve()
        candidate = Path(self.state_dir)
        if not candidate.is_absolute():
            candidate = root / candidate
        candidate = candidate.expanduser().resolve()
        try:
            candidate.relative_to(root)
        except ValueError as exc:
            raise ConfigError(
                f"state_dir must stay inside the workspace: {candidate} is outside {root}"
            ) from exc
        return candidate

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalise_commands(commands: Any) -> list[list[str]]:
    if not commands:
        return []
    if not isinstance(commands, list):
        raise ConfigError("verification_commands must be a list of argument arrays")
    result: list[list[str]] = []
    for item in commands:
        if isinstance(item, str):
            raise ConfigError(
                "verification_commands entries must be arrays, e.g. "
                '[\"python\", \"-m\", \"pytest\", \"-q\"]; shell strings are not accepted'
            )
        if (
            not isinstance(item, list)
            or not item
            or not all(isinstance(part, str) and part for part in item)
        ):
            raise ConfigError("each verification command must be a non-empty array of strings")
        result.append(list(item))
    return result


def default_config_dict() -> dict[str, Any]:
    return {
        "_note": "Meru local orchestrator configuration. No secrets belong in this file.",
        **MeruConfig().to_dict(),
    }


def save_default_config(root: Path) -> tuple[Path, bool]:
    """Create .meru/config.json if absent. Returns (path, created)."""
    state = MeruConfig().state_path(root)
    state.mkdir(parents=True, exist_ok=True)
    path = state / "config.json"
    if path.exists():
        return path, False
    path.write_text(
        json.dumps(default_config_dict(), indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path, True
