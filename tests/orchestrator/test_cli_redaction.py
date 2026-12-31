"""Regression tests for CLI output redaction on all identified paths."""

from __future__ import annotations

import json
from pathlib import Path

from meru.cli import main
from meru.core.exceptions import MeruError
from meru.core.models import (
    AgentCapabilities,
    AgentInfo,
    GitSnapshot,
    RunReport,
    ScanResult,
)

SECRET = "sk-" + "a1B2" * 10


class _FakeRegistry:
    def __init__(self, *args, **kwargs):
        pass

    def detect_all(self):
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
                    json_output=True,
                    file_editing=True,
                    working_directory=True,
                    exit_codes=True,
                ),
                adapter_available=True,
                notes=f"token {SECRET}",
            )
        ]


def test_doctor_json_redacts_nested_keys_values_and_scan_error(
    tmp_path: Path, monkeypatch, capsys
):
    monkeypatch.setattr("meru.cli.AgentRegistry", _FakeRegistry)
    monkeypatch.setattr(
        "meru.cli.git_snapshot",
        lambda root: GitSnapshot(
            is_repo=True, branch="main", commit="abc123", dirty=False
        ),
    )
    monkeypatch.setattr(
        "meru.cli.scan_repository",
        lambda root, config: ScanResult(
            root=str(root),
            generated_at="now",
            languages={SECRET: 1, "python": 3},
            manifests=["requirements.txt"],
            tests=["tests/test_app.py"],
        ),
    )
    monkeypatch.setattr(
        "meru.cli.detect_verification_commands", lambda workspace, scan, config: []
    )

    code = main(["--root", str(tmp_path), "--json", "doctor"])
    assert code == 0
    raw = capsys.readouterr().out
    assert SECRET not in raw
    assert "[REDACTED]" in raw
    payload = json.loads(raw)
    assert payload["meru_version"] == "0.2.0"
    assert payload["project"]["languages"]["python"] == 3
    assert payload["project"]["languages"]["[REDACTED]"] == 1
    assert payload["project"]["manifests"] == ["requirements.txt"]
    assert payload["agents"][0]["version"] == "1.2.3"
    assert payload["agents"][0]["notes"] == "token [REDACTED]"

    def fail_scan(root, config):
        raise MeruError(f"cannot scan {SECRET}")

    monkeypatch.setattr("meru.cli.scan_repository", fail_scan)

    code = main(["--root", str(tmp_path), "doctor", "--json"])
    assert code == 0
    raw = capsys.readouterr().out
    assert SECRET not in raw
    payload = json.loads(raw)
    assert payload["project"]["scan_error"] == "cannot scan [REDACTED]"
    assert payload["project"]["manifests"] == []

    code = main(["--root", str(tmp_path), "doctor"])
    assert code == 0
    raw = capsys.readouterr().out
    assert SECRET not in raw
    assert "Scan warning: cannot scan [REDACTED]" in raw


def test_plan_json_redacts_nested_keys_values_and_paths(
    tmp_path: Path, monkeypatch, capsys
):
    class FakePlan:
        def to_dict(self):
            return {
                "request": f"fix {SECRET}",
                "planner_mode": "deterministic",
                "tasks": [
                    {"task_id": "T1", "description": f"handle {SECRET}"}
                ],
                "nested": {SECRET: f"value {SECRET}", "safe": "keep"},
            }

    class FakeConfig:
        def state_path(self, root):
            return Path(root) / ".meru"

    md_path = tmp_path / "PLAN.md"
    json_path = tmp_path / "plan.json"
    monkeypatch.setattr(
        "meru.cli._prepare_plan",
        lambda root, request, args: (FakeConfig(), FakePlan()),
    )
    monkeypatch.setattr(
        "meru.cli.save_plan", lambda plan, state: (md_path, json_path)
    )
    monkeypatch.setattr(
        "meru.cli.render_plan_markdown", lambda plan: f"# Plan\n{SECRET}\n"
    )

    code = main(
        [
            "--root",
            str(tmp_path),
            "plan",
            "fix something",
            "--output",
            str(tmp_path / f"{SECRET}.md"),
            "--json",
        ]
    )
    # FakeConfig/save_plan are mocked; the regular output path is replaced by
    # the output flag, whose secret-looking filename must also be redacted.
    assert code == 0
    raw = capsys.readouterr().out
    assert SECRET not in raw
    assert "[REDACTED]" in raw
    payload = json.loads(raw)
    assert payload["plan"]["planner_mode"] == "deterministic"
    assert payload["plan"]["nested"]["safe"] == "keep"
    assert payload["plan"]["nested"]["[REDACTED]"] == "value [REDACTED]"
    assert payload["plan"]["request"] == "fix [REDACTED]"
    assert SECRET not in payload["markdown"]

    code = main(["--root", str(tmp_path), "plan", "fix something"])
    assert code == 0
    raw = capsys.readouterr().out
    assert SECRET not in raw
    assert "[REDACTED]" in raw
    assert "PLAN" in raw
    assert "# Plan" in raw
    assert "Plan written to:" in raw
    assert str(md_path) in raw
    assert "Structured plan:" in raw
    assert str(json_path) in raw
    assert "Review the plan before running" in raw


def test_build_text_summary_rows_and_manual_work_are_redacted(
    tmp_path: Path, monkeypatch, capsys
):
    report = RunReport(
        run_id="20260101-000000-abcdef",
        request="demo",
        status="failed",
        started_at="now",
        finished_at="now",
        duration_seconds=0.1,
        repo_root=str(tmp_path),
        workspace_root=str(tmp_path),
        state_dir=str(tmp_path / ".meru"),
        worktree={
            "created": True,
            "path": f"/worktrees/{SECRET}",
            "branch": f"meru/{SECRET}",
        },
        environment={"failovers": [f"opencode failed with {SECRET}"]},
        warnings=[f"warning {SECRET}"],
        errors=[f"error {SECRET}"],
        manual_work=[f"Rotate leaked {SECRET}", "Review changes manually"],
    )

    class FakeOrchestrator:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, *args, **kwargs):
            return report

    monkeypatch.setattr("meru.cli.Orchestrator", FakeOrchestrator)

    code = main(["--root", str(tmp_path), "build", "demo task", "--yes"])
    assert code == 1
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert SECRET not in combined
    assert "[REDACTED]" in combined
    assert "SUMMARY" in captured.out
    assert "WORKTREE" in captured.out
    assert "FAILOVER" in captured.out
    assert "NEXT STEPS" in captured.out
    assert "Review changes manually" in captured.out


def test_build_json_redacts_nested_dict_keys_and_exception_paths(
    tmp_path: Path, monkeypatch, capsys
):
    report = RunReport(
        run_id="20260101-000000-abcdef",
        request="demo",
        status="failed",
        started_at="now",
        finished_at="now",
        duration_seconds=0.1,
        repo_root=str(tmp_path),
        workspace_root=str(tmp_path),
        state_dir=str(tmp_path / ".meru"),
        environment={SECRET: f"value {SECRET}", "failovers": [SECRET]},
    )

    class FakeOrchestrator:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, *args, **kwargs):
            return report

    monkeypatch.setattr("meru.cli.Orchestrator", FakeOrchestrator)
    code = main(["--root", str(tmp_path), "build", "demo", "--yes", "--json"])
    assert code == 1
    raw = capsys.readouterr().out
    assert SECRET not in raw
    payload = json.loads(raw)
    assert payload["environment"]["[REDACTED]"] == "value [REDACTED]"
    assert payload["environment"]["failovers"] == ["[REDACTED]"]

    class RaisingOrchestrator:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, *args, **kwargs):
            raise MeruError(f"provider failed with {SECRET}")

    monkeypatch.setattr("meru.cli.Orchestrator", RaisingOrchestrator)
    for argv in (
        ["--root", str(tmp_path), "build", "demo", "--yes"],
        ["--root", str(tmp_path), "--json", "build", "demo", "--yes"],
    ):
        code = main(argv)
        assert code == 1
        captured = capsys.readouterr()
        combined = captured.out + captured.err
        assert SECRET not in combined
        assert "provider failed with [REDACTED]" in captured.err
