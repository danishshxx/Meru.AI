from __future__ import annotations

from pathlib import Path

import pytest

from meru.config import MeruConfig
from meru.core.exceptions import PlanValidationError
from meru.core.models import Plan, Task
from meru.orchestration.planner import (
    generate_plan,
    load_plan,
    render_plan_markdown,
    save_plan,
    validate_plan,
)
from meru.workspace.context_builder import build_context
from meru.workspace.protection import Workspace
from meru.workspace.scanner import scan_repository


def _plan(root: Path):
    config = MeruConfig(max_context_chars=6000)
    scan = scan_repository(root, config)
    context = build_context(Workspace(root), scan, "fix add function in app.py", config)
    return generate_plan("fix add function in app.py", scan, context, max_tasks=5)


def test_deterministic_plan_is_reviewable_and_valid(sample_repo: Path):
    plan = _plan(sample_repo)
    assert plan.planner_mode == "deterministic"
    assert plan.tasks
    assert plan.tasks[0].task_id == "T1"
    assert plan.tasks[0].risk_level in {"low", "medium", "high"}
    validate_plan(plan)
    markdown = render_plan_markdown(plan)
    assert "PLAN.md" in markdown
    assert "T1" in markdown
    assert "No AI planning model was invoked" in markdown


def test_manual_plan_is_labelled_honestly(sample_repo: Path):
    config = MeruConfig(max_context_chars=6000)
    scan = scan_repository(sample_repo, config)
    context = build_context(Workspace(sample_repo), scan, "docs update", config)
    plan = generate_plan("docs update", scan, context, manual=True)
    assert plan.planner_mode == "manual"
    assert any("MANUAL MODE" in note for note in plan.notes)


def test_plan_roundtrip(sample_repo: Path, tmp_path: Path):
    plan = _plan(sample_repo)
    md_path, json_path = save_plan(plan, tmp_path)
    loaded = load_plan(json_path)
    assert loaded.request == plan.request
    assert len(loaded.tasks) == len(plan.tasks)
    assert md_path.is_file()


def test_duplicate_task_ids_are_rejected():
    plan = Plan(
        request="test",
        planner_mode="deterministic",
        repo_root=".",
        generated_at="now",
        tasks=[
            Task("T1", "one", "do one"),
            Task("T1", "two", "do two"),
        ],
    )
    with pytest.raises(PlanValidationError, match="duplicate"):
        validate_plan(plan)


def test_unknown_dependency_is_rejected():
    plan = Plan(
        request="test",
        planner_mode="deterministic",
        repo_root=".",
        generated_at="now",
        tasks=[Task("T1", "one", "do one", dependencies=["T9"])],
    )
    with pytest.raises(PlanValidationError, match="unknown dependency"):
        validate_plan(plan)


def test_secret_relevant_file_is_rejected():
    plan = Plan(
        request="test",
        planner_mode="deterministic",
        repo_root=".",
        generated_at="now",
        tasks=[Task("T1", "one", "do one", relevant_files=[".env"])],
    )
    with pytest.raises(PlanValidationError, match="secret"):
        validate_plan(plan)


def test_too_many_tasks_are_rejected():
    tasks = [Task(f"T{i}", f"task {i}", f"do {i}") for i in range(6)]
    plan = Plan(
        request="test",
        planner_mode="deterministic",
        repo_root=".",
        generated_at="now",
        tasks=tasks,
    )
    with pytest.raises(PlanValidationError, match="maximum"):
        validate_plan(plan, max_tasks=5)
