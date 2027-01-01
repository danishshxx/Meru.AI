"""Configuration for the local orchestrator.

Configuration is read from ``<repo>/.meru/config.json`` and a small set of
environment variables.  Meru deliberately does not load ``.env`` files: those
commonly contain secrets and are outside the orchestrator's trust boundary.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Optional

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
_AGENT_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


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
    disabled_agents: list[str] = field(default_factory=list)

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
        self.disabled_agents = _normalise_disabled_agents(self.disabled_agents)

    @classmethod
    def load(cls, root: Path) -> "MeruConfig":
        root = Path(root).expanduser().resolve()
        data: dict[str, Any] = {}
        state = _safe_dot_meru(root)
        config_file = state / "config.json"
        data = _read_config_object(config_file)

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
            elif name == "disabled_agents":
                data[name] = _normalise_disabled_agents(value)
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
        root = Path(root).expanduser().resolve()
        candidate = Path(self.state_dir).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        lexical = Path(os.path.abspath(str(candidate)))
        try:
            lexical.relative_to(root)
        except ValueError as exc:
            raise ConfigError(
                f"state_dir must stay inside the workspace: {lexical} is outside {root}"
            ) from exc
        current = lexical
        while True:
            try:
                if current.is_symlink():
                    raise ConfigError(
                        f"Refusing to use symlinked state directory: {current}"
                    )
            except OSError as exc:
                raise ConfigError(f"Cannot inspect state directory {current}: {exc}") from exc
            if current == root or current.parent == current:
                break
            current = current.parent
        try:
            resolved = lexical.resolve()
        except (OSError, ValueError) as exc:
            raise ConfigError(f"Invalid state_dir path: {lexical}") from exc
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise ConfigError(
                f"state_dir must stay inside the workspace: {resolved} is outside {root}"
            ) from exc
        if os.path.normcase(str(resolved)) != os.path.normcase(str(lexical)):
            raise ConfigError(
                f"Refusing to use symlinked state directory: {lexical}"
            )
        return resolved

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


def _normalise_disabled_agents(agents: Any) -> list[str]:
    if not isinstance(agents, list):
        raise ConfigError("disabled_agents must be a list of agent names")
    result: list[str] = []
    for item in agents:
        if not isinstance(item, str):
            raise ConfigError("disabled_agents entries must be strings")
        name = item.strip().lower()
        if not name:
            raise ConfigError("disabled_agents entries must be non-empty strings")
        if not _AGENT_NAME_RE.fullmatch(name):
            raise ConfigError(f"disabled_agents entry is not a valid agent name: {item!r}")
        if name not in result:
            result.append(name)
    return result


def _safe_dot_meru(root: Path) -> Path:
    """Return ``<root>/.meru`` and reject symlinked/escaping state paths."""
    root_path = Path(root).expanduser().resolve()
    state = root_path / ".meru"
    try:
        if state.is_symlink():
            raise ConfigError("Refusing to use symlinked .meru directory.")
        if state.exists() and not state.is_dir():
            raise ConfigError(f"{state} is not a directory.")
        resolved = state.resolve()
    except ConfigError:
        raise
    except (OSError, ValueError) as exc:
        raise ConfigError(f"Cannot inspect state directory {state}: {exc}") from exc
    try:
        resolved.relative_to(root_path)
    except ValueError as exc:
        raise ConfigError("state_dir must stay inside the workspace.") from exc
    if resolved != state:
        raise ConfigError("Refusing to use symlinked .meru directory.")
    return state


def _read_config_object(path: Path) -> dict[str, Any]:
    path = Path(path)
    parent = path.parent
    try:
        if path.is_symlink():
            raise ConfigError(f"Refusing to read symlinked config file: {path}")
        if parent.is_symlink():
            raise ConfigError(
                f"Refusing to read config from symlinked directory: {parent}"
            )
        exists = path.exists()
        if exists:
            resolved_parent = parent.resolve()
            resolved_path = path.resolve()
            if resolved_path.parent != resolved_parent or resolved_path.name != path.name:
                raise ConfigError(f"Config path escapes its state directory: {path}")
    except ConfigError:
        raise
    except (OSError, ValueError) as exc:
        raise ConfigError(f"Cannot inspect config path {path}: {exc}") from exc
    if not exists:
        return {}
    try:
        if not path.is_file():
            raise ConfigError(f"{path} is not a regular file.")
        loaded = json.loads(path.read_text(encoding="utf-8-sig"))
    except ConfigError:
        raise
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ConfigError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(loaded, dict):
        raise ConfigError(f"{path} must contain a JSON object")
    return loaded


def _atomic_write_config(path: Path, text: str) -> None:
    state = path.parent
    try:
        if path.is_symlink():
            raise ConfigError(f"Refusing to write symlinked config file: {path}")
        resolved_state = state.resolve()
        resolved_path = path.resolve()
        if resolved_path.parent != resolved_state or resolved_path.name != path.name:
            raise ConfigError(f"Config path escapes its state directory: {path}")
    except ConfigError:
        raise
    except (OSError, ValueError) as exc:
        raise ConfigError(f"Cannot inspect config path {path}: {exc}") from exc
    temp_path: Optional[Path] = None
    try:
        fd, temp_name = tempfile.mkstemp(
            dir=str(state), prefix=".config.", suffix=".tmp"
        )
        temp_path = Path(temp_name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        temp_path = None
    except OSError as exc:
        raise ConfigError(f"Cannot write config {path}: {exc}") from exc
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink()
            except OSError:
                pass


def set_agent_enabled(root: Path, agent_name: str, enabled: bool) -> list[str]:
    """Enable or disable one agent in ``.meru/config.json``.

    Other fields in the config file are preserved verbatim.  Returns the
    normalised list of currently disabled agents.
    """
    if not isinstance(agent_name, str):
        raise ConfigError("agent_name must be a string")
    name = agent_name.strip().lower()
    if not name or not _AGENT_NAME_RE.fullmatch(name):
        raise ConfigError(f"Invalid agent name: {agent_name!r}")
    root = Path(root).expanduser().resolve()
    state = _safe_dot_meru(root)
    try:
        state.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ConfigError(f"Cannot create state directory {state}: {exc}") from exc
    state = _safe_dot_meru(root)
    path = state / "config.json"
    data = _read_config_object(path)
    disabled = _normalise_disabled_agents(data.get("disabled_agents", []))
    if enabled:
        disabled = [item for item in disabled if item != name]
    elif name not in disabled:
        disabled = [*disabled, name]
    data["disabled_agents"] = disabled
    _atomic_write_config(
        path,
        json.dumps(data, indent=2, ensure_ascii=False) + "\n",
    )
    return disabled


def default_config_dict() -> dict[str, Any]:
    return {
        "_note": "Meru local orchestrator configuration. No secrets belong in this file.",
        **MeruConfig().to_dict(),
    }


def save_default_config(root: Path) -> tuple[Path, bool]:
    """Create .meru/config.json if absent. Returns (path, created)."""
    root = Path(root).expanduser().resolve()
    state = _safe_dot_meru(root)
    try:
        state.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ConfigError(f"Cannot create state directory {state}: {exc}") from exc
    state = _safe_dot_meru(root)
    path = state / "config.json"
    try:
        if path.is_symlink():
            raise ConfigError(f"Refusing to write symlinked config file: {path}")
        if path.exists():
            return path, False
    except ConfigError:
        raise
    except OSError as exc:
        raise ConfigError(f"Cannot inspect config path {path}: {exc}") from exc
    _atomic_write_config(
        path,
        json.dumps(default_config_dict(), indent=2, ensure_ascii=False) + "\n",
    )
    return path, True
