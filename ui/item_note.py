"""The line or two about the selected item at the foot of every screen that lists items."""

from __future__ import annotations

import textwrap
from typing import Any

from data.colors import HEADER_TEXT
from game.item_notes import item_note

NOTE_HEIGHT = 3  # rows to keep free for it, the blank one above included


def print_item_note(console: Any, item: dict[str, Any] | None, x: int, bottom: int, width: int) -> None:
    """Print what *item* is for on the rows ending just above *bottom*."""
    top = bottom - NOTE_HEIGHT + 1
    for row, line in enumerate(textwrap.wrap(item_note(item), width=max(10, width))[: NOTE_HEIGHT - 1]):
        console.print(x=x, y=top + row, string=line, fg=HEADER_TEXT)
