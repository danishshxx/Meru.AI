from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from meru.cli import build_parser, main
from meru.workspace.git_utils import create_worktree, worktree_base
from meru.workspace.worktree_ops import (
    WorktreeLifecycleError,
    apply_run_worktree,
    clean_worktrees,
    validate_branch_name,
)

from .conftest import make_git_repo

REPO_ROOT = Path(__file__).resolve().parents[2]
RUN_ID = "20260101-120000-abcdef"
RUN_ID_2 = "20260102-120000-abcdef"
SECRET = "sk-" + "a1B2" * 10


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )


def _make_run_report(
    repo: Path,
    run_id: str,
    *,
    worktree_path: Path | None,
    branch: str | None,
    created: bool = True,
) -> Path:
    run_dir = repo / ".meru" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "run_id": run_id,
        "status": "success",
        "workspace_root": str(worktree_path or repo),
        "worktree": (
            {
                "created": created,
                "path": str(worktree_path or ""),
                "branch": branch or "",
            }
            if created
            else None
        ),
    }
    (run_dir / "report.json").write_text(json.dumps(payload), encoding="utf-8")
    return run_dir


def _setup_worktree(
    tmp_path: Path,
    monkeypatch,
    *,
    name: str = "repo",
    run_id: str = RUN_ID,
    branch: str = "meru/test",
    changes: dict[str, str] | None = None,
) -> tuple[Path, Path, str]:
    tmp_base = tmp_path / "tmp"
    tmp_base.mkdir(exist_ok=True)
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_base))
    repo = make_git_repo(tmp_path / name)
    worktree = worktree_base(repo) / "wt"
    ok, output = create_worktree(repo, worktree, branch)
    assert ok, output
    for rel, content in (changes or {"new_file.txt": "hello\n"}).items():
        (worktree / rel).write_text(content, encoding="utf-8")
    _make_run_report(repo, run_id, worktree_path=worktree, branch=branch)
    return repo, worktree, branch


# ---------------------------------------------------------------------------
# apply
# ---------------------------------------------------------------------------


def test_apply_merges_worktree_auto_commits_and_cleans_up(tmp_path: Path, monkeypatch):
    repo, worktree, branch = _setup_worktree(tmp_path, monkeypatch)

    payload = apply_run_worktree(repo, run_id=RUN_ID, yes=True)

    assert payload["ok"] is True
    assert payload["merged"] is True
    assert payload["committed"] is True
    assert payload["worktree_removed"] is True
    assert payload["branch_deleted"] is True
    assert "Merged" in payload["message"]
    assert (repo / "new_file.txt").read_text(encoding="utf-8") == "hello\n"
    assert not worktree.exists()
    branches = _git(repo, "branch", "--list", branch).stdout
    assert branch not in branches


def test_apply_keep_worktree_leaves_worktree_and_branch(tmp_path: Path, monkeypatch):
    repo, worktree, branch = _setup_worktree(tmp_path, monkeypatch)

    payload = apply_run_worktree(
        repo, run_id=RUN_ID, yes=True, keep_worktree=True
    )

    assert payload["ok"] is True
    assert payload["merged"] is True
    assert payload["worktree_kept"] is True
    assert payload["worktree_removed"] is False
    assert payload["branch_deleted"] is False
    assert worktree.exists()
    assert branch in _git(repo, "branch", "--list", branch).stdout


def test_apply_rejects_dirty_main_repo(tmp_path: Path, monkeypatch):
    repo, worktree, branch = _setup_worktree(tmp_path, monkeypatch)
    (repo / "README.md").write_text("# Git demo\n\nuser edit\n", encoding="utf-8")

    payload = apply_run_worktree(repo, run_id=RUN_ID, yes=True)

    assert payload["ok"] is False
    assert "uncommitted changes" in payload["message"]
    assert worktree.exists()
    assert not (repo / "new_file.txt").exists()
    assert branch in _git(repo, "branch", "--list", branch).stdout


def test_apply_rejects_non_worktree_run(tmp_path: Path, monkeypatch):
    tmp_base = tmp_path / "tmp"
    tmp_base.mkdir()
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_base))
    repo = make_git_repo(tmp_path / "repo")
    _make_run_report(repo, RUN_ID, worktree_path=None, branch=None, created=False)

    payload = apply_run_worktree(repo, run_id=RUN_ID, yes=True)

    assert payload["ok"] is False
    assert "not a worktree run" in payload["message"]


def test_apply_rejects_worktree_outside_allowed_base(tmp_path: Path, monkeypatch):
    tmp_base = tmp_path / "tmp"
    tmp_base.mkdir()
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_base))
    repo = make_git_repo(tmp_path / "repo")
    outside = tmp_path / "outside"
    outside.mkdir()
    _make_run_report(
        repo, RUN_ID, worktree_path=outside, branch="meru/outside"
    )

    payload = apply_run_worktree(repo, run_id=RUN_ID, yes=True)

    assert payload["ok"] is False
    assert "outside the allowed Meru worktree directory" in payload["message"]


def test_apply_requires_confirmation_without_yes_or_tty(tmp_path: Path, monkeypatch):
    repo, worktree, _branch = _setup_worktree(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "stdin", io.StringIO())

    payload = apply_run_worktree(repo, run_id=RUN_ID)
    assert payload["ok"] is False
    assert "Confirmation required. Re-run with --yes." in payload["message"]
    assert worktree.exists()
    assert not (repo / "new_file.txt").exists()

    payload = apply_run_worktree(
        repo, run_id=RUN_ID, confirm=lambda _prompt: False
    )
    assert payload["ok"] is False
    assert "Aborted by user." in payload["message"]
    assert worktree.exists()


def test_apply_conflict_aborts_merge_and_restores_main(tmp_path: Path, monkeypatch):
    repo, worktree, branch = _setup_worktree(
        tmp_path,
        monkeypatch,
        changes={"README.md": "# worktree side\n"},
    )
    _git(worktree, "add", "README.md")
    _git(worktree, "commit", "-q", "-m", "worktree change")
    (repo / "README.md").write_text("# main side\n", encoding="utf-8")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-q", "-m", "main change")

    payload = apply_run_worktree(repo, run_id=RUN_ID, yes=True)

    assert payload["ok"] is False
    assert payload.get("aborted_merge") is True
    assert "Merge conflict" in payload["message"]
    assert (repo / "README.md").read_text(encoding="utf-8") == "# main side\n"
    merge_head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "-q", "MERGE_HEAD"],
        capture_output=True,
        text=True,
    )
    assert merge_head.returncode != 0
    assert worktree.exists()
    assert branch in _git(repo, "branch", "--list", branch).stdout


@pytest.mark.parametrize(
    "branch",
    [
        "-evil",
        "meru/../escape",
        "meru/@{1}",
        "meru/test.lock",
        "main",
        "master",
        "meru/-bad",
        "meru/.hidden",
    ],
)
def test_validate_branch_name_rejects_unsafe_names(branch: str):
    with pytest.raises(WorktreeLifecycleError):
        validate_branch_name(branch)


@pytest.mark.parametrize(
    "branch",
    ["meru/x\n", " meru/x", "meru/x ", "\tmeru/x", "meru/x\r", "meru/x\x00"],
)
def test_validate_branch_name_rejects_whitespace_or_control_before_normalizing(
    branch: str,
):
    with pytest.raises(WorktreeLifecycleError):
        validate_branch_name(branch)


def test_validate_branch_name_accepts_normal_meru_branch():
    assert validate_branch_name("meru/20260101-abc") == "meru/20260101-abc"


def test_apply_payload_redacts_secret_branch(tmp_path: Path, monkeypatch):
    secret_branch = "meru/" + SECRET
    repo, _worktree, _branch = _setup_worktree(
        tmp_path, monkeypatch, branch=secret_branch
    )
    (repo / "README.md").write_text("# dirty\n", encoding="utf-8")

    payload = apply_run_worktree(repo, run_id=RUN_ID, yes=True)

    assert payload["ok"] is False
    raw = json.dumps(payload)
    assert SECRET not in raw
    assert "[REDACTED]" in raw


def test_cli_apply_json_before_and_after_command(tmp_path: Path, monkeypatch, capsys):
    for index, argv_builder in enumerate(
        (
            lambda repo: [
                "--root",
                str(repo),
                "--json",
                "apply",
                "--yes",
                "--run",
                RUN_ID,
            ],
            lambda repo: [
                "--root",
                str(repo),
                "apply",
                "--yes",
                "--run",
                RUN_ID,
                "--json",
            ],
        )
    ):
        repo, worktree, branch = _setup_worktree(
            tmp_path, monkeypatch, name=f"repo-{index}", branch=f"meru/cli-{index}"
        )
        code = main(argv_builder(repo))
        assert code == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is True
        assert payload["merged"] is True
        assert payload["branch"] == branch
        assert worktree.exists() is False


def test_cli_apply_parser_supports_json_anywhere():
    parser = build_parser()
    assert parser.parse_args(["apply", "--json"]).json is True
    assert parser.parse_args(["--json", "apply"]).json is True
    assert parser.parse_args(["apply"]).json is False
    assert parser.parse_args(["clean", "--all", "--dry-run", "--json"]).all is True
    assert parser.parse_args(["--json", "clean"]).json is True
    assert parser.parse_args(["status", "--json"]).json is True
    assert parser.parse_args(["--json", "status"]).json is True
    assert parser.parse_args(["status"]).json is False


# ---------------------------------------------------------------------------
# clean
# ---------------------------------------------------------------------------


def test_clean_dry_run_lists_targets_without_deleting(tmp_path: Path, monkeypatch):
    repo, worktree, branch = _setup_worktree(tmp_path, monkeypatch)

    payload = clean_worktrees(repo, all_worktrees=True, dry_run=True)

    assert payload["ok"] is True
    assert payload["dry_run"] is True
    assert len(payload["targets"]) == 1
    assert payload["targets"][0]["path"] == str(worktree.resolve())
    assert payload["removed_count"] == 0
    assert worktree.exists()
    assert branch in _git(repo, "branch", "--list", branch).stdout


def test_clean_run_requires_confirmation_then_removes(tmp_path: Path, monkeypatch):
    repo, worktree, branch = _setup_worktree(tmp_path, monkeypatch)
    monkeypatch.setattr(sys, "stdin", io.StringIO())

    blocked = clean_worktrees(repo, run_id=RUN_ID)
    assert blocked["ok"] is False
    assert "Confirmation required. Re-run with --yes." in blocked["message"]
    assert worktree.exists()

    payload = clean_worktrees(repo, run_id=RUN_ID, yes=True)
    assert payload["ok"] is True
    assert payload["removed_count"] == 1
    assert branch in payload["branch_deleted"]
    assert not worktree.exists()
    assert branch not in _git(repo, "branch", "--list", branch).stdout


def test_clean_all_only_touches_registered_worktrees_inside_base(
    tmp_path: Path, monkeypatch
):
    repo, official_wt, official_branch = _setup_worktree(
        tmp_path, monkeypatch, branch="meru/official"
    )
    base = worktree_base(repo)
    user_inside = base / "user-inside"
    ok, output = create_worktree(repo, user_inside, "feature/inside")
    assert ok, output
    manual_outside = tmp_path / "manual-outside"
    ok, output = create_worktree(repo, manual_outside, "feature/manual")
    assert ok, output

    payload = clean_worktrees(repo, all_worktrees=True, yes=True)

    assert payload["ok"] is True
    assert not official_wt.exists()
    assert not user_inside.exists()
    assert manual_outside.exists()
    assert official_branch not in _git(repo, "branch", "--list", official_branch).stdout
    # Non-meru branches are never deleted even when the worktree is removed.
    assert "feature/inside" in _git(repo, "branch", "--list", "feature/inside").stdout
    assert "feature/manual" in _git(repo, "branch", "--list", "feature/manual").stdout
    target_paths = {target["path"] for target in payload["targets"]}
    assert str(manual_outside.resolve()) not in target_paths


def test_clean_rejects_run_and_all_together(tmp_path: Path, monkeypatch):
    tmp_base = tmp_path / "tmp"
    tmp_base.mkdir()
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_base))
    repo = make_git_repo(tmp_path / "repo")

    payload = clean_worktrees(repo, run_id=RUN_ID, all_worktrees=True, yes=True)

    assert payload["ok"] is False
    assert "either --run or --all" in payload["message"]


def test_clean_payload_redacts_secret_paths(tmp_path: Path, monkeypatch):
    tmp_base = tmp_path / "tmp"
    tmp_base.mkdir()
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_base))
    repo = make_git_repo(tmp_path / "repo")
    secret_wt = worktree_base(repo) / ("wt-" + SECRET)
    ok, output = create_worktree(repo, secret_wt, "meru/secret")
    assert ok, output

    payload = clean_worktrees(repo, all_worktrees=True, dry_run=True)

    raw = json.dumps(payload)
    assert SECRET not in raw
    assert "[REDACTED]" in raw


def test_core_apply_clean_status_never_import_textual(tmp_path: Path):
    repo = make_git_repo(tmp_path / "repo")
    script = r"""
import contextlib
import io
import json
import sys
from meru.cli import main


def snapshot():
    return {
        "textual": "textual" in sys.modules,
        "meru.ui.tui": "meru.ui.tui" in sys.modules,
    }


root = sys.argv[1]
results = {"before": snapshot()}
with contextlib.redirect_stdout(io.StringIO()):
    results["apply_code"] = main(["--root", root, "apply", "--yes", "--json"])
results["after_apply"] = snapshot()
with contextlib.redirect_stdout(io.StringIO()):
    results["clean_code"] = main(["--root", root, "clean", "--all", "--dry-run", "--json"])
results["after_clean"] = snapshot()
with contextlib.redirect_stdout(io.StringIO()):
    results["status_code"] = main(["--root", root, "status", "--json"])
results["after_status"] = snapshot()
print(json.dumps(results))
"""
    result = subprocess.run(
        [sys.executable, "-c", script, str(repo)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["apply_code"] == 1
    assert payload["clean_code"] == 0
    assert payload["status_code"] == 0
    for key in ("before", "after_apply", "after_clean", "after_status"):
        assert payload[key] == {"textual": False, "meru.ui.tui": False}, key


# ---------------------------------------------------------------------------
# Audit regressions (cmdc BLOCK #2, #4, #5, #6)
# ---------------------------------------------------------------------------


def test_apply_rejects_detached_head(tmp_path: Path, monkeypatch):
    repo, worktree, branch = _setup_worktree(tmp_path, monkeypatch)
    _git(repo, "checkout", "--detach", "HEAD")

    payload = apply_run_worktree(repo, run_id=RUN_ID, yes=True)

    assert payload["ok"] is False
    assert "detached HEAD" in payload["message"]
    assert "checkout" in payload["message"].lower()
    assert worktree.exists()
    assert branch in _git(repo, "branch", "--list", branch).stdout
    assert not (repo / "new_file.txt").exists()


def test_clean_run_rejects_mismatched_branch_and_unregistered_worktree(
    tmp_path: Path, monkeypatch
):
    repo, worktree, branch = _setup_worktree(tmp_path, monkeypatch)
    report_path = repo / ".meru" / "runs" / RUN_ID / "report.json"
    original = json.loads(report_path.read_text(encoding="utf-8"))

    bad_branch = json.loads(json.dumps(original))
    bad_branch["worktree"]["branch"] = "meru/other"
    report_path.write_text(json.dumps(bad_branch), encoding="utf-8")

    payload = clean_worktrees(repo, run_id=RUN_ID, yes=True)
    assert payload["ok"] is False
    assert "not the recorded branch" in payload["message"]
    assert worktree.exists()
    assert branch in _git(repo, "branch", "--list", branch).stdout

    fake = worktree_base(repo) / "fake-wt"
    fake.mkdir()
    bad_path = json.loads(json.dumps(original))
    bad_path["worktree"]["path"] = str(fake)
    report_path.write_text(json.dumps(bad_path), encoding="utf-8")

    payload = clean_worktrees(repo, run_id=RUN_ID, yes=True)
    assert payload["ok"] is False
    assert "not a registered Git worktree" in payload["message"]
    assert worktree.exists()
    assert branch in _git(repo, "branch", "--list", branch).stdout


def test_clean_all_skips_invalid_branch_names(tmp_path: Path, monkeypatch):
    import meru.workspace.worktree_ops as ops

    repo, worktree, branch = _setup_worktree(tmp_path, monkeypatch)
    real_list = ops.list_registered_worktrees

    def fake_list(root: Path):
        records = real_list(root)
        return [
            {
                "path": record.get("path", ""),
                "branch": "meru/../evil",
                "head": record.get("head", ""),
            }
            for record in records
        ]

    monkeypatch.setattr(ops, "list_registered_worktrees", fake_list)
    payload = clean_worktrees(repo, all_worktrees=True, yes=True)

    assert payload["ok"] is True
    assert payload["targets"] == []
    assert worktree.exists()
    assert branch in _git(repo, "branch", "--list", branch).stdout


def test_cli_clean_dry_run_failure_returns_nonzero_and_prints_error(tmp_path: Path, capsys):
    code = main(["--root", str(tmp_path), "clean", "--all", "--dry-run"])

    assert code == 1
    captured = capsys.readouterr()
    combined = captured.out + captured.err
    assert "not a Git repository" in combined


def _fake_empty_status_registry(monkeypatch) -> None:
    class _Registry:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def detect_all(self):
            return []

    monkeypatch.setattr("meru.adapters.registry.AgentRegistry", _Registry)


def test_status_payload_lists_valid_run(tmp_path: Path, monkeypatch):
    from meru.cli import build_status_payload

    tmp_base = tmp_path / "tmp"
    tmp_base.mkdir()
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_base))
    _fake_empty_status_registry(monkeypatch)

    repo = make_git_repo(tmp_path / "repo")
    runs_root = repo / ".meru" / "runs"
    runs_root.mkdir(parents=True)
    _make_run_report(repo, RUN_ID, worktree_path=None, branch=None, created=False)

    payload = build_status_payload(repo)
    assert [item["run_id"] for item in payload["runs"]] == [RUN_ID]


def test_status_payload_rejects_symlinked_runs_report_and_run_dirs(
    tmp_path: Path, monkeypatch
):
    from meru.cli import build_status_payload

    tmp_base = tmp_path / "tmp"
    tmp_base.mkdir()
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_base))
    _fake_empty_status_registry(monkeypatch)

    repo = make_git_repo(tmp_path / "repo")
    runs_root = repo / ".meru" / "runs"
    runs_root.mkdir(parents=True)
    _make_run_report(repo, RUN_ID, worktree_path=None, branch=None, created=False)
    outside_report = tmp_path / "outside-report.json"
    outside_report.write_text(
        json.dumps({"run_id": RUN_ID, "status": "success"}), encoding="utf-8"
    )
    report_path = runs_root / RUN_ID / "report.json"
    report_path.unlink()
    try:
        report_path.symlink_to(outside_report)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    assert build_status_payload(repo)["runs"] == []

    repo2 = make_git_repo(tmp_path / "repo2")
    runs_root2 = repo2 / ".meru" / "runs"
    runs_root2.mkdir(parents=True)
    outside_run = tmp_path / "outside-run"
    outside_run.mkdir()
    (outside_run / "report.json").write_text(
        json.dumps({"run_id": RUN_ID_2, "status": "success"}), encoding="utf-8"
    )
    try:
        (runs_root2 / RUN_ID_2).symlink_to(outside_run, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    assert build_status_payload(repo2)["runs"] == []

    repo3 = make_git_repo(tmp_path / "repo3")
    state3 = repo3 / ".meru"
    state3.mkdir()
    outside_runs = tmp_path / "outside-runs"
    outside_runs.mkdir()
    try:
        (state3 / "runs").symlink_to(outside_runs, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")
    assert build_status_payload(repo3)["runs"] == []


def test_status_payload_validates_worktree_path_containment(
    tmp_path: Path, monkeypatch
):
    from meru.cli import build_status_payload

    tmp_base = tmp_path / "tmp"
    tmp_base.mkdir()
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_base))
    _fake_empty_status_registry(monkeypatch)

    repo = make_git_repo(tmp_path / "repo")
    base = worktree_base(repo)
    base.mkdir(parents=True)
    good = base / "good-wt"
    good.mkdir()
    outside = tmp_path / "outside-wt"
    outside.mkdir()

    _make_run_report(repo, "20260101-120000-aaaaaa", worktree_path=good, branch="meru/good")
    _make_run_report(repo, "20260102-120000-bbbbbb", worktree_path=outside, branch="meru/outside")

    payload = build_status_payload(repo)
    by_id = {item["run_id"]: item for item in payload["runs"]}
    assert by_id["20260101-120000-aaaaaa"]["worktree_exists"] is True
    assert by_id["20260102-120000-bbbbbb"]["worktree_exists"] is False


def test_status_payload_rejects_symlinked_worktree_path(
    tmp_path: Path, monkeypatch
):
    from meru.cli import build_status_payload

    tmp_base = tmp_path / "tmp"
    tmp_base.mkdir()
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_base))
    _fake_empty_status_registry(monkeypatch)

    repo = make_git_repo(tmp_path / "repo")
    base = worktree_base(repo)
    base.mkdir(parents=True)
    outside = tmp_path / "outside-wt"
    outside.mkdir()
    link = base / "link-wt"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")

    _make_run_report(repo, "20260103-120000-cccccc", worktree_path=link, branch="meru/link")
    payload = build_status_payload(repo)
    by_id = {item["run_id"]: item for item in payload["runs"]}
    assert by_id["20260103-120000-cccccc"]["worktree_exists"] is False


# ---------------------------------------------------------------------------
# Audit regressions (cmdc #7, #8)
# ---------------------------------------------------------------------------


def test_apply_auto_commit_succeeds_without_git_identity(tmp_path: Path, monkeypatch):
    repo, worktree, branch = _setup_worktree(tmp_path, monkeypatch)
    for key in ("user.name", "user.email"):
        subprocess.run(
            ["git", "-C", str(repo), "config", "--unset-all", key],
            capture_output=True,
            text=True,
        )
    isolated_home = tmp_path / "empty-home"
    isolated_home.mkdir()
    monkeypatch.setenv("HOME", str(isolated_home))
    monkeypatch.setenv("USERPROFILE", str(isolated_home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(isolated_home / ".config"))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(isolated_home / ".gitconfig"))

    payload = apply_run_worktree(repo, run_id=RUN_ID, yes=True)

    assert payload["ok"] is True
    assert payload["merged"] is True
    assert payload["committed"] is True
    assert (repo / "new_file.txt").read_text(encoding="utf-8") == "hello\n"
    log = _git(repo, "log", "-1", "--format=%an%n%ae").stdout.strip().splitlines()
    assert log == ["Meru", "meru@localhost"]
    local_name = subprocess.run(
        ["git", "-C", str(repo), "config", "--local", "--get", "user.name"],
        capture_output=True,
        text=True,
    )
    local_email = subprocess.run(
        ["git", "-C", str(repo), "config", "--local", "--get", "user.email"],
        capture_output=True,
        text=True,
    )
    assert local_name.returncode != 0
    assert local_email.returncode != 0
    assert branch not in _git(repo, "branch", "--list", branch).stdout


def test_apply_confirmation_prompt_redacts_secret_branch(tmp_path: Path, monkeypatch):
    secret_branch = "meru/" + SECRET
    repo, worktree, _branch = _setup_worktree(
        tmp_path, monkeypatch, branch=secret_branch
    )
    prompts: list[str] = []

    payload = apply_run_worktree(
        repo,
        run_id=RUN_ID,
        confirm=lambda prompt: prompts.append(prompt) or False,
    )

    assert payload["ok"] is False
    assert len(prompts) == 1
    assert SECRET not in prompts[0]
    assert "[REDACTED]" in prompts[0]
    assert worktree.exists()


def test_clean_confirmation_prompt_redacts_secret_path(tmp_path: Path, monkeypatch):
    tmp_base = tmp_path / "tmp"
    tmp_base.mkdir()
    monkeypatch.setattr("tempfile.gettempdir", lambda: str(tmp_base))
    repo = make_git_repo(tmp_path / "repo")
    secret_wt = worktree_base(repo) / ("wt-" + SECRET)
    ok, output = create_worktree(repo, secret_wt, "meru/clean-secret")
    assert ok, output
    prompts: list[str] = []

    payload = clean_worktrees(
        repo,
        all_worktrees=True,
        confirm=lambda prompt: prompts.append(prompt) or False,
    )

    assert payload["ok"] is False
    assert len(prompts) == 1
    assert SECRET not in prompts[0]
    assert "[REDACTED]" in prompts[0]
    assert secret_wt.exists()
