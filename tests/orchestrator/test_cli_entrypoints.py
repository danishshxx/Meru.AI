from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from meru.cli import build_parser, main
from meru.core.models import (
    AgentExecutionResult,
    AttemptRecord,
    CommandResult,
    RunReport,
    Task,
    TaskRun,
    VerificationResult,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_cli_parser_program_name():
    parser = build_parser()
    assert parser.prog == "meru"


def test_python_dash_m_entrypoint_help():
    # This is the cross-platform invocation that works even before the
    # ``meru`` console script has been installed.
    result = subprocess.run(
        [sys.executable, "-m", "meru", "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "doctor" in result.stdout
    assert "build" in result.stdout
    assert "report" in result.stdout


def test_console_script_exists_after_install():
    # The editable install exposes ``meru`` as a console script next to the
    # running interpreter. If the suite is run from a source checkout before
    # installation, skip instead of failing for an environment reason.
    import shutil

    candidates = [
        Path(sys.executable).with_name("meru.exe"),
        Path(sys.executable).with_name("meru"),
    ]
    executable = next((str(path) for path in candidates if path.is_file()), None)
    if executable is None:
        executable = shutil.which("meru")
    if executable is None:
        import pytest

        pytest.skip("meru console script is not installed in this environment")
    result = subprocess.run(
        [executable, "--help"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "doctor" in result.stdout


def test_build_json_redacts_secrets_and_keeps_json_keys(tmp_path: Path, monkeypatch, capsys):
    secret = "sk-" + "a1B2" * 10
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
        errors=[f"leaked {secret}"],
        warnings=[f"warned {secret}"],
        task_runs=[
            TaskRun(
                task=Task("T1", "desc", "obj"),
                status="failed",
                attempts=[
                    AttemptRecord(
                        number=1,
                        started_at="now",
                        duration_seconds=0.1,
                        agent_result=AgentExecutionResult(
                            agent="fake",
                            ok=True,
                            exit_code=0,
                            stdout=secret,
                            stderr=f"stderr {secret}",
                            final_output=secret,
                        ),
                        verification=VerificationResult(
                            ok=False,
                            available=True,
                            commands=[
                                CommandResult(
                                    argv=["pytest"],
                                    cwd=str(tmp_path),
                                    exit_code=1,
                                    stdout=f"out {secret}",
                                    stderr=f"err {secret}",
                                )
                            ],
                        ),
                    )
                ],
            )
        ],
    )

    class FakeOrchestrator:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, *args, **kwargs):
            return report

    monkeypatch.setattr("meru.cli.Orchestrator", FakeOrchestrator)
    code = main(["--root", str(tmp_path), "build", "demo task", "--yes", "--json"])
    assert code == 1
    out = capsys.readouterr().out
    assert secret not in out
    payload = json.loads(out)
    assert payload["status"] == "failed"
    assert payload["errors"][0] == "leaked [REDACTED]"
    attempt = payload["task_runs"][0]["attempts"][0]
    assert attempt["agent_result"]["stdout"] == "[REDACTED]"
    assert attempt["verification"]["commands"][0]["stdout"] == "out [REDACTED]"


def test_report_run_rejects_invalid_format(tmp_path: Path, capsys):
    code = main(["--root", str(tmp_path), "report", "--run", "../outside"])
    assert code != 0
    captured = capsys.readouterr()
    assert "invalid run ID" in captured.err


def test_report_run_rejects_traversal_and_invalid_generated_ids(tmp_path: Path, capsys):
    for bad_run_id in (
        "../outside",
        "20260101-120000-abcdef/../../escape",
        "20260101-120000-ABCDEF",
        "not-a-run",
    ):
        code = main(["--root", str(tmp_path), "report", "--run", bad_run_id])
        assert code != 0, bad_run_id
        captured = capsys.readouterr()
        assert "invalid run ID" in (captured.err + captured.out)


def test_report_run_accepts_valid_generated_format(tmp_path: Path, capsys):
    run_id = "20260101-120000-abcdef"
    run_dir = tmp_path / ".meru" / "runs" / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "report.json").write_text('{"run_id": "ok"}\n', encoding="utf-8")
    code = main(["--root", str(tmp_path), "report", "--run", run_id, "--json"])
    assert code == 0
    assert json.loads(capsys.readouterr().out)["run_id"] == "ok"


def test_report_run_rejects_symlink_escape(tmp_path: Path, capsys):
    run_id = "20260101-120000-abcdef"
    runs_root = tmp_path / ".meru" / "runs"
    runs_root.mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "report.json").write_text('{"escape": true}\n', encoding="utf-8")
    try:
        (runs_root / run_id).symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    code = main(["--root", str(tmp_path), "report", "--run", run_id, "--json"])
    assert code != 0
    captured = capsys.readouterr()
    assert "escapes" in captured.err


def test_json_flag_parses_before_and_after_every_subcommand():
    parser = build_parser()
    pairs = [
        (["--json", "doctor"], ["doctor", "--json"]),
        (["--json", "init"], ["init", "--json"]),
        (["--json", "scan"], ["scan", "--json"]),
        (["--json", "plan", "add tests"], ["plan", "add tests", "--json"]),
        (["--json", "build", "task"], ["build", "task", "--json"]),
        (["--json", "report"], ["report", "--json"]),
    ]
    for before, after in pairs:
        assert parser.parse_args(before).json is True
        assert parser.parse_args(after).json is True
    assert parser.parse_args(["doctor"]).json is False


def test_json_flag_works_before_and_after_subcommand(tmp_path: Path, monkeypatch, capsys):
    report = RunReport(
        run_id="20260101-000000-abcdef",
        request="demo task",
        status="success",
        started_at="now",
        finished_at="now",
        duration_seconds=0.1,
        repo_root=str(tmp_path),
        workspace_root=str(tmp_path),
        state_dir=str(tmp_path / ".meru"),
    )

    class FakeOrchestrator:
        def __init__(self, *args, **kwargs):
            pass

        def run(self, *args, **kwargs):
            return report

    monkeypatch.setattr("meru.cli.Orchestrator", FakeOrchestrator)

    run_id = "20260101-120000-abcdef"
    run_dir = tmp_path / ".meru" / "runs" / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "report.json").write_text('{"run_id": "ok"}\n', encoding="utf-8")

    root = str(tmp_path)
    invocations = {
        "doctor": (
            ["--root", root, "--json", "doctor"],
            ["--root", root, "doctor", "--json"],
        ),
        "plan": (
            ["--root", root, "--json", "plan", "add tests"],
            ["--root", root, "plan", "add tests", "--json"],
        ),
        "build": (
            ["--root", root, "--json", "build", "demo task", "--yes"],
            ["--root", root, "build", "demo task", "--yes", "--json"],
        ),
        "report": (
            ["--root", root, "--json", "report", "--run", run_id],
            ["--root", root, "report", "--run", run_id, "--json"],
        ),
    }
    for name, variants in invocations.items():
        for argv in variants:
            code = main(argv)
            assert code == 0, f"{name} failed for {argv}"
            payload = json.loads(capsys.readouterr().out)
            assert isinstance(payload, dict)
            if name == "doctor":
                assert payload["meru_version"]
                assert Path(payload["root"]) == tmp_path.resolve()
            elif name == "plan":
                assert "plan" in payload and "markdown" in payload
            elif name == "build":
                assert payload["status"] == "success"
            elif name == "report":
                assert payload == {"run_id": "ok"}
