from __future__ import annotations

import sys
import time
from pathlib import Path

from meru.orchestration.executor import SubprocessRunner


def _script(body: str) -> list[str]:
    return [sys.executable, "-c", body]


def test_streaming_callback_receives_stdout_and_stderr(tmp_path: Path):
    chunks: list[tuple[str, str]] = []
    runner = SubprocessRunner()
    result = runner.run(
        _script(
            "import sys\n"
            "print('hello-out', flush=True)\n"
            "print('hello-err', file=sys.stderr, flush=True)\n"
        ),
        tmp_path,
        timeout=10,
        on_output=lambda name, text: chunks.append((name, text)),
    )
    assert result.exit_code == 0
    assert "hello-out" in result.stdout
    assert "hello-err" in result.stderr
    assert any(name == "stdout" and "hello-out" in text for name, text in chunks)
    assert any(name == "stderr" and "hello-err" in text for name, text in chunks)


def test_concurrent_pipe_drain_does_not_deadlock(tmp_path: Path):
    runner = SubprocessRunner()
    result = runner.run(
        _script(
            "import sys, time\n"
            "for i in range(5):\n"
            "    print('out-%d' % i, flush=True)\n"
            "    print('err-%d' % i, file=sys.stderr, flush=True)\n"
            "    time.sleep(0.02)\n"
        ),
        tmp_path,
        timeout=10,
    )
    assert result.exit_code == 0
    for i in range(5):
        assert f"out-{i}" in result.stdout
        assert f"err-{i}" in result.stderr


def test_timeout_keeps_partial_output_and_terminates(tmp_path: Path):
    runner = SubprocessRunner()
    started = time.monotonic()
    result = runner.run(
        _script("import time\nprint('started', flush=True)\ntime.sleep(10)\n"),
        tmp_path,
        timeout=1.0,
        execution_id="timeout-run",
    )
    elapsed = time.monotonic() - started
    assert result.timed_out is True
    assert result.exit_code not in (0,)
    assert "started" in result.stdout
    assert "timeout" in result.error.lower()
    assert elapsed < 8
    assert runner._processes == {}


def test_output_limit_is_preserved(tmp_path: Path):
    seen: list[str] = []
    runner = SubprocessRunner(max_output_chars=50)
    result = runner.run(
        _script("print('x' * 500, flush=True)\n"),
        tmp_path,
        timeout=10,
        on_output=lambda name, text: seen.append(text) if name == "stdout" else None,
    )
    assert result.truncated is True
    assert len(result.stdout) < 200
    assert "truncated" in result.stdout
    # Streaming may deliver more than the retained cap, but never blocks.
    assert sum(len(part) for part in seen) >= 500


def test_stdin_prompt_is_delivered_while_streaming(tmp_path: Path):
    runner = SubprocessRunner()
    result = runner.run(
        _script(
            "import sys\n"
            "data = sys.stdin.read()\n"
            "print('received=%d' % len(data), flush=True)\n"
        ),
        tmp_path,
        timeout=10,
        input_text="line one\nline two\n",
    )
    assert result.exit_code == 0
    assert "received=18" in result.stdout


def test_callback_exception_does_not_abort_run(tmp_path: Path):
    def broken(_name: str, _text: str) -> None:
        raise RuntimeError("ui bug")

    runner = SubprocessRunner()
    result = runner.run(
        _script("print('still-works', flush=True)\n"),
        tmp_path,
        timeout=10,
        on_output=broken,
    )
    assert result.exit_code == 0
    assert "still-works" in result.stdout
