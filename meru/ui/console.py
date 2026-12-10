"""Meru terminal identity built on the Python standard library.

The console degrades gracefully: ANSI colour is only emitted for a real TTY
when the platform supports it and ``NO_COLOR`` is not set.  Non-UTF terminals
receive ASCII framing and spinners.
"""

from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass
from typing import Optional, TextIO

_RESET = "\x1b[0m"
_COLORS = {
    "cyan": "\x1b[36m",
    "green": "\x1b[32m",
    "yellow": "\x1b[33m",
    "red": "\x1b[31m",
    "dim": "\x1b[2m",
    "bold": "\x1b[1m",
}

_ASCII_SPINNER = ("|", "/", "-", "\\")
_UNICODE_SPINNER = ("\u280b", "\u2819", "\u2839", "\u2838", "\u283c", "\u2834", "\u2826", "\u2827")

_STDOUT_HANDLE = -11
_STDERR_HANDLE = -12
_ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004


def _enable_windows_vt(stream: TextIO) -> bool:
    if os.name != "nt":
        return True
    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle_id = _STDOUT_HANDLE if stream is sys.stdout else _STDERR_HANDLE
        handle = kernel32.GetStdHandle(handle_id)
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | _ENABLE_VIRTUAL_TERMINAL_PROCESSING))
    except (AttributeError, OSError, ValueError):
        return False


def _supports_unicode(stream: TextIO) -> bool:
    encoding = (getattr(stream, "encoding", "") or "").lower().replace("-", "").replace("_", "")
    return "utf8" in encoding or "utf16" in encoding or "utf32" in encoding


def _is_tty(stream: TextIO) -> bool:
    try:
        return bool(stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


# Box-drawing and block glyphs have no cp1252 equivalent; map them to ASCII.
_ASCII_TRANSLATION = str.maketrans(
    {
        "\u2500": "-",
        "\u2503": "|",
        "\u2502": "|",
        "\u2588": "#",
        "\u2591": ".",
        "\u2026": "...",
        "\u2022": "-",
        "\u00b7": "-",
        "\u280b": "|",
        "\u2819": "/",
        "\u2839": "-",
        "\u2838": "\\",
        "\u283c": "|",
        "\u2834": "/",
        "\u2826": "-",
        "\u2827": "\\",
    }
)


def _ascii_fallback(text: str) -> str:
    return str(text).translate(_ASCII_TRANSLATION).encode("ascii", "replace").decode("ascii")


@dataclass
class Console:
    """A tiny, dependency-free terminal renderer.

    ``force_color`` and ``ascii_only`` exist so tests can render deterministically
    without depending on the CI terminal.
    """

    stream: Optional[TextIO] = None
    error_stream: Optional[TextIO] = None
    verbose: bool = False
    force_color: Optional[bool] = None
    ascii_only: Optional[bool] = None

    def __post_init__(self) -> None:
        self.stream = self.stream or sys.stdout
        self.error_stream = self.error_stream or sys.stderr
        self.verbose = bool(self.verbose)
        if self.ascii_only is None:
            self.ascii_only = not _supports_unicode(self.stream)
        if self.force_color is None:
            self.color = self._detect_color()
        else:
            self.color = bool(self.force_color)
        self.width = 48

    # ------------------------------------------------------------------
    # Low-level writing
    # ------------------------------------------------------------------
    def _detect_color(self) -> bool:
        if os.environ.get("NO_COLOR") is not None:
            return False
        if os.environ.get("TERM", "").lower() == "dumb":
            return False
        if not _is_tty(self.stream):
            return False
        return _enable_windows_vt(self.stream)

    def is_tty(self, stream: Optional[TextIO] = None) -> bool:
        return _is_tty(stream or self.stream)

    def paint(self, text: str, color: str) -> str:
        if not self.color or color not in _COLORS:
            return text
        return f"{_COLORS[color]}{text}{_RESET}"

    def write(self, text: str = "", *, stream: Optional[TextIO] = None, end: str = "\n") -> None:
        target = stream or self.stream
        try:
            target.write(text + end)
            target.flush()
        except UnicodeEncodeError:
            # A non-UTF console (e.g. cp1252) cannot render box drawing glyphs.
            # Degrade to ASCII instead of crashing the whole launcher.
            try:
                target.write(_ascii_fallback(text) + end)
                target.flush()
            except (AttributeError, OSError, ValueError, UnicodeEncodeError):
                pass
        except (AttributeError, OSError, ValueError):
            pass

    def write_error(self, text: str = "") -> None:
        self.write(text, stream=self.error_stream)

    # ------------------------------------------------------------------
    # Structure
    # ------------------------------------------------------------------
    def rule(self, char: Optional[str] = None) -> None:
        glyph = char or ("-" if self.ascii_only else "\u2500")
        self.write(self.paint(glyph * self.width, "dim"))

    def section(self, title: str) -> None:
        self.write()
        self.rule()
        self.write(self.paint(title, "cyan"))
        self.rule()

    def kv(self, label: str, value: str, *, color: str = "") -> None:
        rendered = self.paint(str(value), color) if color else str(value)
        self.write(f"{self.paint(label + ':', 'dim')} {rendered}")

    def step(self, text: str) -> None:
        glyph = "-" if self.ascii_only else "\u2022"
        self.write(f"{self.paint(glyph, 'cyan')} {text}")

    def status(self, text: str) -> None:
        self.write(self.paint(text, "dim"))

    def info(self, text: str) -> None:
        self.write(text)

    def success(self, text: str) -> None:
        self.write(self.paint(text, "green"))

    def warning(self, text: str) -> None:
        self.write(self.paint(text, "yellow"))

    def error(self, text: str) -> None:
        self.write(self.paint(text, "red"), stream=self.error_stream)

    def bullet_list(self, items: list[str], *, color: str = "") -> None:
        for item in items:
            self.write(f"  - {self.paint(item, color) if color else item}")

    def spinner_frames(self) -> tuple[str, ...]:
        return _ASCII_SPINNER if self.ascii_only else _UNICODE_SPINNER

    # ------------------------------------------------------------------
    # Glyphs and geometry
    # ------------------------------------------------------------------
    @property
    def vbar(self) -> str:
        """Vertical accent used for the launcher prompt box."""
        return "|" if self.ascii_only else "\u2503"

    @property
    def ellipsis(self) -> str:
        return "..." if self.ascii_only else "\u2026"

    @property
    def dot(self) -> str:
        return "*" if self.ascii_only else "\u00b7"

    def terminal_width(self, fallback: int = 80) -> int:
        """Best-effort terminal width; never smaller than a readable minimum."""
        try:
            import shutil

            columns = shutil.get_terminal_size((fallback, 24)).columns
        except (OSError, ValueError):  # pragma: no cover - defensive
            columns = fallback
        return max(20, columns)

    def clear_screen(self) -> None:
        """Clear only when ANSI is actually usable, so logs stay readable."""
        if not self.color:
            return
        try:
            self.stream.write("\x1b[2J\x1b[H")
            self.stream.flush()
        except (AttributeError, OSError, ValueError):  # pragma: no cover
            pass

    # ------------------------------------------------------------------
    # Agent output (verbose mode)
    # ------------------------------------------------------------------
    def agent_output(self, stream_name: str, text: str) -> None:
        if not text:
            return
        prefix = "agent stderr: " if stream_name == "stderr" else "agent: "
        for line in text.splitlines():
            if line.strip():
                self.write(self.paint(prefix + line, "dim"), stream=self.error_stream)
