from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from meru.cli import build_parser, main
from meru.config import MeruConfig
from meru.reporting.diff_view import collect_run_diff
from meru.ui import launcher
from meru.ui.launcher import parse_command
from meru.workspace.git_utils import (
    build_diff_for_paths,
    git_review_diff,
    git_review_stat,
    worktree_base,
)

from .conftest import make_git_repo

REPO_ROOT = Path(__file__).resolve().parents[2]
SECRET = "sk-" + "a1B2" * 10
RUN_ID = "20260101-120000-abcdef"
RUN_ID_2 = "20260102-120000-abcdef"


def _make_run(
    root: Path,
    run_id: str,
    *,
    workspace_root: Path | None = None,
    worktree: dict | None = None,
    files_changed: list[str] | None = None,
) -> Path:
    run_dir = root / ".meru" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_id": run_id,
        "workspace_root": str(workspace_root or root),
        "worktree": worktree,
        "files_changed": files_changed or [],
    }
    (run_dir / "report.json").write_text(json.dumps(payload), encoding="utf-8")
    return run_dir


def test_diff_parser_supports_run_stat_and_json():
    parser = build_parser()
    args = parser.parse_args(["diff", "--stat", "--run", RUN_ID, "--json"])
    assert args.command == "diff"
    assert args.stat is True
    assert args.run == RUN_ID
    assert args.json is True

    assert parser.parse_args(["--json", "diff"]).json is True
    assert parser.parse_args(["diff", "--json"]).json is True
    assert parser.parse_args(["diff"]).json is False
    assert parser.parse_args(["diff"]).stat is False
    assert parser.parse_args(["diff"]).run is None
    assert parse_command("/diff").kind == "action"
    assert parse_command("/diff").value == "diff"


def test_cli_diff_shows_redacted_status_and_patch(tmp_path: Path, capsys):
    repo = make_git_repo(tmp_path / "repo")
    _make_run(repo, RUN_ID)
    (repo / "README.md").write_text(
        f"# Git demo\n\nOPENAI_API_KEY={SECRET}\n", encoding="utf-8"
    )
    (repo / "new_file.txt").write_text(
        f"token = {SECRET}\nhello\n", encoding="utf-8"
    )

    code = main(["--root", str(repo), "diff"])
    assert code == 0
    out = capsys.readouterr().out
    assert "DIFF" in out
    assert RUN_ID in out
    assert "Status:" in out
    assert "README.md" in out
    assert "new_file.txt" in out
    assert SECRET not in out
    assert "[REDACTED]" in out
    assert "in-place" in out
    assert "No uncommitted changes" not in out


def test_cli_diff_selects_latest_and_specific_worktree_run(
    tmp_path: Path, capsys, monkeypatch
):
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path / "tmp"))
    repo = make_git_repo(tmp_path / "repo")
    old_wt = make_git_repo(worktree_base(repo) / "old_wt")
    new_wt = make_git_repo(worktree_base(repo) / "new_wt")
    old_dir = _make_run(
        repo,
        RUN_ID,
        workspace_root=old_wt,
        worktree={"path": str(old_wt), "branch": "meru/old", "created": True},
    )
    new_dir = _make_run(
        repo,
        RUN_ID_2,
        workspace_root=new_wt,
        worktree={"path": str(new_wt), "branch": "meru/new", "created": True},
    )
    os.utime(old_dir / "report.json", (1_700_000_000, 1_700_000_000))
    os.utime(new_dir / "report.json", (1_700_001_000, 1_700_001_000))
    (old_wt / "old_only.txt").write_text("old change\n", encoding="utf-8")
    (new_wt / "new_only.txt").write_text("new change\n", encoding="utf-8")

    code = main(["--root", str(repo), "diff", "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["run_id"] == RUN_ID_2
    assert payload["is_worktree"] is True
    assert Path(payload["workspace_root"]) == new_wt.resolve()
    assert "new_only.txt" in payload["diff"]
    assert "old_only.txt" not in payload["diff"]

    code = main(["--root", str(repo), "diff", "--run", RUN_ID, "--json"])
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["run_id"] == RUN_ID
    assert Path(payload["workspace_root"]) == old_wt.resolve()
    assert "old_only.txt" in payload["diff"]
    assert "new_only.txt" not in payload["diff"]


def test_cli_diff_stat_and_json_variants_are_redacted(tmp_path: Path, capsys):
    repo = make_git_repo(tmp_path / "repo")
    _make_run(repo, RUN_ID)
    (repo / "README.md").write_text(
        f"# changed\nsecret={SECRET}\n", encoding="utf-8"
    )
    (repo / "untracked.txt").write_text(
        f"one {SECRET}\ntwo\n", encoding="utf-8"
    )

    code = main(["--root", str(repo), "diff", "--stat"])
    assert code == 0
    out = capsys.readouterr().out
    assert "DIFF" in out
    assert "README.md" in out
    assert "untracked.txt" in out
    assert "@@" not in out
    assert SECRET not in out

    for argv in (
        ["--root", str(repo), "--json", "diff", "--stat"],
        ["--root", str(repo), "diff", "--stat", "--json"],
        ["--root", str(repo), "--json", "diff"],
        ["--root", str(repo), "diff", "--json"],
    ):
        code = main(argv)
        assert code == 0, argv
        raw = capsys.readouterr().out
        assert SECRET not in raw
        payload = json.loads(raw)
        assert payload["ok"] is True
        assert payload["run_id"] == RUN_ID
        assert Path(payload["workspace_root"]) == repo
        assert payload["is_worktree"] is False
        assert "README.md" in payload["stat"]
        assert "untracked.txt" in payload["stat"]
        assert SECRET not in payload["diff"]
        assert "[REDACTED]" in payload["diff"]
        if "--stat" in argv:
            assert payload["mode"] == "stat"
        else:
            assert payload["mode"] == "diff"


def test_cli_diff_in_place_clean_workspace_message(tmp_path: Path, capsys):
    repo = make_git_repo(tmp_path / "repo")
    _make_run(repo, RUN_ID)
    code = main(["--root", str(repo), "diff"])
    assert code == 0
    out = capsys.readouterr().out
    assert "in-place" in out
    assert "No uncommitted changes." in out


def test_cli_diff_removed_worktree_and_no_runs_clean_messages(
    tmp_path: Path, capsys, monkeypatch
):
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path / "tmp"))
    repo = make_git_repo(tmp_path / "repo")

    code = main(["--root", str(repo), "diff"])
    assert code != 0
    captured = capsys.readouterr()
    assert "No runs found" in captured.err
    assert "Traceback" not in captured.err

    missing = worktree_base(repo) / "gone_worktree"
    _make_run(
        repo,
        RUN_ID,
        workspace_root=missing,
        worktree={"path": str(missing), "branch": "meru/gone", "created": True},
    )

    code = main(["--root", str(repo), "diff", "--run", RUN_ID])
    assert code != 0
    captured = capsys.readouterr()
    assert "Worktree for run" in captured.err
    assert "no longer exists" in captured.err
    assert "Traceback" not in captured.err

    code = main(["--root", str(repo), "diff", "--run", RUN_ID, "--json"])
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is False
    assert payload["run_id"] == RUN_ID
    assert "no longer exists" in payload["message"]


def test_cli_diff_rejects_invalid_run_id_and_symlink_escape(tmp_path: Path, capsys):
    repo = make_git_repo(tmp_path / "repo")

    code = main(["--root", str(repo), "diff", "--run", "../outside"])
    assert code != 0
    captured = capsys.readouterr()
    assert "invalid run ID" in captured.err

    runs_root = repo / ".meru" / "runs"
    runs_root.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside_run"
    outside.mkdir()
    (outside / "report.json").write_text(
        json.dumps({"run_id": RUN_ID, "workspace_root": str(repo)}),
        encoding="utf-8",
    )
    try:
        (runs_root / RUN_ID).symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")

    code = main(["--root", str(repo), "diff", "--run", RUN_ID, "--json"])
    assert code != 0
    captured = capsys.readouterr()
    assert "escapes" in captured.err


def test_collect_run_diff_returns_structured_error_for_invalid_run(tmp_path: Path):
    repo = make_git_repo(tmp_path / "repo")
    payload = collect_run_diff(repo, run_id="../outside")
    assert payload["ok"] is False
    assert "invalid run ID" in payload["message"]
    assert payload["available"] is False


def test_diff_json_never_imports_textual(tmp_path: Path):
    repo = make_git_repo(tmp_path / "repo")
    _make_run(repo, RUN_ID)
    (repo / "changed.txt").write_text("hello\n", encoding="utf-8")
    script = r"""
import contextlib
import io
import json
import sys
from meru.cli import main

buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    code = main(["--root", sys.argv[1], "--json", "diff"])
payload = json.loads(buf.getvalue())
print(json.dumps({
    "code": code,
    "textual": "textual" in sys.modules,
    "tui": "meru.ui.tui" in sys.modules,
    "ok": payload.get("ok"),
    "run_id": payload.get("run_id"),
}))
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(repo)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload == {
        "code": 0,
        "textual": False,
        "tui": False,
        "ok": True,
        "run_id": RUN_ID,
    }


def test_launcher_routes_diff_action_with_defaults(monkeypatch, tmp_path: Path):
    from meru.ui import Console

    calls = {}

    def fake_diff(args):
        calls["run"] = args.run
        calls["stat"] = args.stat
        calls["json"] = args.json
        return 0

    monkeypatch.setattr("meru.cli.cmd_diff", fake_diff)
    monkeypatch.setattr(launcher, "_default_verify_command", lambda session: "none")
    console = Console(stream=io.StringIO(), error_stream=io.StringIO(), force_color=False)
    lines = iter(["/diff", "/exit"])
    code = launcher.run_launcher(
        tmp_path, console, input_func=lambda _prompt="": next(lines), agents=[]
    )
    assert code == 0
    assert calls == {"run": None, "stat": False, "json": False}


def test_tui_actions_diff_text_uses_redacted_latest_run(tmp_path: Path):
    pytest.importorskip("textual")
    from meru.ui.tui import TuiActions

    repo = make_git_repo(tmp_path / "repo")
    _make_run(repo, RUN_ID)
    (repo / "README.md").write_text(
        f"# changed\nOPENAI_API_KEY={SECRET}\n", encoding="utf-8"
    )
    actions = TuiActions(repo)
    text = actions.diff_text()
    assert RUN_ID in text
    assert "README.md" in text
    assert SECRET not in text
    assert "[REDACTED]" in text


# ---------------------------------------------------------------------------
# Audit regressions: path/symlink escapes, worktree containment, custom state
# filtering, non-UTF8 metadata, and redacted error output
# ---------------------------------------------------------------------------


def test_diff_builders_reject_traversal_drive_and_absolute_paths(tmp_path: Path):
    repo = make_git_repo(tmp_path / "repo")
    outside = tmp_path / "outside_secret.py"
    outside.write_text(f"TOKEN = '{SECRET}'\n", encoding="utf-8")
    unsafe_paths = [
        "../outside_secret.py",
        "nested/../../outside_secret.py",
        "C:/outside_secret.py",
        r"C:\outside_secret.py",
        "/outside_secret.py",
        r"\outside_secret.py",
        str(outside),
    ]
    assert build_diff_for_paths(repo, unsafe_paths) == ""
    diff = git_review_diff(repo)
    stat = git_review_stat(repo)
    assert SECRET not in diff
    assert SECRET not in stat


def test_diff_builders_skip_symlinked_files(tmp_path: Path):
    repo = make_git_repo(tmp_path / "repo")
    outside = tmp_path / "outside_secret.py"
    outside.write_text(f"TOKEN = '{SECRET}'\n", encoding="utf-8")
    link = repo / "link.py"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")

    assert build_diff_for_paths(repo, ["link.py"]) == ""
    diff = git_review_diff(repo)
    stat = git_review_stat(repo)
    assert SECRET not in diff
    assert SECRET not in stat
    assert "link.py" not in diff
    assert "link.py" not in stat


def test_collect_run_diff_custom_state_dir_filters_status_diff_and_stat(tmp_path: Path):
    repo = make_git_repo(tmp_path / "repo")
    config_path = repo / ".meru" / "config.json"
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps({"state_dir": "custom_state"}), encoding="utf-8")
    subprocess.run(
        ["git", "-C", str(repo), "add", ".meru/config.json"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    subprocess.run(
        ["git", "-C", str(repo), "commit", "-q", "-m", "config"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    run_dir = repo / "custom_state" / "runs" / RUN_ID
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "report.json").write_text(
        json.dumps(
            {
                "run_id": RUN_ID,
                "workspace_root": str(repo),
                "worktree": None,
                "files_changed": [],
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "leaked.txt").write_text(f"state {SECRET}\n", encoding="utf-8")
    (repo / "real_change.txt").write_text("real change\n", encoding="utf-8")

    payload = collect_run_diff(repo)
    assert payload["ok"] is True, payload
    assert payload["run_id"] == RUN_ID
    assert "real_change.txt" in payload["diff"]
    assert "real_change.txt" in payload["stat"]
    assert "real_change.txt" in payload["status"]
    for field in ("status", "diff", "stat"):
        assert "custom_state" not in payload[field], field
        assert SECRET not in payload[field], field


def test_collect_run_diff_rejects_foreign_worktree_and_respects_overrides(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path / "tmp"))
    repo = make_git_repo(tmp_path / "repo")
    base = worktree_base(repo)

    foreign = make_git_repo(tmp_path / "foreign")
    _make_run(
        repo,
        RUN_ID,
        workspace_root=foreign,
        worktree={"path": str(foreign), "branch": "meru/foreign", "created": True},
    )
    payload = collect_run_diff(repo, run_id=RUN_ID)
    assert payload["ok"] is False
    assert "outside the allowed Meru worktree directory" in payload["message"]

    # The worktree base itself must not be accepted as a workspace root.
    _make_run(
        repo,
        RUN_ID_2,
        workspace_root=base,
        worktree={"path": str(base), "branch": "meru/base", "created": True},
    )
    payload = collect_run_diff(repo, run_id=RUN_ID_2)
    assert payload["ok"] is False
    assert "outside the allowed Meru worktree directory" in payload["message"]

    family = tmp_path / "family"
    custom_wt = make_git_repo(family / "wt")
    run_dir = _make_run(
        repo,
        "20260103-120000-abcdef",
        workspace_root=custom_wt,
        worktree={"path": str(custom_wt), "branch": "meru/custom", "created": True},
    )
    run_id = run_dir.name
    payload = collect_run_diff(repo, run_id=run_id)
    assert payload["ok"] is False
    payload = collect_run_diff(
        repo, run_id=run_id, allowed_worktree_roots=[family]
    )
    assert payload["ok"] is True, payload
    assert Path(payload["workspace_root"]) == custom_wt.resolve()


def test_collect_run_diff_rejects_symlinked_report_and_runs_dir(tmp_path: Path):
    repo = make_git_repo(tmp_path / "repo")
    run_dir = _make_run(repo, RUN_ID)
    outside_report = tmp_path / "outside_report.json"
    outside_report.write_text(
        json.dumps({"run_id": RUN_ID, "workspace_root": str(repo)}),
        encoding="utf-8",
    )
    report_path = run_dir / "report.json"
    report_path.unlink()
    try:
        report_path.symlink_to(outside_report)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    payload = collect_run_diff(repo, run_id=RUN_ID)
    assert payload["ok"] is False
    assert "metadata path escapes" in payload["message"]

    repo2 = make_git_repo(tmp_path / "repo2")
    (repo2 / ".meru").mkdir(parents=True, exist_ok=True)
    outside_runs = tmp_path / "outside_runs"
    outside_runs.mkdir()
    try:
        (repo2 / ".meru" / "runs").symlink_to(outside_runs, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    payload = collect_run_diff(repo2, run_id=RUN_ID)
    assert payload["ok"] is False
    assert "escapes the state directory" in payload["message"]


def test_collect_run_diff_handles_non_utf8_report_json(tmp_path: Path):
    repo = make_git_repo(tmp_path / "repo")
    run_dir = repo / ".meru" / "runs" / RUN_ID
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "report.json").write_bytes(b"\xff\xfe\x80\x81")
    payload = collect_run_diff(repo, run_id=RUN_ID)
    assert payload["ok"] is False
    assert "Cannot read run metadata" in payload["message"]
    assert payload["available"] is False


def test_latest_run_ignores_invalid_directory_names(tmp_path: Path):
    repo = make_git_repo(tmp_path / "repo")
    valid_dir = _make_run(repo, RUN_ID)
    invalid_dir = repo / ".meru" / "runs" / f"not-a-run-{SECRET}"
    invalid_dir.mkdir(parents=True, exist_ok=True)
    (invalid_dir / "report.json").write_text(
        json.dumps({"run_id": "bad", "workspace_root": str(repo)}),
        encoding="utf-8",
    )
    os.utime(valid_dir / "report.json", (1_700_000_000, 1_700_000_000))
    os.utime(invalid_dir / "report.json", (1_800_000_000, 1_800_000_000))
    payload = collect_run_diff(repo)
    assert payload["ok"] is True
    assert payload["run_id"] == RUN_ID
    assert SECRET not in json.dumps(payload)


def test_collect_run_diff_redacts_error_payload_cli_and_tui(
    tmp_path: Path, capsys, monkeypatch
):
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_path / "tmp"))
    repo = make_git_repo(tmp_path / "repo")
    missing = worktree_base(repo) / f"gone-{SECRET}"
    _make_run(
        repo,
        RUN_ID,
        workspace_root=missing,
        worktree={"path": str(missing), "branch": "meru/gone", "created": True},
    )

    payload = collect_run_diff(repo, run_id=RUN_ID)
    assert payload["ok"] is False
    assert SECRET not in json.dumps(payload)
    assert "[REDACTED]" in payload["message"]

    code = main(["--root", str(repo), "diff", "--run", RUN_ID])
    assert code != 0
    err = capsys.readouterr().err
    assert "no longer exists" in err
    assert SECRET not in err
    assert "[REDACTED]" in err

    code = main(["--root", str(repo), "diff", "--run", RUN_ID, "--json"])
    assert code != 0
    raw = capsys.readouterr().out
    assert SECRET not in raw
    assert "[REDACTED]" in raw

    pytest.importorskip("textual")
    from meru.ui.tui import TuiActions

    text = TuiActions(repo).diff_text()
    assert SECRET not in text
    assert "[REDACTED]" in text
