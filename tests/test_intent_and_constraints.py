"""Parametrized tests for Phase 1: Structured Intent, Hard Constraints & Platform Enforcement."""

from __future__ import annotations

import pytest

from doom.agent import AgentLoop
from doom.config import load_config
from doom.constraints import validate_plan, validate_step
from doom.fast_path import match_fast_path
from doom.intent import extract_intent, resolve_with_hierarchy
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.resolver import MatchCandidate, ResolveResult


class _FakeInstalledApp:
    def __init__(self, name: str) -> None:
        self.name = name


class _FakeAppsIndex:
    def __init__(self, mapping: dict[str, str]) -> None:
        self._map = mapping

    def resolve(self, query: str):
        key = query.strip().lower()
        if key in self._map:
            name = self._map[key]
            return ResolveResult("unique", query, "mock", [MatchCandidate(name, 1.0, "exact")]), _FakeInstalledApp(name)
        return ResolveResult("none", query, "mock", []), None


@pytest.mark.parametrize(
    "text,expected_platform",
    [
        ("play acoustic mood on youtube", "youtube"),
        ("play demo track on apple music", "apple music"),
        ("play sample playlist on spotify", "spotify"),
        ("youtube pe sample video chala do", "youtube"),
        ("message Alex hi on telegram", "telegram"),
        ("message Sam hello on discord", "discord"),
    ],
)
def test_extract_intent_explicit_platform(text: str, expected_platform: str) -> None:
    intent = extract_intent(
        text,
        known_platforms=["spotify", "youtube", "apple music", "telegram", "discord"],
    )
    assert intent.explicit_platform == expected_platform
    assert any(c.kind == "platform" and c.value == expected_platform for c in intent.constraints)


@pytest.mark.parametrize(
    "text,expected_browser",
    [
        ("open example.com in brave", "brave"),
        ("open example.org in firefox", "firefox"),
        ("open docs.python.org in edge", "edge"),
        ("open wiki in chrome", "chrome"),
        ("search weather using vivaldi", "vivaldi"),
    ],
)
def test_extract_intent_explicit_browser(text: str, expected_browser: str) -> None:
    intent = extract_intent(text, known_browsers=["chrome", "edge", "brave", "firefox", "vivaldi"])
    assert intent.explicit_browser == expected_browser


@pytest.mark.parametrize(
    "text,expected_container,has_conflict",
    [
        ("open example.com in a new tab", "tab", False),
        ("open example.com in the same window", "same_window", False),
        ("open example.com in a new window", "new_window", False),
        ("open example.com in the same window and in a new window", None, True),
    ],
)
def test_extract_intent_container_and_conflicts(text: str, expected_container: str | None, has_conflict: bool) -> None:
    intent = extract_intent(text)
    assert intent.container == expected_container
    assert intent.has_conflicts() is has_conflict


def test_preference_hierarchy_strict_order() -> None:
    assert resolve_with_hierarchy(
        explicit="alpha", confirmed_preference="beta", learned_lesson="gamma", os_default="delta"
    ) == ("alpha", "explicit")
    assert resolve_with_hierarchy(
        explicit=None, confirmed_preference="beta", learned_lesson="gamma", os_default="delta"
    ) == ("beta", "confirmed_preference")
    assert resolve_with_hierarchy(
        explicit=None, confirmed_preference=None, learned_lesson="gamma", os_default="delta"
    ) == ("gamma", "learned_lesson")
    assert resolve_with_hierarchy(
        explicit=None, confirmed_preference=None, learned_lesson=None, os_default="delta"
    ) == ("delta", "os_default")
    assert resolve_with_hierarchy() == (None, "ask_user")


@pytest.mark.parametrize("provider", ["local", "gemini", "nvidia", "groq"])
def test_validator_blocks_wrong_platform_for_all_providers(provider: str) -> None:
    intent = extract_intent("play ambient music on youtube", known_platforms=["spotify", "youtube"])
    res = validate_step(intent, "spotify_play", {"query": "ambient music", "kind": "top"}, provider=provider)
    assert res.ok is False
    assert res.provider == provider
    assert res.violations[0].constraint_kind == "platform"
    assert "youtube" in res.summary().lower()


@pytest.mark.parametrize("provider", ["gemini", "nvidia", "local"])
def test_validator_blocks_wrong_browser_and_container(provider: str) -> None:
    intent = extract_intent("open example.com in brave in the same window", known_browsers=["brave", "chrome"])
    r1 = validate_step(intent, "browser_navigate", {"url": "https://example.com"}, provider=provider)
    assert r1.ok is False
    assert any(v.constraint_kind == "browser" for v in r1.violations)

    r2 = validate_step(intent, "open_url", {"url": "https://example.com", "new_window": True}, provider=provider)
    assert r2.ok is False
    assert any(v.constraint_kind == "container" for v in r2.violations)


def test_validator_checks_order_and_count() -> None:
    intent = extract_intent("open alpha.com, beta.com and gamma.com in order")
    assert intent.order_required is True
    assert intent.expected_count == 3

    good = validate_plan(
        intent,
        [
            {"tool": "open_url", "args": {"url": "https://alpha.com"}},
            {"tool": "open_url", "args": {"url": "https://beta.com"}},
            {"tool": "open_url", "args": {"url": "https://gamma.com"}},
        ],
    )
    assert good.ok is True

    swapped = validate_plan(
        intent,
        [
            {"tool": "open_url", "args": {"url": "https://beta.com"}},
            {"tool": "open_url", "args": {"url": "https://alpha.com"}},
            {"tool": "open_url", "args": {"url": "https://gamma.com"}},
        ],
    )
    assert swapped.ok is False
    assert any(v.constraint_kind == "order" for v in swapped.violations)

    missing = validate_plan(
        intent,
        [
            {"tool": "open_url", "args": {"url": "https://alpha.com"}},
            {"tool": "open_url", "args": {"url": "https://beta.com"}},
        ],
    )
    assert missing.ok is False
    assert any(v.constraint_kind == "count" for v in missing.violations)


def test_fast_path_never_overrides_explicit_platform() -> None:
    assert match_fast_path("play sample track on youtube", {}, confirmed_music_platform="spotify") is None
    assert match_fast_path("youtube pe sample track bajao", {}, confirmed_music_platform="spotify") is None
    assert match_fast_path("play sample track on spotify", {}, confirmed_music_platform="") == (
        "spotify_play",
        {"query": "sample track", "kind": "top"},
    )
    # Empty confirmed preference -> do NOT silently default to Spotify
    assert match_fast_path("play sample track", {}, confirmed_music_platform="") is None


def test_fast_path_uses_indexed_start_menu_apps_and_time_phrase() -> None:
    fake_idx = _FakeAppsIndex({"sound recorder": "Sound Recorder", "terminal": "Terminal"})
    assert match_fast_path("open sound recorder", {}, apps_index=fake_idx) == (
        "open_app",
        {"app_name": "Sound Recorder"},
    )
    assert match_fast_path("launch terminal", {}, apps_index=fake_idx) == (
        "open_app",
        {"app_name": "Terminal"},
    )
    # Regression fix from Phase 0
    assert match_fast_path("what time is it", {}) == ("tell_time", {})
    assert match_fast_path("what time is it right now?", {}) == ("tell_time", {})


def test_agent_loop_rejects_constraint_violation_and_replans(tmp_path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    reg = ToolRegistry(
        allowlist={"spotify_play", "open_url", "get_active_window"},
        permission_map={"spotify_play": "REVERSIBLE", "open_url": "READ", "get_active_window": "READ"},
        action_logger=ActionLogger(tmp_path / "actions.jsonl"),
        confirmation_gate=ConfirmationGate(lambda *_: False),
        kill_switch=ks,
    )
    called: list[str] = []
    reg.register("get_active_window", "win", lambda: {"ok": True, "title": "Desktop"})
    reg.register("spotify_play", "sp", lambda query, kind="top": (called.append("spotify"), {"ok": True})[1])
    reg.register("open_url", "url", lambda url: (called.append("url"), {"ok": True, "message": "Opened."})[1])

    decisions = iter(
        [
            {"tool": "spotify_play", "args": {"query": "jazz", "kind": "top"}, "provider": "nvidia"},
            {"tool": "open_url", "args": {"url": "https://www.youtube.com/results?search_query=jazz"}, "provider": "gemini"},
            {"done": True, "reply": "Opened on YouTube."},
        ]
    )
    loop = AgentLoop(
        config=cfg,
        registry=reg,
        kill_switch=ks,
        latency_logger=LatencyLogger(tmp_path / "lat.jsonl"),
        planner_fn=lambda g, h, o: next(decisions),
    )
    reply = loop.run("play jazz on youtube")
    assert reply == "Opened on YouTube."
    assert called == ["url"]  # Spotify was REJECTED before execution!
