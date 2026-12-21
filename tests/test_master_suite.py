"""Phase 7 consolidated generality & master verification suite (Part 10).

Uses varied dummy targets only (zero personal/contact/song names, zero real sends).
"""

from __future__ import annotations

import time
from unittest.mock import patch

import pytest

from doom.agent import AgentLoop
from doom.browser_memory import learn_browser_workflow, replay_browser_workflow
from doom.browser_window import BrowserInfo
from doom.config import load_config
from doom.constraints import validate_plan, validate_step
from doom.intent import extract_intent, resolve_with_hierarchy
from doom.killswitch import KillSwitch
from doom.lessons import LessonsStore, diagnose_correction
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.providers import CircuitBreaker
from doom.registry import ToolRegistry
from doom.router import ModelRouter
from doom.task_memory import TaskMemoryStore, next_incomplete_step


@pytest.mark.parametrize(
    "urls",
    [
        ["https://alpha.example", "https://beta.example"],
        ["https://alpha.example", "https://beta.example", "https://gamma.example"],
        ["https://alpha.example", "https://beta.example", "https://gamma.example", "https://delta.example"],
    ],
)
def test_master_browser_ordered_tabs_2_3_4(tmp_path, urls: list[str]) -> None:
    store = TaskMemoryStore(tmp_path / "tm.db")
    cfg = load_config()
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), ConfirmationGate(lambda *_: False), KillSwitch())
    learn_browser_workflow(store, signature=f"open {len(urls)} tabs", urls=urls, browser="brave", new_window=False)

    seen_urls: list[list[str]] = []
    reg.register("browser_list_tabs", "list", lambda browser="": {"ok": True, "window_count": 1, "tab_count": 1})
    reg.register(
        "browser_open_tabs",
        "open",
        lambda urls, browser="", new_window=False: (seen_urls.append(list(urls)), {"ok": True, "verified": True, "tab_count": 1 + len(urls)})[1],
    )

    intent = extract_intent("open " + ", ".join(urls) + " in order in the same window", known_browsers=["brave", "firefox"])
    with patch("doom.browser_memory.resolve_browser", return_value=BrowserInfo("brave", "brave", r"C:\brave.exe", "os_default")):
        res = replay_browser_workflow(store, reg, recipe_signature=f"open {len(urls)} tabs", urls=urls, intent=intent)
    assert res["ok"] is True
    assert res["verified"] is True
    assert seen_urls == [urls]


@pytest.mark.parametrize(
    "platform",
    ["youtube", "apple music", "soundcloud", "vlc", "deezer"],
)
def test_master_explicit_platform_never_overridden(platform: str) -> None:
    intent = extract_intent(f"play ambient instrumental on {platform}", known_platforms=["spotify", platform])
    for provider in ("local", "gemini", "nvidia", "groq"):
        check = validate_step(intent, "spotify_play", {"query": "ambient instrumental"}, provider=provider)
        assert check.ok is False
        assert check.violations[0].constraint_kind == "platform"


def test_master_correction_reused_as_subordinate_lesson(tmp_path) -> None:
    lessons = LessonsStore(tmp_path / "tm.db")
    diag = diagnose_correction("Use Firefox instead.", last_trace={"tool": "browser_open_tabs", "browser": "brave"})
    assert diag.is_correction is True
    ok, _ = lessons.save_lesson(diag)
    assert ok is True

    hint = lessons.get_preference_hint("browser_or_app")
    assert hint == "firefox"
    # Future task with NO explicit browser uses the learned lesson
    assert resolve_with_hierarchy(explicit=None, learned_lesson=hint) == ("firefox", "learned_lesson")
    # Future task WITH explicit browser overrides the learned lesson
    assert resolve_with_hierarchy(explicit="edge", learned_lesson=hint) == ("edge", "explicit")


def test_master_order_validation_and_partial_resume() -> None:
    intent = extract_intent("open siteone.example, sitetwo.example and sitethree.example in order")
    ok_plan = validate_plan(
        intent,
        [
            {"tool": "open_url", "args": {"url": "https://siteone.example"}},
            {"tool": "open_url", "args": {"url": "https://sitetwo.example"}},
            {"tool": "open_url", "args": {"url": "https://sitethree.example"}},
        ],
    )
    assert ok_plan.ok is True

    bad_plan = validate_plan(
        intent,
        [
            {"tool": "open_url", "args": {"url": "https://sitetwo.example"}},
            {"tool": "open_url", "args": {"url": "https://siteone.example"}},
            {"tool": "open_url", "args": {"url": "https://sitethree.example"}},
        ],
    )
    assert bad_plan.ok is False

    steps = [{"tool": "open_app"}, {"tool": "focus_window"}, {"tool": "type_text"}]
    assert next_incomplete_step(steps, {0}) == 1


def test_master_task_memory_lookup_speed_and_breaker(tmp_path) -> None:
    store = TaskMemoryStore(tmp_path / "tm.db")
    store.save_verified_recipe(
        signature="open demo app",
        category="app_launch",
        steps=[{"tool": "open_app", "args": {"app_name": "calculator"}}],
        latency_ms=3153.2,
    )
    t0 = time.perf_counter()
    rec = store.lookup_exact("open demo app")
    lookup_ms = (time.perf_counter() - t0) * 1000.0
    assert rec is not None
    assert lookup_ms < 50.0  # Orders of magnitude faster than cold LLM planning

    cfg = load_config()
    cb = CircuitBreaker(failure_threshold=1, cooldown_seconds=60.0)
    router = ModelRouter(cfg, circuit_breaker=cb)
    router.record("small", latency_ms=200.0, ok=False)
    assert router.pick(multi_step=False).kind == "nvidia"
    assert router.pick(multi_step=True).kind == "rules"
