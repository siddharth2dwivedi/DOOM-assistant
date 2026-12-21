"""Integration bridge between universal browser foundation and SQLite task memory (Phase 4B).

Guarantees:
- Revalidates browser resolution and live windows/tabs before every replay.
- Never assumes a previously opened tab or window still exists.
- Never lets a learned recipe override explicit Intent hard constraints.
- Verifies every browser action and marks repeatedly failing recipes stale.
"""

from __future__ import annotations

import time
from typing import Any

from doom.browser_window import resolve_browser
from doom.constraints import validate_step
from doom.failure import make_failure
from doom.intent import Intent
from doom.registry import ToolRegistry
from doom.task_memory import TaskMemoryStore, instantiate_recipe, parameterize_step_args
from doom.verifier import verify_action


def learn_browser_workflow(
    task_memory: TaskMemoryStore,
    *,
    signature: str,
    urls: list[str],
    browser: str,
    new_window: bool = False,
    latency_ms: float = 0.0,
) -> tuple[bool, str]:
    """Save a verified parameterized multi-tab browser workflow into task memory."""
    tmpl_args, _ = parameterize_step_args(
        "browser_open_tabs",
        {"urls": list(urls), "browser": browser, "new_window": bool(new_window)},
    )
    ok, msg = task_memory.save_verified_recipe(
        signature=signature,
        category="browser",
        steps=[{"tool": "browser_open_tabs", "args": tmpl_args}],
        postconditions=["tab_count_increased", "url_matches", "browser_matches"],
        target_strategy="default_browser_uia",
        latency_ms=latency_ms,
    )
    if ok:
        # Record completed-state snapshot strictly separate from the reusable recipe.
        task_memory.record_state(
            f"browser:{browser.lower()}:last_verified",
            {"tab_urls_count": len(urls), "new_window": bool(new_window)},
        )
    return ok, msg


def replay_browser_workflow(
    task_memory: TaskMemoryStore,
    registry: ToolRegistry,
    *,
    recipe_signature: str,
    urls: list[str],
    intent: Intent,
    confirmed_browser_preference: str = "",
) -> dict[str, Any]:
    """Revalidate environment & constraints, instantiate recipe with new URLs, execute, and verify."""
    t0 = time.perf_counter()
    rec = task_memory.lookup_exact(recipe_signature, include_stale=False)
    if rec is None:
        return make_failure(
            "recipe_unavailable",
            f"No active (non-stale) recipe found for '{recipe_signature}'.",
            "Re-run through normal planning to rediscover and learn the workflow.",
        )
    if not rec.is_replay_safe():
        return make_failure(
            "recipe_unsafe",
            f"Recipe '{recipe_signature}' is not safe for automatic replay.",
            "Run manually with normal confirmation checks.",
        )

    # 1. Revalidate target browser dynamically (explicit > confirmed preference > OS default).
    binfo = resolve_browser(
        explicit=intent.explicit_browser,
        confirmed_preference=confirmed_browser_preference or None,
    )
    if binfo is None:
        return make_failure("resolve_browser", "Could not resolve any target browser.")

    # 2. Probe live browser state (never assume previous tabs/windows still exist).
    live_probe = registry.dispatch("browser_list_tabs", {"browser": binfo.name})
    live_windows = int(live_probe.get("window_count", 0)) if live_probe.get("ok") else 0
    live_tabs = int(live_probe.get("tab_count", 0)) if live_probe.get("ok") else 0

    # 3. Bind parameters cleanly; explicit container constraint always overrides recipe default.
    params: dict[str, Any] = {"browser": binfo.name}
    for idx, u in enumerate(urls, start=1):
        params[f"url_{idx}"] = u
    inst_steps = instantiate_recipe(rec, params)
    if not inst_steps:
        return make_failure("instantiate_recipe", "Recipe produced zero executable steps.")

    step = inst_steps[0]
    args = dict(step.get("args") or {})
    args["urls"] = list(urls)
    args["browser"] = binfo.name
    if intent.container == "new_window":
        args["new_window"] = True
    elif intent.container in {"same_window", "tab"}:
        args["new_window"] = False

    # 4. Validate against ALL explicit hard constraints before executing.
    chk = validate_step(intent, step["tool"], args, provider="task_memory")
    if not chk.ok:
        return make_failure(
            "constraint_violation",
            chk.summary(),
            "Replan to satisfy all explicit user constraints.",
        )

    # 5. Execute & verify real postconditions.
    result = registry.dispatch(step["tool"], args)
    vr = verify_action(step["tool"], args, result, intent=intent)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    if not result.get("ok") or not vr.verified:
        stale = task_memory.record_failure(rec.id, str(result.get("error") or vr.mismatch))
        return {
            **make_failure(
                "replay_failed",
                f"Browser workflow replay failed verification: {vr.mismatch or result.get('error')}",
                "Marked stale; rediscover on next run." if stale else "Retry via normal planning.",
            ),
            "stale": stale,
            "live_windows_before": live_windows,
            "live_tabs_before": live_tabs,
            "latency_ms": elapsed_ms,
        }

    task_memory.save_verified_recipe(
        signature=rec.signature,
        category=rec.category,
        steps=rec.steps,
        postconditions=rec.postconditions,
        target_strategy=rec.target_strategy,
        latency_ms=elapsed_ms,
    )
    return {
        **result,
        **vr.to_dict(),
        "reused_recipe": rec.signature,
        "browser": binfo.name,
        "browser_source": binfo.source,
        "live_windows_before": live_windows,
        "live_tabs_before": live_tabs,
        "latency_ms": elapsed_ms,
    }
