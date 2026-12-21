"""Tests for Phase 4B: Browser Foundation + Persistent Task Memory Integration."""

from __future__ import annotations

import time
from unittest.mock import patch

from doom.browser_memory import learn_browser_workflow, replay_browser_workflow
from doom.browser_window import BrowserInfo
from doom.config import load_config
from doom.intent import extract_intent
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.task_memory import TaskMemoryStore


def _make_reg(tmp_path):
    cfg = load_config()
    ks = KillSwitch()
    reg = ToolRegistry(
        allowlist=cfg.allowlist,
        permission_map=cfg.permissions,
        action_logger=ActionLogger(tmp_path / "actions.jsonl"),
        confirmation_gate=ConfirmationGate(lambda *_: False),
        kill_switch=ks,
    )
    return reg


def test_learn_and_replay_browser_workflow_with_new_urls(tmp_path) -> None:
    store = TaskMemoryStore(tmp_path / "tm.db")
    reg = _make_reg(tmp_path)

    ok, _ = learn_browser_workflow(
        store,
        signature="open ordered tabs",
        urls=["https://alpha.example", "https://beta.example"],
        browser="brave",
        new_window=False,
        latency_ms=1450.0,
    )
    assert ok is True
    # Execution recipe and state snapshot are strictly separated
    assert store.get_state("browser:brave:last_verified")["value"]["tab_urls_count"] == 2

    called_args: list[dict] = []
    reg.register("browser_list_tabs", "list", lambda browser="": {"ok": True, "window_count": 1, "tab_count": 3})

    def fake_open(urls, browser="", new_window=False):
        called_args.append({"urls": urls, "browser": browser, "new_window": new_window})
        return {"ok": True, "verified": True, "verification_evidence": f"Opened {len(urls)} tabs in {browser}.", "message": "Opened."}

    reg.register("browser_open_tabs", "open", fake_open)

    fake_b = BrowserInfo("brave", "brave", r"C:\brave.exe", "os_default")
    intent = extract_intent("open https://x.org and https://y.org in the same window", known_browsers=["brave", "chrome"])
    with patch("doom.browser_memory.resolve_browser", return_value=fake_b):
        t0 = time.perf_counter()
        res = replay_browser_workflow(
            store,
            reg,
            recipe_signature="open ordered tabs",
            urls=["https://x.org", "https://y.org"],
            intent=intent,
        )
        cached_ms = (time.perf_counter() - t0) * 1000.0

    assert res["ok"] is True
    assert res["verified"] is True
    assert res["live_windows_before"] == 1
    assert res["live_tabs_before"] == 3
    assert called_args == [{"urls": ["https://x.org", "https://y.org"], "browser": "brave", "new_window": False}]
    assert cached_ms < 500.0  # Much faster than cold LLM planning (~3153 ms)


def test_replay_respects_explicit_new_window_over_recipe_default(tmp_path) -> None:
    store = TaskMemoryStore(tmp_path / "tm.db")
    reg = _make_reg(tmp_path)
    learn_browser_workflow(store, signature="open ordered tabs", urls=["https://a.com"], browser="brave", new_window=False)

    seen: list[dict] = []
    reg.register("browser_list_tabs", "list", lambda browser="": {"ok": True, "window_count": 1, "tab_count": 2})
    reg.register("browser_open_tabs", "open", lambda urls, browser="", new_window=False: (seen.append({"new_window": new_window, "browser": browser}), {"ok": True, "verified": True})[1])

    fake_b = BrowserInfo("firefox", "firefox", r"C:\firefox.exe", "explicit")
    intent = extract_intent("open https://z.org in firefox in a new window", known_browsers=["brave", "firefox"])
    with patch("doom.browser_memory.resolve_browser", return_value=fake_b):
        res = replay_browser_workflow(
            store,
            reg,
            recipe_signature="open ordered tabs",
            urls=["https://z.org"],
            intent=intent,
        )
    assert res["ok"] is True
    assert seen == [{"new_window": True, "browser": "firefox"}]


def test_stale_browser_recipe_stops_replaying_after_failures(tmp_path) -> None:
    store = TaskMemoryStore(tmp_path / "tm.db")
    reg = _make_reg(tmp_path)
    learn_browser_workflow(store, signature="open ordered tabs", urls=["https://a.com"], browser="brave")

    reg.register("browser_list_tabs", "list", lambda browser="": {"ok": True, "window_count": 0, "tab_count": 0})
    reg.register("browser_open_tabs", "open", lambda urls, browser="", new_window=False: {"ok": False, "verified": False, "error": "window crashed"})

    fake_b = BrowserInfo("brave", "brave", r"C:\brave.exe", "os_default")
    intent = extract_intent("open https://a.com", known_browsers=["brave"])
    with patch("doom.browser_memory.resolve_browser", return_value=fake_b):
        r1 = replay_browser_workflow(store, reg, recipe_signature="open ordered tabs", urls=["https://a.com"], intent=intent)
        assert r1["ok"] is False
        assert r1["stale"] is False
        r2 = replay_browser_workflow(store, reg, recipe_signature="open ordered tabs", urls=["https://a.com"], intent=intent)
        assert r2["ok"] is False
        assert r2["stale"] is True
        # Third attempt refuses blind replay immediately!
        r3 = replay_browser_workflow(store, reg, recipe_signature="open ordered tabs", urls=["https://a.com"], intent=intent)
        assert r3["ok"] is False
        assert r3["step_failed"] == "recipe_unavailable"
