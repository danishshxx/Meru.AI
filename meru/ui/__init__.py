"""Meru terminal UI (standard library only)."""

from meru.ui.activity import activity_from_output
from meru.ui.console import Console
from meru.ui.live import LiveStatus, format_clock, format_elapsed, truncate_line
from meru.ui.summary import result_label, summary_rows

__all__ = [
    "Console",
    "LiveStatus",
    "activity_from_output",
    "format_clock",
    "format_elapsed",
    "result_label",
    "summary_rows",
    "truncate_line",
]
