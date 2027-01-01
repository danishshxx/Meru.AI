from __future__ import annotations

import io
import json

from meru.ui import Console, LiveStatus, activity_from_output, format_clock, truncate_line


class TtyStream(io.StringIO):
    encoding = "utf-8"

    def isatty(self) -> bool:
        return True


# ---------------------------------------------------------------------------
# Clock + truncation helpers
# ---------------------------------------------------------------------------


def test_format_clock_is_mmss():
    assert format_clock(0) == "[00:00]"
    assert format_clock(9.9) == "[00:09]"
    assert format_clock(65) == "[01:05]"
    assert format_clock(3599) == "[59:59]"
    assert format_clock(3661) == "[1:01:01]"


def test_format_clock_negative_is_clamped():
    assert format_clock(-5) == "[00:00]"


def test_truncate_line_keeps_short_text():
    assert truncate_line("running tests", 40) == "running tests"


def test_truncate_line_collapses_whitespace():
    assert truncate_line("  a\n b\tc  ", 40) == "a b c"


def test_truncate_line_adds_ellipsis_and_respects_width():
    value = truncate_line("x" * 100, 20)
    assert len(value) == 20
    assert value.endswith("...")


def test_truncate_line_handles_tiny_width():
    assert truncate_line("abcdef", 2) == "ab"
    assert truncate_line("abcdef", 0) == ""


# ---------------------------------------------------------------------------
# Activity parsing
# ---------------------------------------------------------------------------


def _event(**payload) -> str:
    return json.dumps(payload)


def test_activity_parses_opencode_text_event():
    line = _event(type="text", part={"text": "Refactoring the parser module"})
    assert activity_from_output("stdout", line) == "Refactoring the parser module"


def test_activity_parses_opencode_tool_event():
    line = _event(
        type="tool_use",
        part={"tool": "read", "state": {"filePath": "meru/cli.py"}},
    )
    activity = activity_from_output("stdout", line)
    assert activity.startswith("reading")
    assert "meru/cli.py" in activity


def test_activity_parses_tool_input_fallback():
    line = _event(
        type="tool_use",
        part={"tool": "write", "state": {"input": {"filePath": "src/app.py"}}},
    )
    activity = activity_from_output("stdout", line)
    assert "writing" in activity
    assert "src/app.py" in activity


def test_activity_parses_step_finish_tokens():
    line = _event(type="step_finish", part={"tokens": {"output": 321}})
    assert activity_from_output("stdout", line) == "received 321 tokens"


def test_activity_parses_error_event():
    line = _event(type="error", part={"error": "model overloaded"})
    assert activity_from_output("stdout", line) == "error: model overloaded"


def test_activity_falls_back_to_last_plain_line():
    chunk = "npm warn something\nbuilding project\n"
    assert activity_from_output("stderr", chunk) == "building project"


def test_activity_ignores_blank_chunks():
    assert activity_from_output("stdout", "") == ""
    assert activity_from_output("stdout", "   \n\n") == ""


def test_activity_handles_invalid_json():
    assert activity_from_output("stdout", "{not json") == "{not json"


def test_activity_prefers_last_json_event_in_chunk():
    chunk = "\n".join(
        [
            _event(type="tool_use", part={"tool": "read", "state": {"filePath": "a.py"}}),
            _event(type="text", part={"text": "done reading a.py"}),
        ]
    )
    assert activity_from_output("stdout", chunk) == "done reading a.py"


# ---------------------------------------------------------------------------
# LiveStatus rendering
# ---------------------------------------------------------------------------


def test_live_line_tty_rewrites_in_place():
    err = TtyStream()
    console = Console(stream=TtyStream(), error_stream=err, force_color=True)
    live = LiveStatus(console, enabled=True)
    live.start("Executing")
    live.set_activity("editing meru/cli.py")
    live.render_once("*")
    live.stop()
    text = err.getvalue()
    assert "\r" in text
    assert "[00:0" in text
    assert "Executing" in text
    assert "editing meru/cli.py" in text


def test_live_line_never_uses_ansi_without_color():
    err = TtyStream()
    console = Console(stream=TtyStream(), error_stream=err, force_color=False)
    live = LiveStatus(console, enabled=True)
    live.start("Executing")
    live.stop()
    assert "\x1b[" not in err.getvalue()


def test_live_line_respects_no_color_env(monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    err = TtyStream()
    console = Console(stream=TtyStream(), error_stream=err)
    assert console.color is False
    live = LiveStatus(console, enabled=True)
    live.start("Executing")
    live.stop()
    assert "\x1b[" not in err.getvalue()


def test_live_line_non_tty_prints_and_dedupes():
    err = io.StringIO()
    console = Console(stream=io.StringIO(), error_stream=err, force_color=False)
    live = LiveStatus(console, enabled=False)
    live.start("Preparing workspace")
    live.set_activity("reading files")
    live.set_activity("reading files")
    live.stop()
    text = err.getvalue()
    assert text.count("reading files") == 1
    assert "Preparing workspace" in text


def test_live_line_truncates_long_activity():
    err = TtyStream()
    console = Console(stream=TtyStream(), error_stream=err, force_color=False)
    live = LiveStatus(console, enabled=True)
    line = live.format_line("*", "Executing", "y" * 400, 12.0)
    assert len(line) <= console.terminal_width()
    assert console.ellipsis in line


def test_live_line_truncates_with_ascii_ellipsis():
    err = TtyStream()
    console = Console(stream=TtyStream(), error_stream=err, force_color=False, ascii_only=True)
    live = LiveStatus(console, enabled=True)
    line = live.format_line("*", "Executing", "y" * 400, 12.0)
    assert len(line) <= console.terminal_width()
    assert line.endswith("...") or "..." in line


def test_live_line_includes_clock():
    err = TtyStream()
    console = Console(stream=TtyStream(), error_stream=err, force_color=False)
    live = LiveStatus(console, enabled=True)
    line = live.format_line("*", "Executing", "", 75.0)
    assert "[01:15]" in line


def test_live_format_line_has_no_ansi_by_default():
    console = Console(stream=TtyStream(), error_stream=TtyStream(), force_color=False)
    live = LiveStatus(console, enabled=True)
    assert "\x1b[" not in live.format_line("*", "Executing", "reading", 1.0)
