"""Tests for Phase 3: Persistent SQLite Task Memory & Execution Cache."""

from __future__ import annotations

from doom.agent import AgentLoop
from doom.config import load_config
from doom.fast_path import match_fast_path
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger, LatencyLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.task_memory import (
    TaskMemoryStore,
    instantiate_recipe,
    next_incomplete_step,
    parameterize_step_args,
    register_task_memory_tools,
)


def test_task_memory_save_exact_semantic_and_latency_stats(tmp_path) -> None:
    store = TaskMemoryStore(tmp_path / "task_memory.db")
    ok, _ = store.save_verified_recipe(
        signature="open calculator",
        category="app_launch",
        steps=[{"tool": "open_app", "args": {"app_name": "calculator"}}],
        postconditions=["window_exists:calculator"],
        latency_ms=120.0,
    )
    assert ok is True
    store.save_verified_recipe(
        signature="open calculator",
        category="app_launch",
        steps=[{"tool": "open_app", "args": {"app_name": "calculator"}}],
        latency_ms=80.0,
    )
    rec = store.lookup_exact("open calculator")
    assert rec is not None
    assert rec.success_count == 2
    assert rec.avg_ms == 100.0
    assert rec.median_ms == 100.0
    assert rec.is_replay_safe() is True

    sem = store.lookup_semantic("please open calculator now")
    assert sem is not None
    assert sem.signature == "open calculator"


def test_task_memory_parameterization_and_reuse(tmp_path) -> None:
    store = TaskMemoryStore(tmp_path / "task_memory.db")
    tmpl_args, extracted = parameterize_step_args("browser_open_tabs", {"urls": ["https://a.com", "https://b.com"], "browser": "brave"})
    assert tmpl_args["urls"] == ["{url_1}", "{url_2}"]
    assert extracted["browser"] == "brave"

    store.save_verified_recipe(
        signature="open {url_1} and {url_2} in {browser}",
        category="browser",
        steps=[{"tool": "browser_open_tabs", "args": tmpl_args}],
    )
    rec = store.lookup_exact("open {url_1} and {url_2} in {browser}")
    assert rec is not None
    filled = instantiate_recipe(rec, {"url_1": "https://x.org", "url_2": "https://y.org", "browser": "firefox"})
    assert filled == [{"tool": "browser_open_tabs", "args": {"urls": ["https://x.org", "https://y.org"], "browser": "firefox"}}]


def test_task_memory_stale_invalidation_and_non_idempotent_block(tmp_path) -> None:
    store = TaskMemoryStore(tmp_path / "task_memory.db")
    store.save_verified_recipe(
        signature="focus dashboard window",
        category="window",
        steps=[{"tool": "focus_window", "args": {"title_query": "dashboard"}}],
    )
    rec = store.lookup_exact("focus dashboard window")
    assert rec is not None
    assert store.record_failure(rec.id, "missing") is False
    assert store.record_failure(rec.id, "missing again") is True
    assert store.lookup_exact("focus dashboard window") is None
    assert store.lookup_exact("focus dashboard window", include_stale=True).stale is True

    # Non-idempotent recipe is NEVER replay-safe
    store.save_verified_recipe(
        signature="send message to contact",
        category="messaging",
        steps=[{"tool": "send_message_by_name", "args": {"app": "whatsapp", "recipient_name": "Alex", "message": "secret body"}}],
    )
    msg_rec = store.lookup_exact("send message to contact")
    assert msg_rec is not None
    assert msg_rec.is_replay_safe() is False
    # Private message content was stripped!
    assert msg_rec.steps[0]["args"]["message"] == "{content}"


def test_task_memory_privacy_filter_and_state_separation(tmp_path) -> None:
    store = TaskMemoryStore(tmp_path / "task_memory.db")
    ok, _ = store.save_verified_recipe(
        signature="login with password 123",
        category="auth",
        steps=[{"tool": "type_text", "args": {"text": "my otp is 999999"}}],
    )
    assert ok is False

    # Execution memory vs state memory remain strictly separate
    store.record_state("app:calculator", {"open": True})
    assert store.get_state("app:calculator")["value"] == {"open": True}
    assert store.lookup_exact("app:calculator") is None


def test_partial_workflow_resumption() -> None:
    steps = [
        {"tool": "open_app", "args": {"app_name": "notepad"}},
        {"tool": "focus_window", "args": {"title_query": "notepad"}},
        {"tool": "type_text", "args": {"text": "hello"}},
    ]
    assert next_incomplete_step(steps, set()) == 0
    assert next_incomplete_step(steps, {0}) == 1
    assert next_incomplete_step(steps, {0, 1}) == 2
    assert next_incomplete_step(steps, {0, 1, 2}) is None


def test_agent_loop_reuses_verified_task_memory_with_zero_llm_calls(tmp_path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    reg = ToolRegistry(
        allowlist={"open_app", "get_active_window"},
        permission_map={"open_app": "READ", "get_active_window": "READ"},
        action_logger=ActionLogger(tmp_path / "a.jsonl"),
        confirmation_gate=ConfirmationGate(lambda *_: False),
        kill_switch=ks,
    )
    store = TaskMemoryStore(tmp_path / "tm.db")
    store.save_verified_recipe(
        signature="open calculator app",
        category="app_launch",
        steps=[{"tool": "open_app", "args": {"app_name": "calculator"}}],
    )
    reg.register("get_active_window", "w", lambda: {"ok": True, "title": "Desktop"})
    reg.register("open_app", "o", lambda app_name: {"ok": True, "verified": True, "message": f"Opened {app_name}."})

    llm_calls = 0

    def fail_if_called(g, h, o):
        nonlocal llm_calls
        llm_calls += 1
        raise AssertionError("LLM planner should NOT have been called on a verified task-memory hit!")

    loop = AgentLoop(
        config=cfg,
        registry=reg,
        kill_switch=ks,
        latency_logger=LatencyLogger(tmp_path / "l.jsonl"),
        planner_fn=fail_if_called,
        task_memory=store,
    )
    reply = loop.run("open calculator app")
    assert reply == "Opened calculator."
    assert llm_calls == 0


def test_task_memory_commands_and_deletion(tmp_path) -> None:
    store = TaskMemoryStore(tmp_path / "tm.db")
    store.save_verified_recipe(
        signature="open notes",
        category="app_launch",
        steps=[{"tool": "open_app", "args": {"app_name": "notepad"}}],
    )
    ks = KillSwitch()
    reg = ToolRegistry(
        allowlist={"task_memory_list", "task_memory_forget", "task_memory_forget_all", "task_memory_pin"},
        permission_map={"task_memory_list": "READ", "task_memory_forget": "REVERSIBLE", "task_memory_pin": "REVERSIBLE", "task_memory_forget_all": "IRREVERSIBLE"},
        action_logger=ActionLogger(tmp_path / "a.jsonl"),
        confirmation_gate=ConfirmationGate(lambda *_: True),
        kill_switch=ks,
    )
    register_task_memory_tools(reg, store)

    assert match_fast_path("what have you learned", {}) == ("task_memory_list", {})
    assert match_fast_path("forget task notes", {}) == ("task_memory_forget", {"query": "notes"})
    assert match_fast_path("forget all tasks", {}) == ("task_memory_forget_all", {})
    assert reg.dispatch("task_memory_pin", {"query": "notes", "pinned": True})["updated"] == 1
    assert reg.dispatch("task_memory_list")["recipes"][0]["pinned"] is True
    assert reg.dispatch("task_memory_forget", {"query": "notes"})["deleted"] == 1
    assert reg.dispatch("task_memory_list")["recipes"] == []
