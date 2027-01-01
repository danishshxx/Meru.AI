from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import pytest

from meru.config import MeruConfig
from meru.core.events import KIND_RETRY
from meru.core.models import AgentExecutionResult
from meru.orchestration.flight_recorder import (
    CATEGORIES,
    CATEGORY_AGENT_ERROR,
    CATEGORY_POLICY_VIOLATION,
    CATEGORY_RATE_LIMIT,
    CATEGORY_SUCCESS,
    CATEGORY_TIMEOUT,
    CATEGORY_VERIFICATION_FAILED,
    DEFAULT_COOLDOWN_SECONDS,
    FlightRecorder,
    ProviderState,
    error_category_for,
    is_in_cooldown,
    normalise_category,
    record_rate_limit,
    select_fallback_agent,
)
from meru.orchestration.orchestrator import Orchestrator
from meru.ui.summary import summary_rows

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
    def __init__(self, name: str, *, action=None, result_factory=None) -> None:
        self.name = name
        self.action = action
        self.result_factory = result_factory
        self.calls: list[str] = []

    def execute(self, prompt, workspace, options) -> AgentExecutionResult:
        self.calls.append(prompt)
        if self.action:
            self.action(Path(workspace))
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
# FlightRecorder unit tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", CATEGORY_SUCCESS),
        ("success", CATEGORY_SUCCESS),
        ("ok", CATEGORY_SUCCESS),
        ("rate_limit", CATEGORY_RATE_LIMIT),
        ("rate_limited", CATEGORY_RATE_LIMIT),
        ("policy_violation", CATEGORY_POLICY_VIOLATION),
        ("verification_failed", CATEGORY_VERIFICATION_FAILED),
        ("agent_error", CATEGORY_AGENT_ERROR),
        ("timeout", CATEGORY_TIMEOUT),
        ("something-unknown", CATEGORY_AGENT_ERROR),
    ],
)
def test_flight_recorder_categories(raw: str, expected: str):
    assert normalise_category(raw) == expected
    assert error_category_for(raw) == expected
    assert expected in CATEGORIES


def test_flight_recorder_records_attempts_and_redacts_persisted_json(tmp_path: Path):
    state_dir = tmp_path / ".meru"
    recorder = FlightRecorder(state_dir, "20260101-120000-abcdef")

    entry = recorder.record_attempt(
        attempt=1,
        task_id=f"T1 {SECRET}",
        agent=f"agent-{SECRET}",
        outcome="rate_limited",
        summary=f"rate limit leaked {SECRET}",
        changed_files=[f"src/{SECRET}.py", "src/ok.py"],
        timestamp="2026-01-01T12:00:00+00:00",
    )
    assert entry["attempt"] == 1
    assert set(entry) == {
        "attempt",
        "task_id",
        "agent",
        "outcome",
        "error_category",
        "summary",
        "changed_files",
        "timestamp",
    }
    assert entry["outcome"] == CATEGORY_RATE_LIMIT
    assert entry["error_category"] == CATEGORY_RATE_LIMIT
    assert entry["timestamp"] == "2026-01-01T12:00:00+00:00"
    assert SECRET not in json.dumps(entry)
    assert "[REDACTED]" in entry["summary"]

    recorder.record_attempt(
        attempt=2,
        task_id="T1",
        agent="backup",
        outcome="success",
        summary="done",
        changed_files=["src/ok.py"],
    )
    recorder.record_failover(
        "primary",
        "backup",
        f"429 with {SECRET}",
        task_id="T1",
    )
    recorder.add_negative_memory(f"previous failure {SECRET}")
    recorder.finish(f"failed {SECRET}")

    raw = recorder.path.read_text(encoding="utf-8")
    assert SECRET not in raw
    assert "[REDACTED]" in raw
    payload = json.loads(raw)
    assert payload["run_id"] == "20260101-120000-abcdef"
    assert payload["status"].startswith("failed")
    assert "[REDACTED]" in payload["status"]
    assert len(payload["attempts"]) == 2
    assert payload["attempts"][0]["error_category"] == "rate_limit"
    assert payload["attempts"][1]["outcome"] == "success"
    assert payload["attempts"][1]["error_category"] == "success"
    assert payload["failovers"][0]["from_agent"] == "primary"
    assert payload["failovers"][0]["to_agent"] == "backup"
    assert SECRET not in payload["failovers"][0]["reason"]
    assert any(SECRET not in item for item in payload["negative_memory"])
    assert "[REDACTED]" in payload["negative_memory"][0]


def test_negative_memory_is_compact_and_handoff_redacts_diff(tmp_path: Path):
    recorder = FlightRecorder(tmp_path / ".meru", "20260101-120000-abcdef")
    for index in range(12):
        recorder.add_negative_memory(f"failure {index} token={SECRET} " + "z" * 700)

    assert len(recorder.negative_memory) == 8
    assert recorder.negative_memory[0].startswith("failure 4")
    assert recorder.negative_memory[-1].startswith("failure 11")
    assert all(len(item) <= 300 for item in recorder.negative_memory)
    assert all(SECRET not in item for item in recorder.negative_memory)

    diff = "\n".join(
        [
            "diff --git a/a.txt b/a.txt",
            "--- a/a.txt",
            "+++ b/a.txt",
            "@@ -1 +1 @@",
            f"+OPENAI_API_KEY={SECRET}",
            "+safe line",
        ]
    )
    block = recorder.handoff_block(diff)
    assert block.startswith("NEGATIVE MEMORY / HANDOFF")
    assert "failure 11" in block
    assert "CURRENT DIFF" in block
    assert "+safe line" in block
    assert SECRET not in block
    assert "[REDACTED]" in block

    # Persisted negative memory is also redacted and compact.
    raw = recorder.path.read_text(encoding="utf-8")
    assert SECRET not in raw
    assert len(json.loads(raw)["negative_memory"]) == 8


def test_provider_state_cooldown_default_and_configurable(tmp_path: Path):
    state_dir = tmp_path / ".meru"
    assert DEFAULT_COOLDOWN_SECONDS == 900
    state = ProviderState(state_dir)
    assert state.cooldown_seconds == 900

    until = state.record_rate_limit("alpha", now=1000.0)
    assert until == 1900.0
    assert state.is_in_cooldown("alpha", now=1000.0) is True
    assert state.is_in_cooldown("alpha", now=1899.9) is True
    assert state.is_in_cooldown("alpha", now=1900.0) is False
    assert state.is_in_cooldown("alpha", now=5000.0) is False
    assert state.remaining_seconds("alpha", now=1000.0) == 900.0
    assert state.select_fallback_agent(["alpha", "beta"], now=1000.0) == "beta"
    assert state.select_fallback_agent(["alpha"], now=1000.0) is None
    assert (
        state.select_fallback_agent(["beta"], exclude=["beta"], now=1000.0)
        is None
    )
    state.clear("alpha")
    assert state.is_in_cooldown("alpha", now=1000.0) is False

    custom = ProviderState(state_dir, cooldown_seconds=30)
    custom.record_rate_limit("beta", now=100.0)
    assert custom.is_in_cooldown("beta", now=129.0) is True
    assert custom.is_in_cooldown("beta", now=130.0) is False
    assert custom.cooldown_until("beta", now=100.0) == 130.0


def test_provider_state_redacts_secrets_and_ignores_corrupt_file(tmp_path: Path):
    state_dir = tmp_path / ".meru"
    state = ProviderState(state_dir)
    state.record_rate_limit("alpha", reason=f"quota exceeded {SECRET}", now=1000.0)
    raw = state.path.read_text(encoding="utf-8")
    assert SECRET not in raw
    assert "[REDACTED]" in raw
    payload = json.loads(raw)
    assert payload["cooldowns"]["alpha"]["until"] == 1900.0

    state.path.write_text("{not valid json", encoding="utf-8")
    assert state.is_in_cooldown("alpha", now=1000.0) is False
    assert state.select_fallback_agent(["alpha", "beta"], now=1000.0) == "alpha"


def test_provider_state_module_helpers(tmp_path: Path):
    state_dir = tmp_path / ".meru"
    until = record_rate_limit(state_dir, "alpha", cooldown_seconds=60, now=500.0)
    assert until == 560.0
    assert is_in_cooldown("alpha", state_dir, now=510.0) is True
    assert is_in_cooldown("alpha", state_dir, now=560.0) is False
    assert is_in_cooldown("alpha", 510.0) is False
    assert select_fallback_agent(["alpha", "beta"], state_dir, now=510.0) == "beta"
    assert select_fallback_agent(["alpha"], state_dir, now=510.0) is None
    assert select_fallback_agent(["alpha", "beta"], now=510.0) == "alpha"
    assert select_fallback_agent(["alpha", "beta"], exclude=["alpha"]) == "beta"


def test_provider_cooldown_config_default_and_env_override(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("MERU_PROVIDER_COOLDOWN", raising=False)
    assert MeruConfig().provider_cooldown_seconds == 900
    assert MeruConfig.load(tmp_path).provider_cooldown_seconds == 900
    monkeypatch.setenv("MERU_PROVIDER_COOLDOWN", "120")
    assert MeruConfig.load(tmp_path).provider_cooldown_seconds == 120


# ---------------------------------------------------------------------------
# Orchestrator auto-failover integration
# ---------------------------------------------------------------------------


def test_auto_mode_429_failover_to_ready_backup_with_handoff_prompt(sample_repo: Path):
    def alpha_action(work: Path) -> None:
        (work / "partial.txt").write_text(
            f"OPENAI_API_KEY={SECRET}\npartial work\n", encoding="utf-8"
        )

    alpha = ScriptedAdapter(
        "alpha",
        action=alpha_action,
        result_factory=lambda name, prompt, work: _rate_limited_result(name),
    )
    beta = ScriptedAdapter("beta")
    registry = MultiRegistry({"alpha": alpha, "beta": beta})
    events = []
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(),
        registry=registry,
        on_event=events.append,
    )
    report = orchestrator.run("do the work", approve=lambda request: True)

    assert report.status == "success"
    assert len(alpha.calls) == 1
    assert len(beta.calls) == 1

    handoff_prompt = beta.calls[0]
    assert "NEGATIVE MEMORY / HANDOFF" in handoff_prompt
    assert "rate_limit" in handoff_prompt
    assert "alpha" in handoff_prompt
    assert "CURRENT DIFF" in handoff_prompt
    assert "partial.txt" in handoff_prompt
    assert SECRET not in handoff_prompt
    assert "[REDACTED]" in handoff_prompt

    assert report.environment["failovers"]
    assert any(
        "alpha" in message and "beta" in message
        for message in report.environment["failovers"]
    )
    failover_rows = [row for row in summary_rows(report) if row[0] == "FAILOVER"]
    assert failover_rows and "alpha" in failover_rows[0][1]
    assert any(
        event.kind == KIND_RETRY and "Failover:" in event.message for event in events
    )

    run_dir = sample_repo / ".meru" / "runs" / report.run_id
    flight_raw = (run_dir / "flight_recorder.json").read_text(encoding="utf-8")
    assert SECRET not in flight_raw
    flight = json.loads(flight_raw)
    assert flight["status"] == "success"
    assert [entry["agent"] for entry in flight["attempts"]] == ["alpha", "beta"]
    assert [entry["error_category"] for entry in flight["attempts"]] == [
        "rate_limit",
        "success",
    ]
    assert flight["failovers"][0]["from_agent"] == "alpha"
    assert flight["failovers"][0]["to_agent"] == "beta"
    assert "rate_limit" in flight["failovers"][0]["reason"]
    assert flight["negative_memory"]

    provider_raw = (sample_repo / ".meru" / "provider_state.json").read_text(
        encoding="utf-8"
    )
    assert SECRET not in provider_raw
    provider_state = ProviderState(sample_repo / ".meru")
    assert provider_state.is_in_cooldown("alpha") is True
    assert provider_state.is_in_cooldown("beta") is False

    report_md = (run_dir / "report.md").read_text(encoding="utf-8")
    assert "Failover history" in report_md
    assert "alpha" in report_md and "beta" in report_md


def test_auto_mode_skips_ready_agent_in_cooldown_at_start(sample_repo: Path):
    state_dir = sample_repo / ".meru"
    ProviderState(state_dir, cooldown_seconds=900).record_rate_limit(
        "alpha", now=time.time()
    )
    alpha = ScriptedAdapter("alpha")
    beta = ScriptedAdapter("beta")
    registry = MultiRegistry({"alpha": alpha, "beta": beta})
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(),
        registry=registry,
    )
    report = orchestrator.run("do the work", approve=lambda request: True)

    assert report.status == "success"
    assert alpha.calls == []
    assert len(beta.calls) == 1
    assert any(
        "cooldown" in warning.lower() and "beta" in warning
        for warning in report.warnings
    )


def test_explicit_agent_never_switches_and_shows_auto_mode_hint(sample_repo: Path):
    opencode = ScriptedAdapter(
        "opencode",
        result_factory=lambda name, prompt, work: _rate_limited_result(name),
    )
    copilot = ScriptedAdapter("copilot")
    registry = MultiRegistry({"copilot": copilot, "opencode": opencode})
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(),
        registry=registry,
    )
    report = orchestrator.run(
        "do the work",
        approve=lambda request: True,
        agent_name="opencode",
    )

    assert report.status == "failed"
    assert len(opencode.calls) == 1
    assert copilot.calls == []
    assert report.environment["failovers"] == []
    assert any(
        "will not be switched" in warning and "auto mode" in warning
        for warning in report.warnings
    )
    assert not any(
        warning.startswith("Failover: switching") for warning in report.warnings
    )

    run_dir = sample_repo / ".meru" / "runs" / report.run_id
    flight = json.loads((run_dir / "flight_recorder.json").read_text(encoding="utf-8"))
    assert flight["failovers"] == []
    assert [entry["agent"] for entry in flight["attempts"]] == ["opencode"]
    assert flight["attempts"][0]["error_category"] == "rate_limit"


def test_auto_mode_both_agents_rate_limited_stops_after_one_failover(
    sample_repo: Path,
):
    alpha = ScriptedAdapter(
        "alpha",
        result_factory=lambda name, prompt, work: _rate_limited_result(name),
    )
    beta = ScriptedAdapter(
        "beta",
        result_factory=lambda name, prompt, work: _rate_limited_result(name),
    )
    registry = MultiRegistry({"alpha": alpha, "beta": beta})
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(),
        registry=registry,
    )
    report = orchestrator.run("do the work", approve=lambda request: True)

    assert report.status == "failed"
    assert len(alpha.calls) == 1
    assert len(beta.calls) == 1
    assert len(report.task_runs[0].attempts) == 2
    assert len(report.environment["failovers"]) == 1
    assert "NEGATIVE MEMORY / HANDOFF" in beta.calls[0]

    provider_state = ProviderState(sample_repo / ".meru")
    assert provider_state.is_in_cooldown("alpha") is True
    assert provider_state.is_in_cooldown("beta") is True

    run_dir = sample_repo / ".meru" / "runs" / report.run_id
    flight = json.loads((run_dir / "flight_recorder.json").read_text(encoding="utf-8"))
    assert flight["status"] == "failed"
    assert [entry["error_category"] for entry in flight["attempts"]] == [
        "rate_limit",
        "rate_limit",
    ]


def test_two_consecutive_verification_failures_handoff_to_ready_backup(
    sample_repo: Path,
):
    verification = [
        sys.executable,
        "-c",
        "import pathlib,sys; sys.exit(0 if pathlib.Path('fixed.txt').exists() else 1)",
    ]
    alpha = ScriptedAdapter(
        "alpha",
        action=lambda work: (work / "attempt.txt").write_text(
            "alpha attempt\n", encoding="utf-8"
        ),
    )
    beta = ScriptedAdapter(
        "beta",
        action=lambda work: (work / "fixed.txt").write_text("fixed\n", encoding="utf-8"),
    )
    registry = MultiRegistry({"alpha": alpha, "beta": beta})
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(verification_commands=[verification], max_retries=2),
        registry=registry,
    )
    report = orchestrator.run("fix the verification", approve=lambda request: True)

    assert report.status == "success"
    assert len(alpha.calls) == 2
    assert len(beta.calls) == 1
    assert report.retries_used == 2
    assert report.environment["failovers"]
    assert "NEGATIVE MEMORY / HANDOFF" in beta.calls[0]
    assert "verification_failed" in beta.calls[0]
    assert "CURRENT DIFF" in beta.calls[0]

    run_dir = sample_repo / ".meru" / "runs" / report.run_id
    flight = json.loads((run_dir / "flight_recorder.json").read_text(encoding="utf-8"))
    assert [entry["agent"] for entry in flight["attempts"]] == [
        "alpha",
        "alpha",
        "beta",
    ]
    assert [entry["error_category"] for entry in flight["attempts"]] == [
        "verification_failed",
        "verification_failed",
        "success",
    ]
    assert flight["failovers"][0]["reason"] == "repeated_verification_failed"


# ---------------------------------------------------------------------------
# Audit regressions: non-finite cooldowns, non-UTF8 state, dict-key and
# agent-name redaction, and prompt truncation ordering
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw_until", ["NaN", "Infinity", "-Infinity", "1e300", 1e300])
def test_provider_state_rejects_nonfinite_and_out_of_range_cooldowns(
    tmp_path: Path, raw_until
):
    state = ProviderState(tmp_path / ".meru", cooldown_seconds=900)
    state.state_dir.mkdir(parents=True, exist_ok=True)

    def payload(until):
        return (
            '{"cooldowns": {"alpha": {"until": '
            + json.dumps(until)
            + ', "reason": "rate_limit"}}}'
        )

    for until in ("NaN", "Infinity", "-Infinity", "1e300"):
        state.path.write_text(payload(until), encoding="utf-8")
        assert state.is_in_cooldown("alpha", now=1000.0) is False
        assert state.cooldown_until("alpha", now=1000.0) is None

    state.path.write_text(
        '{"cooldowns": {"alpha": {"until": ' + json.dumps(raw_until) + "}}}",
        encoding="utf-8",
    )
    # A numeric value slightly beyond the configured window is still invalid.
    assert state.is_in_cooldown("alpha", now=1000.0) is False


def test_provider_state_rejects_boolean_and_non_numeric_until(tmp_path: Path):
    state = ProviderState(tmp_path / ".meru", cooldown_seconds=900)
    state.state_dir.mkdir(parents=True, exist_ok=True)
    for value in ("true", "false", '"not-a-number"', "[]", "{}"):
        state.path.write_text(
            f'{{"cooldowns": {{"alpha": {{"until": {value}}}}}}}',
            encoding="utf-8",
        )
        assert state.is_in_cooldown("alpha", now=1000.0) is False, value
    # A stringified finite timestamp inside the window remains valid.
    state.path.write_text(
        '{"cooldowns": {"alpha": {"until": "1900"}}}', encoding="utf-8"
    )
    assert state.is_in_cooldown("alpha", now=1000.0) is True


def test_provider_state_ignores_non_utf8_file(tmp_path: Path):
    state = ProviderState(tmp_path / ".meru")
    state.state_dir.mkdir(parents=True, exist_ok=True)
    state.path.write_bytes(b"\xff\xfe\x80\x81")
    assert state.is_in_cooldown("alpha", now=1000.0) is False
    assert state.cooldown_until("alpha", now=1000.0) is None
    assert state.select_fallback_agent(["alpha", "beta"], now=1000.0) == "alpha"


def test_provider_state_handles_huge_integer_until_and_cooldown(tmp_path: Path):
    state = ProviderState(tmp_path / ".meru", cooldown_seconds=10**1000)
    assert math.isfinite(state.cooldown_seconds)
    state.state_dir.mkdir(parents=True, exist_ok=True)
    state.path.write_text(
        '{"cooldowns": {"alpha": {"until": ' + str(10**1000) + "}}}",
        encoding="utf-8",
    )
    assert state.cooldown_until("alpha", now=1000.0) is None
    assert state.is_in_cooldown("alpha", now=1000.0) is False
    assert state.remaining_seconds("alpha", now=1000.0) == 0.0
    until = state.record_rate_limit("beta", now=1000.0)
    assert math.isfinite(until)


def test_provider_state_redacts_agent_names_and_dict_keys(tmp_path: Path):
    state = ProviderState(tmp_path / ".meru", cooldown_seconds=60)
    takes_secret = f"agent-{SECRET}"
    state.record_rate_limit(takes_secret, now=100.0, reason=f"quota {SECRET}")
    raw = state.path.read_text(encoding="utf-8")
    assert SECRET not in raw
    assert "[REDACTED]" in raw
    payload = json.loads(raw)
    assert list(payload["cooldowns"]) == ["agent-[REDACTED]"]
    assert state.is_in_cooldown(takes_secret, now=110.0) is True

    state.record_rate_limit("beta", now=100.0, reason=f"key {SECRET}")
    raw = state.path.read_text(encoding="utf-8")
    assert SECRET not in raw
    assert "beta" in json.loads(raw)["cooldowns"]
    state.clear(takes_secret)
    assert state.is_in_cooldown(takes_secret, now=110.0) is False


def test_flight_recorder_redacts_nested_dict_keys(tmp_path: Path):
    from meru.orchestration.flight_recorder import _redact_value

    recorder = FlightRecorder(tmp_path / ".meru", "20260101-120000-abcdef")
    payload = recorder.to_dict()
    payload["extra"] = {f"key-{SECRET}": f"value-{SECRET}"}
    cleaned = json.dumps(_redact_value(payload, recorder.redactor))
    assert SECRET not in cleaned
    assert "[REDACTED]" in cleaned
    assert "key-[REDACTED]" in _redact_value(
        {f"key-{SECRET}": "ok"}, recorder.redactor
    )


def test_handoff_truncation_and_prompt_keeps_task_before_large_diff(sample_repo: Path):
    from meru.core.models import ContextBundle, Task

    recorder = FlightRecorder(sample_repo / ".meru", "20260101-120000-abcdef")
    recorder.add_negative_memory("failed once")
    large_diff = "\n".join(f"+line {i} {SECRET}" for i in range(400))
    block = recorder.handoff_block(large_diff, max_diff_chars=200)
    assert "diff truncated in handoff" in block
    assert len(block) < 1000
    assert SECRET not in block

    orchestrator = Orchestrator(sample_repo, config=_config())
    task = Task(
        task_id="T1",
        description="Fix the bug in src/app.py",
        objective="Fix the bug",
        relevant_files=["src/app.py"],
        expected_modifications=["src/app.py"],
        verification_criteria=["tests pass"],
    )
    context = ContextBundle(
        request="fix",
        text="<repo context>" + ("context " * 2000) + SECRET + "</repo context>",
    )
    prompt = orchestrator._build_prompt(
        task,
        context,
        None,
        fake_agent_info("alpha"),
        handoff_block=block,
    )
    assert "TASK ID: T1" in prompt
    assert "Fix the bug in src/app.py" in prompt
    assert "NEGATIVE MEMORY / HANDOFF" in prompt
    assert "CURRENT DIFF (uncommitted workspace changes, redacted):" in prompt
    assert "diff truncated in handoff" in block
    # The prompt carries the handoff block ahead of untrusted repository
    # context; the repository context itself is passed through as-is by
    # _build_prompt (context building is responsible for its contents).
    assert "diff truncated in handoff" in prompt
    assert len(prompt) <= orchestrator.config.max_prompt_chars + len(
        "\n... [prompt truncated by Meru]"
    )
    # The task instructions and handoff remain ahead of the large untrusted context.
    assert prompt.index("TASK ID: T1") < prompt.index("NEGATIVE MEMORY / HANDOFF")
    assert prompt.index("NEGATIVE MEMORY / HANDOFF") < prompt.index(
        "<repository_context"
    )
