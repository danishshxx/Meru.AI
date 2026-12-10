"""In-place live status line with a non-TTY fallback.

The status line is intentionally tiny: one spinner glyph, the coarse stage
text, an optional activity summary, and an ``[MM:SS]`` clock.  It is rewritten
in place on interactive terminals and printed as readable lines otherwise.
"""

from __future__ import annotations

import threading
import time
from typing import Optional

from meru.ui.console import Console


def format_elapsed(seconds: float) -> str:
    """Human duration used by the final summary (``1m 05s``)."""
    seconds = max(0.0, seconds)
    if seconds < 60:
        return f"{seconds:.0f}s"
    minutes, remainder = divmod(int(seconds), 60)
    if minutes < 60:
        return f"{minutes}m {remainder:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def format_clock(seconds: float) -> str:
    """Elapsed clock used by the live line (``[MM:SS]``)."""
    total = int(max(0.0, seconds))
    minutes, remainder = divmod(total, 60)
    if minutes < 60:
        return f"[{minutes:02d}:{remainder:02d}]"
    hours, minutes = divmod(minutes, 60)
    return f"[{hours:d}:{minutes:02d}:{remainder:02d}]"


def truncate_line(text: str, width: int, *, ellipsis: str = "...") -> str:
    """Trim ``text`` to ``width`` columns, never mid-way through the ellipsis."""
    text = " ".join(str(text).split())
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= len(ellipsis):
        return text[:width]
    return text[: width - len(ellipsis)].rstrip() + ellipsis


class LiveStatus:
    """Render a spinner and elapsed timer without freezing the terminal.

    On interactive terminals the status line is rewritten in place on stderr.
    On non-TTY output each distinct status is printed as a readable line.

    ``start``/``update``/``stop`` keep their original contract; ``set_activity``
    adds the trailing "latest activity" summary used while an agent streams.
    """

    def __init__(self, console: Console, *, enabled: Optional[bool] = None) -> None:
        self.console = console
        self.enabled = console.is_tty(console.error_stream) if enabled is None else bool(enabled)
        self._text = ""
        self._activity = ""
        self._started = time.monotonic()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._last_nontty = ""
        self._rendered_length = 0

    # ------------------------------------------------------------------
    # Public control
    # ------------------------------------------------------------------
    def start(self, text: str) -> None:
        with self._lock:
            self._text = text
            self._activity = ""
            self._started = time.monotonic()
        if self.enabled:
            if self._thread is None or not self._thread.is_alive():
                self._stop = threading.Event()
                self._thread = threading.Thread(target=self._spin, name="meru-live", daemon=True)
                self._thread.start()
        else:
            self._emit_nontty(text)

    def update(self, text: str) -> None:
        with self._lock:
            changed = text != self._text
            self._text = text
        if not self.enabled and changed:
            self._emit_nontty(self._compose(text, self._activity, 0.0))

    def set_activity(self, activity: str) -> None:
        """Update only the trailing activity summary (agent output heartbeat)."""
        activity = truncate_line(activity or "", self.line_width)
        with self._lock:
            self._activity = activity
            text = self._text
        if not self.enabled:
            self._emit_nontty(self._compose(text, activity, 0.0))

    def stop(self, text: str = "") -> None:
        if self.enabled:
            self._stop.set()
            thread = self._thread
            if thread is not None:
                thread.join(timeout=1.0)
            self._thread = None
            self._clear_line()
        with self._lock:
            self._activity = ""
        if text:
            self._emit_nontty(text)

    def render_once(self, frame: str = "") -> None:
        """Draw exactly one status frame.

        Interactive rendering normally happens on a timer thread; this method
        exists so callers and tests can force a deterministic single frame.
        """
        with self._lock:
            text = self._text
            activity = self._activity
            elapsed = time.monotonic() - self._started
        glyph = frame or self.console.spinner_frames()[0]
        line = self.format_line(glyph, text, activity, elapsed)
        try:
            if self.console.color:
                self.console.error_stream.write("\r" + line + "\x1b[K")
            else:
                padding = max(0, self._rendered_length - len(line))
                self.console.error_stream.write("\r" + line + (" " * padding))
            self.console.error_stream.flush()
        except (AttributeError, OSError, ValueError):  # pragma: no cover
            return
        self._rendered_length = len(line)

    # ------------------------------------------------------------------
    # Geometry
    # ------------------------------------------------------------------
    @property
    def line_width(self) -> int:
        """Maximum activity width so the whole line fits the terminal."""
        # spinner(2) + space + clock(~7) + padding leaves the rest for activity.
        return max(16, self.console.terminal_width() - 12)

    def format_line(self, frame: str, text: str, activity: str, elapsed: float) -> str:
        clock = format_clock(elapsed)
        body = text or "working"
        if activity:
            body = f"{body} {self.console.dot} {activity}"
        available = max(16, self.console.terminal_width() - len(frame) - len(clock) - 4)
        body = truncate_line(body, available, ellipsis=self.console.ellipsis)
        return f"{frame} {body} {clock}"

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------
    def _compose(self, text: str, activity: str, elapsed: float) -> str:
        frames = self.console.spinner_frames()
        return self.format_line(frames[0], text, activity, elapsed)

    def _emit_nontty(self, text: str) -> None:
        if not text or text == self._last_nontty:
            return
        self._last_nontty = text
        self.console.write(self.console.paint(text, "dim"), stream=self.console.error_stream)

    def _clear_line(self) -> None:
        try:
            if self.console.color:
                self.console.error_stream.write("\r\x1b[K")
            else:
                self.console.error_stream.write("\r" + (" " * self._rendered_length) + "\r")
            self.console.error_stream.flush()
        except (AttributeError, OSError, ValueError):
            pass

    def _spin(self) -> None:
        frames = self.console.spinner_frames()
        index = 0
        erase = "\x1b[K" if self.console.color else ""
        while not self._stop.wait(0.1):
            with self._lock:
                text = self._text
                activity = self._activity
                elapsed = time.monotonic() - self._started
            frame = frames[index % len(frames)]
            index += 1
            line = self.format_line(frame, text, activity, elapsed)
            if erase:
                rendered = "\r" + line + erase
            else:
                # No ANSI escape available: pad over the previous line instead.
                padding = max(0, self._rendered_length - len(line))
                rendered = "\r" + line + (" " * padding)
            try:
                self.console.error_stream.write(rendered)
                self.console.error_stream.flush()
            except (AttributeError, OSError, ValueError):
                return
            self._rendered_length = len(line)
