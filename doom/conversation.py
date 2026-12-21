"""In-memory rolling conversation history (never written to disk, treated as DATA)."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Turn:
    user: str
    assistant: str


class ConversationMemory:
    """Keeps the last N turns strictly in RAM; cleared on exit or 'forget this conversation'."""

    def __init__(self, max_turns: int = 10) -> None:
        self._turns: deque[Turn] = deque(maxlen=max(1, int(max_turns)))

    def add(self, user_text: str, assistant_reply: str) -> None:
        self._turns.append(Turn(user=user_text, assistant=assistant_reply))

    def clear(self) -> int:
        n = len(self._turns)
        self._turns.clear()
        return n

    def recent(self, limit: int | None = None) -> list[dict[str, str]]:
        items = list(self._turns)
        if limit is not None:
            items = items[-limit:]
        return [{"user": t.user, "assistant": t.assistant} for t in items]

    def last_reply(self) -> str:
        if not self._turns:
            return "I haven't said anything in this conversation yet."
        return self._turns[-1].assistant

    def __len__(self) -> int:
        return len(self._turns)
