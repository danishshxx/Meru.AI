from __future__ import annotations

import sys
from pathlib import Path

from meru.config import MeruConfig
from meru.core.events import (
    KIND_DONE,
    KIND_STAGE_START,
    KIND_TASK_START,
    STAGE_EXECUTE,
    STAGE_PLAN,
    STAGE_PREPARE,
)
from meru.core.models import AgentExecutionResult
from meru.orchestration.orchestrator import Orchestrator
from meru.orchestration.rate_limit import RATE_LIMIT_MESSAGE, detect_rate_limit

from .conftest import FakeAdapter, FakeRegistry


def _config(**overrides) -> MeruConfig:
    values = dict(
        state_dir=".meru",
        use_worktree=False,
        verification_commands=[[sys.executable, "-c", "pass"]],
        agent_timeout_seconds=20,
        verification_timeout_seconds=20,
        max_retries=2,
    )
    values.update(overrides)
    return MeruConfig(**values)


def test_orchestrator_emits_stage_and_task_events(sample_repo: Path):
    events = []
    adapter = FakeAdapter(lambda work: (work / "changed.txt").write_text("done\n", encoding="utf-8"))
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(),
        registry=FakeRegistry(adapter),
        on_event=events.append,
    )
    report = orchestrator.run("create changed.txt", approve=lambda request: True)
    assert report.status == "success"
    stage_starts = {(event.stage, event.kind) for event in events}
    assert (STAGE_PREPARE, KIND_STAGE_START) in stage_starts
    assert (STAGE_PLAN, KIND_STAGE_START) in stage_starts
    assert (STAGE_EXECUTE, KIND_STAGE_START) in stage_starts
    task_events = [event for event in events if event.kind == KIND_TASK_START]
    assert task_events
    assert task_events[0].current == 1
    assert task_events[0].total == len(report.plan.tasks)
    assert any(event.kind == KIND_DONE for event in events)


def test_event_callback_exception_does_not_break_run(sample_repo: Path):
    def broken(_event) -> None:
        raise RuntimeError("ui bug")

    orchestrator = Orchestrator(
        sample_repo,
        config=_config(),
        registry=FakeRegistry(FakeAdapter()),
        on_event=broken,
    )
    report = orchestrator.run("do nothing", approve=lambda request: True)
    assert report.status in {"success", "success_unverified"}


class _RateLimitedAdapter:
    def __init__(self) -> None:
        self.calls = 0

    def execute(self, prompt, workspace, options) -> AgentExecutionResult:
        self.calls += 1
        return AgentExecutionResult(
            agent="fake",
            ok=False,
            exit_code=1,
            stderr="HTTP 429 Too Many Requests",
            error="",
            final_output="",
        )


def test_rate_limit_is_not_retried(sample_repo: Path):
    adapter = _RateLimitedAdapter()
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("do nothing", approve=lambda request: True)
    assert report.status == "failed"
    assert adapter.calls == 1
    assert report.retries_used == 0
    assert any("rate limit" in warning.lower() for warning in report.warnings)
    assert any("rate limit" in error.lower() for error in report.errors)
    first = report.task_runs[0].attempts[0]
    assert first.failure_kind == "rate_limited"
    assert RATE_LIMIT_MESSAGE == first.failure_summary


def test_rate_limit_detection_patterns():
    assert detect_rate_limit("HTTP 429")
    assert detect_rate_limit("429 Too Many Requests")
    assert detect_rate_limit("provider rate limit reached")
    assert detect_rate_limit("quota exceeded for today")
    assert detect_rate_limit("all good") == ""
    assert detect_rate_limit(None, "") == ""
