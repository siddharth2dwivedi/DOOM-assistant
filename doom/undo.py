"""Undo stack for REVERSIBLE tools (restores previous state such as volume)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass(frozen=True)
class UndoEntry:
    """A single reversible action paired with its restore callback."""

    tool_name: str
    description: str
    restore: Callable[[], str]


class UndoStack:
    """LIFO stack storing previous states of reversible tool calls."""

    def __init__(self, max_size: int = 20) -> None:
        self._items: list[UndoEntry] = []
        self._max_size = max_size

    def push(self, tool_name: str, description: str, restore: Callable[[], str]) -> None:
        """Record a restore action; drop oldest entries if over max_size."""
        self._items.append(UndoEntry(tool_name=tool_name, description=description, restore=restore))
        if len(self._items) > self._max_size:
            self._items.pop(0)

    def undo_last(self) -> tuple[bool, str]:
        """Execute and remove the most recent undo entry."""
        if not self._items:
            return False, "Nothing to undo."
        entry = self._items.pop()
        message = entry.restore()
        return True, message

    def __len__(self) -> int:
        return len(self._items)
