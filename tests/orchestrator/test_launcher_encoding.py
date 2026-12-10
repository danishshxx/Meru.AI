from __future__ import annotations

import io
import sys

from meru.ui import launcher
from meru.ui.console import Console, _ascii_fallback


class TtyStream(io.StringIO):
    """UTF-capable fake TTY (the real process stdout may still be cp1252)."""

    encoding = "utf-8"

    def isatty(self) -> bool:
        return True


def test_ascii_fallback_translates_box_glyphs():
    assert _ascii_fallback("\u2503") == "|"
    assert _ascii_fallback("\u2588") == "#"
    assert _ascii_fallback("\u2026") == "..."


def test_banner_degrades_when_process_stdout_cannot_encode(monkeypatch):
    # Simulate a cp1252 console while the injected stream claims UTF-8.
    class Cp1252Stdout(io.StringIO):
        encoding = "cp1252"

    monkeypatch.setattr(sys, "stdout", Cp1252Stdout())

    console = Console(stream=TtyStream(), force_color=False, ascii_only=False)
    rows = launcher.safe_banner_lines(console)
    text = "\n".join(rows)

    # Must be encodable by the real console and still show the wordmark.
    text.encode("cp1252")
    assert "MERU" in text
    assert all(ord(char) < 128 for char in text)


def test_write_never_raises_on_unencodable_stream():
    class Cp1252Stream(io.StringIO):
        encoding = "cp1252"

        def write(self, value):  # type: ignore[override]
            value.encode("cp1252")  # raises UnicodeEncodeError for blocks
            return super().write(value)

    stream = Cp1252Stream()
    console = Console(stream=stream, force_color=False, ascii_only=False)
    # Should not raise; degrades to '#' instead of crashing.
    console.write("\u2588\u2588 MERU")
    assert "#" in stream.getvalue()
