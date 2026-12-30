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

_INT_FIELDS = {
    "max_files",
    "max_total_bytes",
    "max_file_bytes",
    "max_context_chars",
    "max_prompt_chars",
    "max_output_chars",
    "agent_timeout_seconds",
    "verification_timeout_seconds",
    "max_retries",
    "max_tasks",
    "max_run_seconds",
    "provider_cooldown_seconds",
}
_STR_FIELDS = {"state_dir", "default_agent"}
_BOOL_FIELDS = {"use_worktree", "allow_agent_shell", "allow_package_json_test_script"}


def _as_bool(value: Any, field_name: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized == "true":
            return True
        if normalized == "false":
            return False
    raise ConfigError(f"{field_name} must be a boolean (true or false), got {value!r}")


def _validate_int(value: Any, field_name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{field_name} must be an integer, got {value!r}")
    return value


def _env_int(env: os._Environ[str], name: str, minimum: int) -> int:
    try:
        value = int(env[name].strip())
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{name} must be an integer, got {env[name]!r}") from exc
    return max(minimum, value)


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
    provider_cooldown_seconds: int = 900
    default_agent: str = "auto"
    use_worktree: bool = True
    allow_agent_shell: bool = False
    verification_commands: list[list[str]] = field(default_factory=list)
    extra_exclude_patterns: list[str] = field(default_factory=list)
    allow_package_json_test_script: bool = False

    def __post_init__(self) -> None:
        for name in _BOOL_FIELDS:
            setattr(self, name, _as_bool(getattr(self, name), name))
        for name in _INT_FIELDS:
            setattr(self, name, _validate_int(getattr(self, name), name))
        for name in _STR_FIELDS:
            value = getattr(self, name)
            if not isinstance(value, str):
                raise ConfigError(f"{name} must be a string, got {value!r}")
        self.verification_commands = _normalise_commands(self.verification_commands)
        self.extra_exclude_patterns = _normalise_patterns(self.extra_exclude_patterns)

    @classmethod
    def load(cls, root: Path) -> "MeruConfig":
        root = root.resolve()
        data: dict[str, Any] = {}
        config_file = root / ".meru" / "config.json"
        if config_file.is_file():
            try:
                loaded = json.loads(config_file.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError, ValueError) as exc:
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
            data["agent_timeout_seconds"] = _env_int(env, "MERU_AGENT_TIMEOUT", 1)
        if "MERU_VERIFY_TIMEOUT" in env:
            data["verification_timeout_seconds"] = _env_int(env, "MERU_VERIFY_TIMEOUT", 1)
        if "MERU_MAX_RETRIES" in env:
            data["max_retries"] = _env_int(env, "MERU_MAX_RETRIES", 0)
        if "MERU_MAX_CONTEXT_CHARS" in env:
            data["max_context_chars"] = _env_int(env, "MERU_MAX_CONTEXT_CHARS", 1_000)
        if "MERU_MAX_FILES" in env:
            data["max_files"] = _env_int(env, "MERU_MAX_FILES", 1)
        if "MERU_PROVIDER_COOLDOWN" in env:
            data["provider_cooldown_seconds"] = _env_int(env, "MERU_PROVIDER_COOLDOWN", 0)
        if "MERU_USE_WORKTREE" in env:
            data["use_worktree"] = _as_bool(env["MERU_USE_WORKTREE"], "MERU_USE_WORKTREE")
        if "MERU_ALLOW_AGENT_SHELL" in env:
            data["allow_agent_shell"] = _as_bool(
                env["MERU_ALLOW_AGENT_SHELL"], "MERU_ALLOW_AGENT_SHELL"
            )

        # Validate and coerce every configured field before constructing the
        # dataclass so malformed JSON cannot survive as a truthy string.
        for name, value in list(data.items()):
            if name in _BOOL_FIELDS:
                data[name] = _as_bool(value, name)
            elif name in _INT_FIELDS:
                data[name] = _validate_int(value, name)
            elif name in _STR_FIELDS:
                if not isinstance(value, str):
                    raise ConfigError(f"{name} must be a string, got {value!r}")
            elif name == "verification_commands":
                data[name] = _normalise_commands(value)
            elif name == "extra_exclude_patterns":
                data[name] = _normalise_patterns(value)
            else:
                raise ConfigError(f"Unknown configuration field: {name}")

        config = cls(**data)
        # A retry budget above two is not permitted by the POC safety policy.
        config.max_retries = min(_as_int(config.max_retries, 2, 0), 2)
        config.max_tasks = min(_as_int(config.max_tasks, 5, 1), 20)
        config.max_context_chars = max(1_000, _as_int(config.max_context_chars, 12_000, 1_000))
        config.max_output_chars = max(1_000, _as_int(config.max_output_chars, 100_000, 1_000))
        config.provider_cooldown_seconds = max(
            0, _as_int(config.provider_cooldown_seconds, 900, 0)
        )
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


def _normalise_patterns(patterns: Any) -> list[str]:
    if not isinstance(patterns, list):
        raise ConfigError("extra_exclude_patterns must be a list of strings")
    result: list[str] = []
    for item in patterns:
        if not isinstance(item, str):
            raise ConfigError("extra_exclude_patterns entries must be strings")
        if item.strip():
            result.append(item)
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
