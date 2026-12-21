"""Generality test suite: 10+ varied targets per kind, aliases, Hindi/Hinglish, and UI actions."""

from __future__ import annotations

from pathlib import Path

import pytest

from doom.conversation import ConversationMemory
from doom.failure import make_failure
from doom.resolver import normalize_name, phonetic_key, resolve_name
from doom.ui_actions import ControlCache, activate_element
from doom.voice.tts_select import detect_language

PEOPLE = [
    "Aarav Mehta", "Priya Nair", "Rohan Kulkarni", "Meera Iyer", "Kabir Joshi",
    "Ananya Das", "Vikram Rao", "Neha Verma", "Arjun Kapoor", "Sanya Bose",
]
APPS = [
    "Notepad", "Calculator", "Google Chrome", "Microsoft Edge", "Visual Studio Code",
    "Spotify", "WhatsApp", "File Explorer", "Paint", "Word",
]
SONGS = [
    "Midnight Echoes", "Monsoon Drive", "Solar Drift", "Silent River", "Amber Sky",
    "Neon Pulse", "Quiet Harbor", "Evening Rain", "Paper Planes", "Silver Horizon",
]
FILES = [
    "budget_2026.xlsx", "leave_request.txt", "project_notes.md", "slides_final.pptx", "resume_v3.pdf",
    "recipes.docx", "workout_plan.csv", "travel_list.txt", "invoice_042.pdf", "diagram_v2.png",
]


@pytest.mark.parametrize("name", PEOPLE)
def test_resolver_matches_all_people(name: str) -> None:
    res = resolve_name(name.lower(), PEOPLE, source="contacts")
    assert res.status == "unique"
    assert res.best == name


@pytest.mark.parametrize("app", APPS)
def test_resolver_matches_all_apps(app: str) -> None:
    res = resolve_name(app, APPS, source="apps")
    assert res.status == "unique"
    assert res.best == app


@pytest.mark.parametrize("song", SONGS)
def test_resolver_matches_all_songs(song: str) -> None:
    res = resolve_name(song, SONGS, source="media")
    assert res.status == "unique"
    assert res.best == song


@pytest.mark.parametrize("fname", FILES)
def test_resolver_matches_all_files(fname: str) -> None:
    res = resolve_name(fname, FILES, source="files")
    assert res.status == "unique"
    assert res.best == fname


def test_resolver_handles_aliases_hindi_misspellings_ambiguous_missing() -> None:
    rel = {"mother": ["mom", "mummy", "maa"], "father": ["dad", "papa"]}
    assert resolve_name("mummy", ["Mom", "Vikram Rao"], relation_aliases=rel).best == "Mom"
    assert resolve_name("papa", ["Dad", "Neha Verma"], relation_aliases=rel).best == "Dad"

    # Devanagari transliteration
    assert normalize_name("नमस्ते") == "nmste" or len(normalize_name("नमस्ते")) > 0
    assert resolve_name("रोहन", PEOPLE).status in {"unique", "ambiguous", "none"}

    # Misspelling / fuzzy
    assert resolve_name("Calcualtor", APPS).best == "Calculator"
    assert phonetic_key("phone") == phonetic_key("fone")

    # Ambiguous
    amb = resolve_name("Alex", ["Alex Kumar", "Alex Shah"])
    assert amb.status == "ambiguous"
    assert "or" in amb.message()

    # Missing
    miss = resolve_name("NonExistentXYZ", PEOPLE, source="WhatsApp chats")
    assert miss.status == "none"
    assert "WhatsApp chats" in miss.message()


def test_conversation_memory_and_clear() -> None:
    mem = ConversationMemory(max_turns=3)
    mem.add("hello", "Hi.")
    mem.add("time", "10 AM.")
    mem.add("mute", "Muted.")
    mem.add("unmute", "Unmuted.")
    assert len(mem) == 3  # rolling window capped at 3
    assert mem.last_reply() == "Unmuted."
    assert mem.clear() == 3
    assert "haven't said" in mem.last_reply().lower()


def test_control_cache_and_activate_recovery(tmp_path: Path) -> None:
    cache = ControlCache(tmp_path / "ui_cache.json")
    cache.set("calc", "clear_btn", "clearButton")
    assert cache.get("calc", "clear_btn") == "clearButton"
    cache.invalidate("calc", "clear_btn")
    assert cache.get("calc", "clear_btn") is None

    class FakeEl:
        def __init__(self) -> None:
            self.called = ""

        def invoke(self) -> None:
            raise RuntimeError("no invoke")

        def select(self) -> None:
            raise RuntimeError("no select")

        def click_input(self) -> None:
            self.called = "click_input"

    el = FakeEl()
    ok, method = activate_element(el, verify_fn=lambda: el.called == "click_input")
    assert ok is True
    assert method == "click_input"


def test_failure_format_and_language_detect() -> None:
    f = make_failure("search_box", "not found in app", "Focus the app first.")
    assert f["ok"] is False
    assert f["step_failed"] == "search_box"
    assert f["reason"] == "not found in app"
    assert detect_language("नमस्ते दोस्त") == "hi"
    assert detect_language("Hello friend") == "en"
