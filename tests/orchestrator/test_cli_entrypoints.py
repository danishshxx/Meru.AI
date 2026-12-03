from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from meru.cli import build_parser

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
