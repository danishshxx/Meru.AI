from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from meru.adapters.pool import (
    compute_agent_statuses,
    disabled_set,
    fallback_statuses,
    status_badge_color,
)
from meru.cli import main
from meru.config import MeruConfig, set_agent_enabled
from meru.core.exceptions import ConfigError
from meru.core.models import AgentCapabilities, AgentExecutionResult, AgentInfo
from meru.core.redaction import SecretRedactor, redact_value
from meru.orchestration.flight_recorder import ProviderState
from meru.orchestration.orchestrator import Orchestrator

from .conftest import fake_agent_info

SECRET = "sk-" + "a1B2" * 10


def _config(**overrides) -> MeruConfig:
    values = dict(
        state_dir=".meru",
        use_worktree=False,
        verification_commands=[[sys.executable, "-c", "pass"]],
        agent_timeout_seconds=20,
        verification_timeout_seconds=20,
        max_retries=2,
        max_tasks=1,
        provider_cooldown_seconds=900,
    )
    values.update(overrides)
    return MeruConfig(**values)


def _rate_limited_result(agent: str) -> AgentExecutionResult:
    return AgentExecutionResult(
        agent=agent,
        ok=False,
        exit_code=1,
        stderr="HTTP 429 Too Many Requests",
        error="",
        final_output="",
    )


class ScriptedAdapter:
    def __init__(self, name: str, *, result_factory=None) -> None:
        self.name = name
        self.result_factory = result_factory
        self.calls: list[str] = []

    def execute(self, prompt, workspace, options) -> AgentExecutionResult:
        self.calls.append(prompt)
        if self.result_factory:
            return self.result_factory(self.name, prompt, workspace)
        return AgentExecutionResult(
            agent=self.name,
            ok=True,
            exit_code=0,
            final_output="ok",
        )


class MultiRegistry:
    def __init__(self, adapters: dict[str, ScriptedAdapter]) -> None:
        self.adapters = adapters
        self.infos = [fake_agent_info(name) for name in adapters]

    def detect_all(self):
        return list(self.infos)

    def get_adapter(self, name: str):
        return self.adapters.get(name)

    def select(self, preferred: str = "auto"):
        name = self.infos[0].name if preferred == "auto" else preferred
        for info in self.infos:
            if info.name == name:
                return info, self.adapters[name]
        raise AssertionError(f"unknown fake agent: {preferred}")


# ---------------------------------------------------------------------------
# Config validation and atomic toggle
# ---------------------------------------------------------------------------


def test_disabled_agents_defaults_to_empty_and_is_backward_compatible(tmp_path: Path):
    assert MeruConfig().disabled_agents == []
    assert MeruConfig.load(tmp_path).disabled_agents == []
    state = tmp_path / ".meru"
    state.mkdir()
    (state / "config.json").write_text(
        json.dumps({"default_agent": "auto", "use_worktree": False}),
        encoding="utf-8",
    )
    config = MeruConfig.load(tmp_path)
    assert config.disabled_agents == []
    assert config.use_worktree is False


def test_disabled_agents_are_normalised_and_deduplicated(tmp_path: Path):
    state = tmp_path / ".meru"
    state.mkdir()
    (state / "config.json").write_text(
        json.dumps({"disabled_agents": [" OpenCode ", "cmdc", "opencode"]}),
        encoding="utf-8",
    )
    config = MeruConfig.load(tmp_path)
    assert config.disabled_agents == ["opencode", "cmdc"]


@pytest.mark.parametrize(
    "raw",
    [
        "opencode",
        ["opencode", 1],
        [""],
        ["bad name"],
        ["-leading"],
        ["bad!name"],
        None,
    ],
)
def test_disabled_agents_rejects_invalid_values(tmp_path: Path, raw):
    state = tmp_path / ".meru"
    state.mkdir()
    (state / "config.json").write_text(
        json.dumps({"disabled_agents": raw}), encoding="utf-8"
    )
    with pytest.raises(ConfigError):
        MeruConfig.load(tmp_path)
    with pytest.raises(ConfigError):
        MeruConfig(disabled_agents=raw)


def test_set_agent_enabled_toggles_and_preserves_other_config_fields(tmp_path: Path):
    state = tmp_path / ".meru"
    state.mkdir()
    config_path = state / "config.json"
    original = {
        "default_agent": "copilot",
        "use_worktree": False,
        "max_retries": 1,
        "custom_note": "preserve me",
        "disabled_agents": ["opencode"],
    }
    config_path.write_text(json.dumps(original), encoding="utf-8")

    disabled = set_agent_enabled(tmp_path, "Copilot", enabled=False)
    assert disabled == ["opencode", "copilot"]
    disabled = set_agent_enabled(tmp_path, "copilot", enabled=False)
    assert disabled == ["opencode", "copilot"]
    stored = json.loads(config_path.read_text(encoding="utf-8"))
    assert stored["default_agent"] == "copilot"
    assert stored["use_worktree"] is False
    assert stored["max_retries"] == 1
    assert stored["custom_note"] == "preserve me"
    assert stored["disabled_agents"] == ["opencode", "copilot"]

    disabled = set_agent_enabled(tmp_path, "opencode", enabled=True)
    assert disabled == ["copilot"]
    stored = json.loads(config_path.read_text(encoding="utf-8"))
    assert stored["disabled_agents"] == ["copilot"]
    assert stored["default_agent"] == "copilot"
    assert not (state / "config.json.tmp").exists()


def test_set_agent_enabled_rejects_invalid_agent_name(tmp_path: Path):
    with pytest.raises(ConfigError):
        set_agent_enabled(tmp_path, "bad name!", enabled=False)


# ---------------------------------------------------------------------------
# Pool status helpers
# ---------------------------------------------------------------------------


def _info(name: str, *, usable: bool = True) -> AgentInfo:
    return AgentInfo(
        name=name,
        executable=name if usable else None,
        installed=usable,
        version="1.0.0" if usable else "",
        auth_status="configured" if usable else "not_configured",
        capabilities=AgentCapabilities(
            non_interactive=True,
            text_output=True,
            file_editing=True,
            working_directory=True,
            exit_codes=True,
        ),
        adapter_available=True,
    )


def test_compute_agent_statuses_ready_disabled_missing_and_cooldown(tmp_path: Path):
    config = MeruConfig(
        disabled_agents=["alpha"],
        provider_cooldown_seconds=600,
    )
    ProviderState(tmp_path / ".meru", cooldown_seconds=600).record_rate_limit(
        "beta", now=time.time()
    )
    agents = [_info("alpha"), _info("beta"), _info("gamma", usable=False)]
    statuses = compute_agent_statuses(tmp_path, config, agents)
    assert statuses["alpha"] == "DISABLED"
    assert statuses["beta"].startswith("COOLDOWN [")
    assert statuses["gamma"] == "MISSING"
    assert status_badge_color("DISABLED") == "red"
    assert status_badge_color("READY") == "green"
    assert status_badge_color(statuses["beta"]) == "yellow"
    assert fallback_statuses(agents) == {
        "alpha": "READY",
        "beta": "READY",
        "gamma": "MISSING",
    }
    assert disabled_set(config) == {"alpha"}
    assert disabled_set(None) == set()


# ---------------------------------------------------------------------------
# Orchestrator integration
# ---------------------------------------------------------------------------


def test_auto_mode_skips_disabled_agents(sample_repo: Path):
    alpha = ScriptedAdapter("alpha")
    beta = ScriptedAdapter("beta")
    registry = MultiRegistry({"alpha": alpha, "beta": beta})
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(disabled_agents=["alpha"]),
        registry=registry,
    )
    assert [info.name for info, _adapter in orchestrator._ready_agents()] == ["beta"]

    report = orchestrator.run("do the work", approve=lambda request: True)

    assert report.status == "success"
    assert alpha.calls == []
    assert len(beta.calls) == 1


def test_failover_skips_disabled_backup_agent(sample_repo: Path):
    alpha = ScriptedAdapter(
        "alpha",
        result_factory=lambda name, prompt, work: _rate_limited_result(name),
    )
    beta = ScriptedAdapter("beta")
    gamma = ScriptedAdapter("gamma")
    registry = MultiRegistry({"alpha": alpha, "beta": beta, "gamma": gamma})
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(disabled_agents=["beta"]),
        registry=registry,
    )

    report = orchestrator.run("do the work", approve=lambda request: True)

    assert report.status == "success"
    assert len(alpha.calls) == 1
    assert beta.calls == []
    assert len(gamma.calls) == 1
    assert any(
        "alpha" in message and "gamma" in message
        for message in report.environment["failovers"]
    )


def test_explicit_disabled_agent_fails_closed_with_exact_message(sample_repo: Path):
    opencode = ScriptedAdapter("opencode")
    copilot = ScriptedAdapter("copilot")
    registry = MultiRegistry({"copilot": copilot, "opencode": opencode})
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(disabled_agents=["opencode"]),
        registry=registry,
    )

    report = orchestrator.run(
        "do the work",
        approve=lambda request: True,
        agent_name="opencode",
    )

    assert report.status == "blocked"
    assert opencode.calls == []
    assert copilot.calls == []
    expected = (
        "Agent 'opencode' is disabled in .meru/config.json. "
        "Enable with /agent on opencode."
    )
    assert expected in report.errors


def test_disabled_agent_selected_by_default_is_blocked(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    state = repo / ".meru"
    state.mkdir()
    (state / "config.json").write_text(
        json.dumps(
            {
                "default_agent": "opencode",
                "disabled_agents": ["opencode"],
                "use_worktree": False,
                "verification_commands": [[sys.executable, "-c", "pass"]],
            }
        ),
        encoding="utf-8",
    )
    opencode = ScriptedAdapter("opencode")
    registry = MultiRegistry({"opencode": opencode})
    orchestrator = Orchestrator(repo, config=MeruConfig.load(repo), registry=registry)

    report = orchestrator.run("do the work", approve=lambda request: True)

    assert report.status == "blocked"
    assert opencode.calls == []
    assert (
        "Agent 'opencode' is disabled in .meru/config.json. "
        "Enable with /agent on opencode."
    ) in report.errors


# ---------------------------------------------------------------------------
# status --json / CLI output
# ---------------------------------------------------------------------------


class _FakeDetectionRegistry:
    def __init__(self, *args, **kwargs) -> None:
        self.calls = 0

    def detect_all(self):
        self.calls += 1
        return [
            AgentInfo(
                name="opencode",
                executable="opencode",
                installed=True,
                version="1.2.3",
                auth_status="configured",
                capabilities=AgentCapabilities(
                    non_interactive=True,
                    text_output=True,
                    file_editing=True,
                    working_directory=True,
                    exit_codes=True,
                ),
                adapter_available=True,
                notes=f"token={SECRET}",
            ),
            AgentInfo(
                name="copilot",
                executable="copilot",
                installed=True,
                version="2.0.0",
                auth_status="configured",
                capabilities=AgentCapabilities(
                    non_interactive=True,
                    text_output=True,
                    file_editing=True,
                    working_directory=True,
                    exit_codes=True,
                ),
                adapter_available=True,
            ),
            AgentInfo(
                name="cmdc",
                executable=None,
                installed=False,
                version="",
                auth_status="not_checked",
                capabilities=AgentCapabilities(),
                adapter_available=True,
                notes=f"leaked {SECRET}",
            ),
            AgentInfo(
                name="claude",
                installed=False,
                adapter_available=False,
            ),
        ]


def test_status_json_and_text_show_pool_states_and_redact(
    tmp_path: Path, monkeypatch, capsys
):
    repo = tmp_path / "repo"
    repo.mkdir()
    state = repo / ".meru"
    state.mkdir()
    (state / "config.json").write_text(
        json.dumps(
            {
                "disabled_agents": ["copilot"],
                "provider_cooldown_seconds": 900,
            }
        ),
        encoding="utf-8",
    )
    ProviderState(state, cooldown_seconds=900).record_rate_limit(
        "opencode", now=time.time()
    )
    monkeypatch.setattr(
        "meru.adapters.registry.AgentRegistry", _FakeDetectionRegistry
    )

    code = main(["--root", str(repo), "status", "--json"])
    assert code == 0
    raw = capsys.readouterr().out
    assert SECRET not in raw
    assert "[REDACTED]" in raw
    payload = json.loads(raw)
    assert payload["ok"] is True
    assert payload["meru_version"] == "0.2.0"
    assert payload["disabled_agents"] == ["copilot"]
    by_name = {item["name"]: item for item in payload["agents"]}
    assert set(by_name) == {"opencode", "copilot", "cmdc"}
    assert by_name["opencode"]["status"].startswith("COOLDOWN [")
    assert by_name["copilot"]["status"] == "DISABLED"
    assert by_name["copilot"]["disabled"] is True
    assert by_name["cmdc"]["status"] == "MISSING"
    assert by_name["opencode"]["version"] == "1.2.3"
    assert SECRET not in json.dumps(payload)

    # Global --json before the subcommand works the same way.
    code = main(["--root", str(repo), "--json", "status"])
    assert code == 0
    payload2 = json.loads(capsys.readouterr().out)
    assert payload2["ok"] is True
    assert {item["name"]: item["status"] for item in payload2["agents"]}[
        "copilot"
    ] == "DISABLED"

    code = main(["--root", str(repo), "status"])
    assert code == 0
    text = capsys.readouterr().out
    assert "DISABLED" in text
    assert "COOLDOWN [" in text
    assert SECRET not in text
    assert text.count("Meru version:") == 1
    assert "0.2.0" in text


def test_redact_value_redacts_dict_keys_and_values():
    secret = "sk-" + "Z9y8" * 6
    payload = {secret: [secret, {"inner": secret}]}
    redacted = redact_value(payload, SecretRedactor())
    raw = json.dumps(redacted)
    assert secret not in raw
    assert "[REDACTED]" in raw


# ---------------------------------------------------------------------------
# Audit regressions (cmdc BLOCK #1, #3)
# ---------------------------------------------------------------------------


class LegacyAutoRegistry:
    """Registry without detect_all/adapter_names that always returns one agent."""

    def __init__(self, adapter: ScriptedAdapter) -> None:
        self.adapter = adapter

    def select(self, preferred: str = "auto"):
        return fake_agent_info(self.adapter.name), self.adapter


def test_auto_fallback_select_cannot_execute_disabled_agent(sample_repo: Path):
    alpha = ScriptedAdapter("alpha")
    registry = LegacyAutoRegistry(alpha)
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(disabled_agents=["alpha"]),
        registry=registry,
    )

    report = orchestrator.run("do the work", approve=lambda request: True)

    assert report.status == "blocked"
    assert alpha.calls == []
    assert (
        "Agent 'alpha' is disabled in .meru/config.json. Enable with /agent on alpha."
    ) in report.errors


def test_auto_mode_all_registered_agents_disabled_reports_explicit_message(
    sample_repo: Path,
):
    alpha = ScriptedAdapter("alpha")
    beta = ScriptedAdapter("beta")
    registry = MultiRegistry({"alpha": alpha, "beta": beta})
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(disabled_agents=["alpha", "beta"]),
        registry=registry,
    )

    report = orchestrator.run("do the work", approve=lambda request: True)

    assert report.status == "blocked"
    assert alpha.calls == []
    assert beta.calls == []
    assert any(
        "All registered agents are disabled in .meru/config.json" in error
        for error in report.errors
    )


def test_config_rejects_symlinked_config_file(tmp_path: Path):
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"disabled_agents": []}), encoding="utf-8")
    repo = tmp_path / "repo"
    state = repo / ".meru"
    state.mkdir(parents=True)
    link = state / "config.json"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")

    with pytest.raises(ConfigError):
        set_agent_enabled(repo, "opencode", enabled=False)
    with pytest.raises(ConfigError):
        MeruConfig.load(repo)
    assert json.loads(outside.read_text(encoding="utf-8")) == {"disabled_agents": []}


def test_config_rejects_symlinked_state_directory(tmp_path: Path):
    outside = tmp_path / "outside_state"
    outside.mkdir()
    (outside / "config.json").write_text(
        json.dumps({"disabled_agents": []}), encoding="utf-8"
    )
    repo = tmp_path / "repo"
    repo.mkdir()
    try:
        (repo / ".meru").symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")

    with pytest.raises(ConfigError):
        set_agent_enabled(repo, "opencode", enabled=False)
    with pytest.raises(ConfigError):
        MeruConfig.load(repo)
    assert not (outside / "config.json").read_text(encoding="utf-8").count("opencode")


def test_set_agent_enabled_uses_unique_temp_and_cleans_up_on_error(
    tmp_path: Path, monkeypatch
):
    state = tmp_path / ".meru"
    state.mkdir()
    config_path = state / "config.json"
    config_path.write_text(json.dumps({"default_agent": "auto"}), encoding="utf-8")

    def boom(_src, _dst):
        raise OSError("disk full")

    monkeypatch.setattr("meru.config.os.replace", boom)
    with pytest.raises(ConfigError, match="Cannot write config"):
        set_agent_enabled(tmp_path, "opencode", enabled=False)

    assert list(state.glob(".config.*.tmp")) == []
    assert not (state / "config.json.tmp").exists()
    assert json.loads(config_path.read_text(encoding="utf-8")) == {
        "default_agent": "auto"
    }
