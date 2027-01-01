from __future__ import annotations

import json
from pathlib import Path

import pytest

from meru.config import MeruConfig, _as_bool
from meru.core.exceptions import ConfigError


def _load_config(root: Path, payload: dict) -> MeruConfig:
    state = root / ".meru"
    state.mkdir(parents=True, exist_ok=True)
    (state / "config.json").write_text(json.dumps(payload), encoding="utf-8")
    return MeruConfig.load(root)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (False, False),
        (True, True),
        ("false", False),
        ("true", True),
        (" FALSE ", False),
        (" True\n", True),
    ],
)
def test_bool_fields_coerce_explicit_booleans(raw, expected):
    assert _as_bool(raw, "flag") is expected
    assert MeruConfig(use_worktree=raw).use_worktree is expected


@pytest.mark.parametrize("raw", ["yes?", "abc", "1", "0", "yes", "no", "", None, 1, [], {}])
def test_ambiguous_bool_values_raise_config_error(raw):
    with pytest.raises(ConfigError):
        _as_bool(raw, "allow_agent_shell")


def test_json_string_false_is_not_truthy(tmp_path: Path):
    config = _load_config(tmp_path, {"allow_agent_shell": "false", "use_worktree": "false"})
    assert config.allow_agent_shell is False
    assert config.use_worktree is False


def test_json_string_true_is_coerced(tmp_path: Path):
    config = _load_config(tmp_path, {"allow_agent_shell": "true", "use_worktree": " TRUE "})
    assert config.allow_agent_shell is True
    assert config.use_worktree is True


@pytest.mark.parametrize("raw", ["yes?", "abc", 1, [], {}, None])
def test_invalid_json_boolean_raises_config_error(tmp_path: Path, raw):
    with pytest.raises(ConfigError):
        _load_config(tmp_path, {"allow_agent_shell": raw})


def test_invalid_integer_type_raises_config_error(tmp_path: Path):
    with pytest.raises(ConfigError):
        _load_config(tmp_path, {"max_retries": "2"})


def test_extra_exclude_patterns_must_be_a_list(tmp_path: Path):
    with pytest.raises(ConfigError):
        _load_config(tmp_path, {"extra_exclude_patterns": "*.log"})


def test_extra_exclude_patterns_entries_must_be_strings(tmp_path: Path):
    with pytest.raises(ConfigError):
        _load_config(tmp_path, {"extra_exclude_patterns": ["*.log", 42]})


def test_extra_exclude_patterns_accepts_strings(tmp_path: Path):
    config = _load_config(tmp_path, {"extra_exclude_patterns": ["build/", "*.log"]})
    assert config.extra_exclude_patterns == ["build/", "*.log"]


def test_environment_boolean_override_is_fail_closed(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("MERU_ALLOW_AGENT_SHELL", "false")
    assert MeruConfig.load(tmp_path).allow_agent_shell is False
    monkeypatch.setenv("MERU_ALLOW_AGENT_SHELL", "maybe")
    with pytest.raises(ConfigError):
        MeruConfig.load(tmp_path)


def test_non_utf8_config_json_raises_clean_config_error(tmp_path: Path):
    state = tmp_path / ".meru"
    state.mkdir(parents=True)
    (state / "config.json").write_bytes(b"\xff\xfe\x80\x81")
    with pytest.raises(ConfigError) as excinfo:
        MeruConfig.load(tmp_path)
    text = str(excinfo.value)
    assert "Cannot read" in text
    assert "traceback" not in text.lower()
