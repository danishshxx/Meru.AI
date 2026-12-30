from __future__ import annotations

import sys
from pathlib import Path

import pytest

from meru.config import MeruConfig
from meru.core.exceptions import PlanValidationError
from meru.core.models import Plan, Task
from meru.orchestration.orchestrator import Orchestrator
from meru.workspace.git_utils import remove_worktree

from .conftest import FakeAdapter, FakeRegistry, make_git_repo


def _config(verification: list[list[str]], **overrides) -> MeruConfig:
    values = dict(
        state_dir=".meru",
        use_worktree=False,
        verification_commands=verification,
        agent_timeout_seconds=20,
        verification_timeout_seconds=20,
        max_retries=2,
    )
    values.update(overrides)
    return MeruConfig(**values)


def test_successful_run_executes_and_verifies(sample_repo: Path):
    adapter = FakeAdapter(lambda work: (work / "changed.txt").write_text("done\n", encoding="utf-8"))
    registry = FakeRegistry(adapter)
    config = _config(
        [[sys.executable, "-c", "import pathlib,sys; sys.exit(0 if pathlib.Path('changed.txt').exists() else 1)"]]
    )
    orchestrator = Orchestrator(sample_repo, config=config, registry=registry)
    report = orchestrator.run("create changed.txt", approve=lambda request: True)
    assert report.status == "success"
    assert (sample_repo / "changed.txt").read_text(encoding="utf-8") == "done\n"
    assert "changed.txt" in report.files_changed
    assert not any(path.startswith(".meru") for path in report.files_changed)
    assert report.git_after is not None
    assert not any(path.startswith(".meru") for path in report.git_after.changed_files)
    for task in report.task_runs:
        for attempt in task.attempts:
            assert not any(path.startswith(".meru") for path in attempt.files_changed)
    assert report.verification is not None and report.verification.ok
    assert adapter.calls
    assert (sample_repo / ".meru" / "last_report.md").is_file()


def test_state_directory_is_filtered_from_git_changes(tmp_path: Path):
    repo = make_git_repo(tmp_path / "gitrepo")
    adapter = FakeAdapter(lambda work: (work / "changed.txt").write_text("done\n", encoding="utf-8"))
    orchestrator = Orchestrator(
        repo,
        config=_config([[sys.executable, "-c", "pass"]]),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("create changed.txt", approve=lambda request: True)
    assert report.status == "success"
    assert "changed.txt" in report.files_changed
    assert not any(path.startswith(".meru") for path in report.files_changed)
    assert report.git_after is not None
    assert not any(path.startswith(".meru") for path in report.git_after.changed_files)
    for task in report.task_runs:
        for attempt in task.attempts:
            assert not any(path.startswith(".meru") for path in attempt.files_changed)
            assert attempt.git_after is not None
            assert not any(
                path.startswith(".meru") for path in attempt.git_after.changed_files
            )


def test_approval_denial_prevents_execution(sample_repo: Path):
    adapter = FakeAdapter()
    orchestrator = Orchestrator(
        sample_repo,
        config=_config([[sys.executable, "-c", "pass"]]),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("do nothing", approve=lambda request: False)
    assert report.status == "aborted"
    assert adapter.calls == []
    assert any("not approved" in error for error in report.errors)


def test_retry_limit_is_enforced(sample_repo: Path):
    adapter = FakeAdapter()
    orchestrator = Orchestrator(
        sample_repo,
        config=_config([[sys.executable, "-c", "import sys; sys.exit(1)"]]),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("fail repeatedly", approve=lambda request: True)
    assert report.status == "failed"
    assert len(adapter.calls) == 3  # initial attempt + exactly two retries
    assert report.retries_used == 2
    first_task = report.task_runs[0]
    assert len(first_task.attempts) == 3


def test_secret_file_modification_is_a_policy_violation(sample_repo: Path):
    def overwrite_env(work: Path) -> None:
        (work / ".env").write_text("LEAKED=1\n", encoding="utf-8")

    adapter = FakeAdapter(overwrite_env)
    orchestrator = Orchestrator(
        sample_repo,
        config=_config([[sys.executable, "-c", "pass"]]),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("edit env", approve=lambda request: True)
    assert report.status == "failed"
    assert any("secret file" in error.lower() for error in report.errors)


def test_dirty_in_place_workspace_is_blocked(tmp_path: Path):
    repo = make_git_repo(tmp_path / "gitrepo", dirty=True)
    adapter = FakeAdapter()
    orchestrator = Orchestrator(
        repo,
        config=_config([[sys.executable, "-c", "pass"]]),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("change something", approve=lambda request: True)
    assert report.status == "blocked"
    assert adapter.calls == []
    assert any("uncommitted changes" in error.lower() for error in report.errors)


def test_worktree_isolates_changes_from_original_checkout(tmp_path: Path):
    repo = make_git_repo(tmp_path / "gitrepo")
    adapter = FakeAdapter(lambda work: (work / "new.txt").write_text("worktree\n", encoding="utf-8"))
    orchestrator = Orchestrator(
        repo,
        config=_config([[sys.executable, "-c", "pass"]], use_worktree=True),
        registry=FakeRegistry(adapter),
    )
    report = None
    try:
        report = orchestrator.run("create new.txt", approve=lambda request: True)
        assert report.status == "success"
        assert report.worktree is not None and report.worktree["created"] is True
        worktree_path = Path(report.worktree["path"])
        assert (worktree_path / "new.txt").is_file()
        assert not (repo / "new.txt").exists()
        assert (repo / "README.md").read_text(encoding="utf-8") == "# Git demo\n"
    finally:
        if report and report.worktree and report.worktree.get("created"):
            remove_worktree(repo, Path(report.worktree["path"]))


def test_verification_unavailable_is_reported_as_unverified(sample_repo: Path, monkeypatch):
    # Simulate a project with no installed test runner so detection is
    # deterministic on every platform and interpreter.
    monkeypatch.setattr("meru.orchestration.verifier._module_available", lambda *args: False)
    adapter = FakeAdapter(lambda work: (work / "changed.txt").write_text("done\n", encoding="utf-8"))
    orchestrator = Orchestrator(
        sample_repo,
        config=_config([]),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("create changed.txt", approve=lambda request: True)
    assert report.status == "success_unverified"
    assert report.verification is None or not report.verification.available


def test_worktree_failure_is_blocked_instead_of_running_in_place(tmp_path: Path, monkeypatch):
    repo = make_git_repo(tmp_path / "gitrepo")
    adapter = FakeAdapter(lambda work: (work / "changed.txt").write_text("x\n", encoding="utf-8"))
    monkeypatch.setattr(
        "meru.orchestration.orchestrator.create_worktree",
        lambda *args, **kwargs: (False, "simulated worktree failure"),
    )
    orchestrator = Orchestrator(
        repo,
        config=_config([[sys.executable, "-c", "pass"]], use_worktree=True),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("change something", approve=lambda request: True)
    assert report.status == "blocked"
    assert adapter.calls == []
    assert any("worktree" in error.lower() for error in report.errors)
    assert any("--no-worktree" in error for error in report.errors)
    assert not (repo / "changed.txt").exists()


def test_non_git_repo_with_worktree_required_is_blocked(sample_repo: Path):
    adapter = FakeAdapter()
    orchestrator = Orchestrator(
        sample_repo,
        config=_config([[sys.executable, "-c", "pass"]], use_worktree=True),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("change something", approve=lambda request: True)
    assert report.status == "blocked"
    assert adapter.calls == []
    assert any("worktree" in error.lower() for error in report.errors)


def test_unborn_git_repo_with_worktree_is_blocked_with_actionable_message(tmp_path: Path):
    import subprocess

    repo = tmp_path / "newrepo"
    repo.mkdir()
    (repo / "README.md").write_text("# New project\n", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(repo), "init", "-q"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    adapter = FakeAdapter()
    orchestrator = Orchestrator(
        repo,
        config=_config([[sys.executable, "-c", "pass"]], use_worktree=True),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("change something", approve=lambda request: True)
    assert report.status == "blocked"
    assert adapter.calls == []
    joined = "\n".join(report.errors).lower()
    assert "initial commit" in joined
    assert "unborn" in joined or "no initial commit" in joined
    assert "git commit" in joined
    assert "--no-worktree" in joined


def test_unborn_git_repo_with_explicit_no_worktree_runs_in_place(tmp_path: Path):
    import subprocess

    repo = tmp_path / "newrepo"
    repo.mkdir()
    (repo / "README.md").write_text("# New project\n", encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(repo), "init", "-q"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    adapter = FakeAdapter(
        lambda work: (work / "changed.txt").write_text("done\n", encoding="utf-8")
    )
    orchestrator = Orchestrator(
        repo,
        config=_config([[sys.executable, "-c", "pass"]], use_worktree=True),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run(
        "create changed.txt",
        approve=lambda request: True,
        no_worktree=True,
        allow_dirty=True,
    )
    assert report.status == "success"
    assert report.worktree is None
    assert (repo / "changed.txt").is_file()


def test_explicit_no_worktree_still_runs_in_place(tmp_path: Path):
    repo = make_git_repo(tmp_path / "gitrepo")
    adapter = FakeAdapter(lambda work: (work / "changed.txt").write_text("done\n", encoding="utf-8"))
    orchestrator = Orchestrator(
        repo,
        config=_config([[sys.executable, "-c", "pass"]], use_worktree=True),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run(
        "create changed.txt",
        approve=lambda request: True,
        no_worktree=True,
    )
    assert report.status == "success"
    assert report.worktree is None
    assert (repo / "changed.txt").is_file()


def test_prompt_path_guard_rejects_traversal_and_invalid_task_ids(tmp_path: Path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    for task_id in ("../escape", "T1/../../escape", "T.1", "T1\n"):
        with pytest.raises(PlanValidationError):
            Orchestrator._prompt_path(run_dir, task_id, 1)


def test_prompt_path_guard_rejects_symlink_escape(tmp_path: Path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    prompts = run_dir / "prompts"
    try:
        prompts.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    with pytest.raises(PlanValidationError):
        Orchestrator._prompt_path(run_dir, "T1", 1)


def test_orchestrator_revalidates_unsafe_task_id_before_writing_prompt(
    sample_repo: Path, monkeypatch
):
    malicious_plan = Plan(
        request="unsafe",
        planner_mode="manual",
        repo_root=str(sample_repo),
        generated_at="now",
        tasks=[Task("../../escape", "bad task", "escape prompts directory")],
    )
    monkeypatch.setattr(
        "meru.orchestration.orchestrator.load_plan",
        lambda *args, **kwargs: malicious_plan,
    )
    monkeypatch.setattr(
        "meru.orchestration.orchestrator.validate_plan",
        lambda *args, **kwargs: None,
    )
    adapter = FakeAdapter()
    orchestrator = Orchestrator(
        sample_repo,
        config=_config([[sys.executable, "-c", "pass"]]),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run(
        "unsafe plan",
        approve=lambda request: True,
        plan_path="ignored.json",
    )
    assert report.status == "blocked"
    assert adapter.calls == []
    assert any("task_id" in error for error in report.errors)
    assert not list((sample_repo / ".meru").rglob("*escape*"))
