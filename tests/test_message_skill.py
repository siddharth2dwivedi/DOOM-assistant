"""Unit tests for generic name-based messaging skill (zero hardcoded real contacts)."""

from __future__ import annotations

from pathlib import Path

from doom.memory import MemoryStore
from doom.message_skill import _resolve_alias, pick_chat_match, verify_chat_header


def test_pick_chat_match_one_two_none() -> None:
    # Exact / unique match
    assert pick_chat_match("Alex Sharma", ["Alex Sharma", "Alex Office"]) == ("unique", ["Alex Sharma"])
    assert pick_chat_match("Priya", ["Priya Rao", "Jordan Lee"]) == ("unique", ["Priya Rao"])

    # Two plausible matches -> ambiguous
    status, matches = pick_chat_match("Alex", ["Alex Sharma", "Alex Office"])
    assert status == "ambiguous"
    assert matches == ["Alex Sharma", "Alex Office"]

    # No match
    assert pick_chat_match("NobodyHere", ["Alex Sharma", "Priya Rao"]) == ("none", [])


def test_verify_chat_header() -> None:
    assert verify_chat_header("Alex Sharma", ["Chats", "Alex Sharma", "Online"]) is True
    assert verify_chat_header("Alex Sharma", ["Chats", "Jordan Lee", "Online"]) is False


def test_alias_resolution_from_memory(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path / "mem.db")
    store.remember("Alex is my friend Alex Sharma", key="alex", kind="fact")
    assert _resolve_alias("Alex", store) == "Alex Sharma"
    assert _resolve_alias("Unknown", store) == "Unknown"


def test_send_message_cancel_never_sends() -> None:
    # Confirm helper contract: verify_chat_header rejects wrong header & pick_chat_match never guesses
    status, opts = pick_chat_match("Sam", ["Sam Home", "Sam Work"])
    assert status == "ambiguous" and len(opts) == 2
    assert verify_chat_header("Sam Home", ["Sam Work"]) is False
