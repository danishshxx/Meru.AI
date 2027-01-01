from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from meru.config import MeruConfig
from meru.core.events import KIND_WARNING
from meru.core.exceptions import ConfigError
from meru.orchestration.orchestrator import Orchestrator
from meru.orchestration.policy import (
    PolicyConfig,
    _collect_imports,
    evaluate_policy,
    load_policy,
    parse_policy,
)
from meru.orchestration.retry_policy import POLICY_VIOLATION

from .conftest import FakeAdapter, FakeRegistry

REPO_ROOT = Path(__file__).resolve().parents[2]


def _config(**overrides) -> MeruConfig:
    values = dict(
        state_dir=".meru",
        use_worktree=False,
        verification_commands=[[sys.executable, "-c", "pass"]],
        agent_timeout_seconds=20,
        verification_timeout_seconds=20,
        max_retries=2,
        max_tasks=1,
    )
    values.update(overrides)
    return MeruConfig(**values)


def _write_policy(root: Path, text: str) -> Path:
    policy_dir = root / ".meru"
    policy_dir.mkdir(parents=True, exist_ok=True)
    path = policy_dir / "policy.toml"
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Loading / validation
# ---------------------------------------------------------------------------


def test_missing_policy_is_an_empty_noop(tmp_path: Path):
    policy = load_policy(tmp_path)
    assert policy.is_empty
    assert policy == PolicyConfig()
    result = evaluate_policy(
        tmp_path,
        ["anything/at/all.py"],
        "+++ b/anything/at/all.py\n+print('hello')\n",
        policy,
    )
    assert result.passed is True
    assert result.violations == []


def test_load_policy_parses_all_fields_and_normalises_paths(tmp_path: Path):
    _write_policy(
        tmp_path,
        "\n".join(
            [
                'frozen_paths = ["src/core/", "docs\\\\spec"]',
                "max_files_changed = 3",
                "max_diff_lines = 50",
                'forbid_imports = ["subprocess"]',
                'forbid_cross_imports = [["meru", "app"]]',
            ]
        ),
    )
    policy = load_policy(tmp_path)
    assert policy.frozen_paths == ["src/core", "docs/spec"]
    assert policy.max_files_changed == 3
    assert policy.max_diff_lines == 50
    assert policy.forbid_imports == ["subprocess"]
    assert policy.forbid_cross_imports == [["meru", "app"]]
    assert not policy.is_empty


def test_malformed_policy_toml_raises_config_error(tmp_path: Path):
    _write_policy(tmp_path, "frozen_paths = [")
    with pytest.raises(ConfigError) as excinfo:
        load_policy(tmp_path)
    assert "policy.toml" in str(excinfo.value)


@pytest.mark.parametrize(
    "data",
    [
        {"unknown_rule": []},
        {"frozen_paths": "src"},
        {"frozen_paths": [""]},
        {"frozen_paths": ["   "]},
        {"frozen_paths": [123]},
        {"frozen_paths": ["/"]},
        {"max_files_changed": 0},
        {"max_files_changed": -5},
        {"max_files_changed": True},
        {"max_files_changed": "2"},
        {"max_files_changed": 1.5},
        {"max_diff_lines": 0},
        {"max_diff_lines": -1},
        {"max_diff_lines": False},
        {"max_diff_lines": "10"},
        {"forbid_imports": "os"},
        {"forbid_imports": [""]},
        {"forbid_imports": [42]},
        {"forbid_cross_imports": "meru"},
        {"forbid_cross_imports": [["meru"]]},
        {"forbid_cross_imports": [["meru", "app", "extra"]]},
        {"forbid_cross_imports": [["meru", 1]]},
        {"forbid_cross_imports": [["", "app"]]},
        {"forbid_cross_imports": [["/", "app"]]},
        {"forbid_cross_imports": ["meru.app"]},
    ],
)
def test_invalid_policy_types_raise_config_error(data):
    with pytest.raises(ConfigError):
        parse_policy(data)


def test_parse_policy_rejects_non_table_payload():
    with pytest.raises(ConfigError):
        parse_policy(["not", "a", "table"])  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Evaluation: frozen paths, caps, diff lines
# ---------------------------------------------------------------------------


def test_frozen_paths_matches_both_separators_with_specific_violations():
    policy = PolicyConfig(frozen_paths=["src/core", "README.md"])
    result = evaluate_policy(
        Path("."),
        [
            "src/core/engine.py",
            r"src\core\windows.py",
            "src/corex/not_frozen.py",
            "README.md",
            "docs/README.md",
        ],
        "",
        policy,
    )
    assert result.passed is False
    assert len(result.violations) == 3

    and_posix = result.violations[0]
    assert "src/core/engine.py" in and_posix
    assert "[frozen_paths]" in and_posix
    assert "src/core" in and_posix

    windows_input = result.violations[1]
    assert "src/core/windows.py" in windows_input
    assert "[frozen_paths]" in windows_input

    readme = result.violations[2]
    assert "README.md" in readme
    assert "[frozen_paths]" in readme
    assert not any("src/corex" in item for item in result.violations)


def test_max_files_changed_enforced_at_boundary():
    policy = PolicyConfig(max_files_changed=2)
    allowed = evaluate_policy(Path("."), ["a.py", "b.py"], "", policy)
    assert allowed.passed is True
    assert allowed.violations == []

    denied = evaluate_policy(Path("."), ["a.py", r"dir\b.py", "./c.py"], "", policy)
    assert denied.passed is False
    assert len(denied.violations) == 1
    assert "[max_files_changed]" in denied.violations[0]
    assert "3 changed files" in denied.violations[0]
    assert "exceeds limit 2" in denied.violations[0]


def test_max_diff_lines_ignores_file_headers():
    policy = PolicyConfig(max_diff_lines=2)
    diff = "\n".join(
        [
            "diff --git a/a.py b/a.py",
            "--- a/a.py",
            "+++ b/a.py",
            "@@ -1,2 +1,2 @@",
            "-old",
            "+new",
        ]
    )
    allowed = evaluate_policy(Path("."), ["a.py"], diff, policy)
    assert allowed.passed is True  # 2 changed lines, ---/+++ headers ignored

    too_big = diff + "\n+extra"
    denied = evaluate_policy(Path("."), ["a.py"], too_big, policy)
    assert denied.passed is False
    assert len(denied.violations) == 1
    assert "[max_diff_lines]" in denied.violations[0]
    assert "3 changed diff lines" in denied.violations[0]
    assert "exceeds limit 2" in denied.violations[0]


# ---------------------------------------------------------------------------
# Evaluation: AST import detection and syntax errors
# ---------------------------------------------------------------------------


def test_forbid_imports_uses_ast_and_ignores_comments_and_strings(tmp_path: Path):
    source = tmp_path / "src" / "app.py"
    source.parent.mkdir(parents=True)
    source.write_text(
        "\n".join(
            [
                '"""import subprocess is only text."""',
                "# import subprocess is only a comment",
                "import os",
                "import subprocess",
                "from subprocess import run",
                "name = 'import subprocess'",
            ]
        ),
        encoding="utf-8",
    )
    policy = PolicyConfig(forbid_imports=["subprocess"])
    result = evaluate_policy(tmp_path, ["src/app.py"], "", policy)
    assert result.passed is False
    assert len(result.violations) == 2
    assert all("src/app.py: [forbid_imports]" in item for item in result.violations)
    assert any("'subprocess'" in item for item in result.violations)
    assert any("subprocess.run" in item for item in result.violations)


def test_forbid_imports_has_no_prefix_false_positives(tmp_path: Path):
    source = tmp_path / "app.py"
    source.write_text(
        "\n".join(
            [
                "import subprocessors",
                "import os",
                "from pathlib import Path",
                "value = 'subprocess'",
            ]
        ),
        encoding="utf-8",
    )
    policy = PolicyConfig(forbid_imports=["subprocess"])
    result = evaluate_policy(tmp_path, ["app.py"], "", policy)
    assert result.passed is True
    assert result.violations == []


def test_forbid_cross_imports_only_applies_to_source_prefix(tmp_path: Path):
    (tmp_path / "meru").mkdir()
    (tmp_path / "app").mkdir()
    (tmp_path / "meru" / "bad.py").write_text(
        "from app.core import secret\n", encoding="utf-8"
    )
    (tmp_path / "app" / "allowed.py").write_text(
        "from app.core import secret\n", encoding="utf-8"
    )
    (tmp_path / "meru" / "ok.py").write_text(
        "import apple\nimport meru.core\n", encoding="utf-8"
    )
    policy = PolicyConfig(forbid_cross_imports=[["meru", "app"]])
    result = evaluate_policy(
        tmp_path,
        ["meru/bad.py", "app/allowed.py", "meru/ok.py"],
        "",
        policy,
    )
    assert result.passed is False
    assert len(result.violations) == 1
    violation = result.violations[0]
    assert "meru/bad.py" in violation
    assert "[forbid_cross_imports]" in violation
    assert "app.core.secret" in violation
    assert "app/allowed.py" not in violation
    assert "meru/ok.py" not in violation


def test_changed_python_syntax_error_is_a_policy_violation(tmp_path: Path):
    broken = tmp_path / "broken.py"
    broken.write_text("def oops(:\n    pass\n", encoding="utf-8")
    policy = PolicyConfig(frozen_paths=["never"])
    result = evaluate_policy(tmp_path, ["broken.py"], "", policy)
    assert result.passed is False
    assert len(result.violations) == 1
    assert "broken.py: [python_syntax]" in result.violations[0]
    assert "cannot parse changed Python file" in result.violations[0]


def test_deleted_or_traversal_python_paths_do_not_crash(tmp_path: Path):
    outside = tmp_path.parent / "outside_policy.py"
    outside.write_text("import subprocess\n", encoding="utf-8")
    policy = PolicyConfig(forbid_imports=["subprocess"])
    result = evaluate_policy(
        tmp_path,
        ["deleted.py", "../outside_policy.py"],
        "",
        policy,
    )
    assert result.passed is True
    assert result.violations == []


# ---------------------------------------------------------------------------
# Orchestrator integration
# ---------------------------------------------------------------------------


def test_policy_violation_retries_with_injected_prompt_and_records_flight_recorder(
    sample_repo: Path,
):
    _write_policy(sample_repo, 'frozen_paths = ["frozen"]\n')

    def action(work: Path) -> None:
        bad = work / "frozen" / "bad.txt"
        if not bad.exists():
            bad.parent.mkdir(parents=True, exist_ok=True)
            bad.write_text("violation\n", encoding="utf-8")
        else:
            bad.unlink()
            (work / "allowed.txt").write_text("fixed\n", encoding="utf-8")

    adapter = FakeAdapter(action)
    events = []
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(),
        registry=FakeRegistry(adapter),
        on_event=events.append,
    )
    report = orchestrator.run("touch a frozen file", approve=lambda request: True)

    assert report.status == "success"
    assert len(adapter.calls) == 2
    assert len(report.task_runs) == 1
    first, second = report.task_runs[0].attempts
    assert first.failure_kind == POLICY_VIOLATION
    assert "frozen_paths" in first.failure_summary
    assert "frozen/bad.txt" in first.failure_summary
    assert second.failure_kind == ""

    retry_prompt = adapter.calls[1]
    assert "<previous_failure>" in retry_prompt
    assert "frozen/bad.txt" in retry_prompt
    assert "frozen_paths" in retry_prompt
    assert "frozen" in retry_prompt

    warnings = [event for event in events if event.kind == KIND_WARNING]
    assert any(
        "policy" in event.message.lower() and "frozen" in event.message
        for event in warnings
    )
    assert any("policy violation" in warning.lower() for warning in report.warnings)

    run_dir = sample_repo / ".meru" / "runs" / report.run_id
    flight = json.loads((run_dir / "flight_recorder.json").read_text(encoding="utf-8"))
    assert flight["status"] == "success"
    assert [entry["error_category"] for entry in flight["attempts"]] == [
        "policy_violation",
        "success",
    ]
    assert flight["attempts"][0]["outcome"] == "policy_violation"
    assert "frozen_paths" in flight["attempts"][0]["summary"]
    assert "policy" in (run_dir / "report.md").read_text(encoding="utf-8").lower()


def test_policy_violation_exhausts_retries_and_fails(sample_repo: Path):
    _write_policy(sample_repo, 'frozen_paths = ["frozen"]\n')

    def action(work: Path) -> None:
        bad = work / "frozen" / "bad.txt"
        if not bad.exists():
            bad.parent.mkdir(parents=True, exist_ok=True)
            bad.write_text("still violating\n", encoding="utf-8")

    adapter = FakeAdapter(action)
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(max_retries=1),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("keep violating policy", approve=lambda request: True)

    assert report.status == "failed"
    assert len(adapter.calls) == 2  # initial attempt + one retry
    attempts = report.task_runs[0].attempts
    assert [attempt.failure_kind for attempt in attempts] == [
        POLICY_VIOLATION,
        POLICY_VIOLATION,
    ]
    assert report.task_runs[0].status == "failed"
    assert any("frozen/bad.txt" in error for error in report.errors)
    assert "<previous_failure>" in adapter.calls[1]

    run_dir = sample_repo / ".meru" / "runs" / report.run_id
    flight = json.loads((run_dir / "flight_recorder.json").read_text(encoding="utf-8"))
    assert flight["status"] == "failed"
    assert [entry["error_category"] for entry in flight["attempts"]] == [
        "policy_violation",
        "policy_violation",
    ]
    assert flight["attempts"][0]["attempt"] == 1
    assert flight["attempts"][1]["attempt"] == 2


def test_invalid_policy_blocks_run_before_execution(sample_repo: Path):
    _write_policy(sample_repo, 'frozen_paths = ["unterminated\n')
    adapter = FakeAdapter(lambda work: (work / "changed.txt").write_text("x", encoding="utf-8"))
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("do something", approve=lambda request: True)

    assert report.status == "blocked"
    assert adapter.calls == []
    assert any("Invalid policy configuration" in error for error in report.errors)
    run_dir = sample_repo / ".meru" / "runs" / report.run_id
    flight = json.loads((run_dir / "flight_recorder.json").read_text(encoding="utf-8"))
    assert flight["status"] == "blocked"
    assert flight["attempts"] == []


# ---------------------------------------------------------------------------
# Audit regressions: Python 3.10 tomllib compatibility, path safety,
# relative import resolution, non-UTF8 input, and empty-policy I/O skip
# ---------------------------------------------------------------------------


def test_load_policy_without_tomllib_when_policy_absent(tmp_path: Path, monkeypatch):
    monkeypatch.setitem(sys.modules, "tomllib", None)
    assert load_policy(tmp_path).is_empty

    _write_policy(tmp_path, 'frozen_paths = ["src"]\n')
    with pytest.raises(ConfigError) as excinfo:
        load_policy(tmp_path)
    assert "Python 3.11+" in str(excinfo.value)
    assert "tomllib" in str(excinfo.value)


def test_core_imports_succeed_when_tomllib_is_unavailable(tmp_path: Path):
    script = (
        "import sys\n"
        "sys.modules['tomllib'] = None\n"
        "import meru.cli\n"
        "import meru.orchestration.orchestrator\n"
        "import meru.orchestration.policy as policy\n"
        "assert policy.load_policy(sys.argv[1]).is_empty\n"
        "print('ok')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script, str(tmp_path)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "ok"


def test_non_utf8_policy_toml_raises_config_error(tmp_path: Path):
    policy_path = tmp_path / ".meru" / "policy.toml"
    policy_path.parent.mkdir(parents=True)
    policy_path.write_bytes(b"\xff\xfe\x80\x81")
    with pytest.raises(ConfigError) as excinfo:
        load_policy(tmp_path)
    assert "Cannot read" in str(excinfo.value)


def test_evaluate_policy_rejects_traversal_drive_and_absolute_paths(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside_unsafe.py"
    outside.write_text("import subprocess\n", encoding="utf-8")
    policy = PolicyConfig(forbid_imports=["subprocess"], frozen_paths=["src"])
    result = evaluate_policy(
        repo,
        [
            "../outside_unsafe.py",
            "foo/../../outside_unsafe.py",
            "nested/../../../outside_unsafe.py",
            "C:/outside_unsafe.py",
            r"C:\outside_unsafe.py",
            "/outside_unsafe.py",
            r"\outside_unsafe.py",
            str(outside),
        ],
        "",
        policy,
    )
    assert result.passed is True
    assert result.violations == []


def test_evaluate_policy_skips_symlinked_python_files(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("import subprocess\n", encoding="utf-8")
    link = repo / "link.py"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")

    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "deep.py").write_text("import subprocess\n", encoding="utf-8")
    dir_link = repo / "linked_dir"
    try:
        dir_link.symlink_to(outside_dir, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not available on this platform")

    policy = PolicyConfig(forbid_imports=["subprocess"])
    result = evaluate_policy(
        repo,
        ["link.py", "linked_dir/deep.py"],
        "",
        policy,
    )
    assert result.passed is True
    assert result.violations == []


def test_relative_imports_resolve_against_package_path(tmp_path: Path):
    (tmp_path / "meru" / "sub").mkdir(parents=True)
    (tmp_path / "meru" / "cli.py").write_text(
        "from .app import y\n", encoding="utf-8"
    )
    (tmp_path / "meru" / "sub" / "x.py").write_text(
        "from ..app import x\nfrom . import subprocess\n", encoding="utf-8"
    )
    (tmp_path / "meru" / "sub" / "__init__.py").write_text(
        "from . import helper\n", encoding="utf-8"
    )

    assert "meru.app.y" in _collect_imports(
        ast.parse("from .app import y"), "meru/cli.py"
    )
    assert "app.x" in _collect_imports(
        ast.parse("from ..app import x"), "meru/sub/x.py"
    )
    assert "meru.sub.subprocess" in _collect_imports(
        ast.parse("from . import subprocess"), "meru/sub/x.py"
    )
    assert "meru.sub.helper" in _collect_imports(
        ast.parse("from . import helper"), "meru/sub/__init__.py"
    )

    cli_result = evaluate_policy(
        tmp_path,
        ["meru/cli.py"],
        "",
        PolicyConfig(
            forbid_imports=["app"],
            forbid_cross_imports=[["meru", "app"]],
        ),
    )
    assert cli_result.passed is True

    sub_result = evaluate_policy(
        tmp_path,
        ["meru/sub/x.py"],
        "",
        PolicyConfig(forbid_cross_imports=[["meru", "app"]]),
    )
    assert sub_result.passed is False
    assert any("[forbid_cross_imports]" in item for item in sub_result.violations)

    stdlib_result = evaluate_policy(
        tmp_path,
        ["meru/sub/x.py"],
        "",
        PolicyConfig(forbid_imports=["subprocess"]),
    )
    assert stdlib_result.passed is True


def test_orchestrator_skips_diff_building_when_policy_empty(
    sample_repo: Path, monkeypatch
):
    import meru.orchestration.orchestrator as orchestrator_module

    calls: list[list[str]] = []
    real = orchestrator_module.build_diff_for_paths

    def spy(root, paths, *args, **kwargs):
        calls.append(list(paths))
        return real(root, paths, *args, **kwargs)

    monkeypatch.setattr(orchestrator_module, "build_diff_for_paths", spy)
    adapter = FakeAdapter(
        lambda work: (work / "changed.txt").write_text("x", encoding="utf-8")
    )
    orchestrator = Orchestrator(
        sample_repo,
        config=_config(),
        registry=FakeRegistry(adapter),
    )
    report = orchestrator.run("do something", approve=lambda request: True)
    assert report.status == "success"
    assert calls == []
