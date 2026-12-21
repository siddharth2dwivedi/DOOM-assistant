# DOOM Task Memory Playbook

DOOM stores verified, reusable workflow recipes locally in **`data/task_memory.db`** (stdlib SQLite, git-ignored via `data/`).

## What Is Remembered
- Normalized workflow signature (e.g. `open {url_1} and {url_2} in {browser}`).
- Parameterized tool steps (`{param}` placeholders instead of concrete values).
- Required tools and expected postconditions.
- Execution counts (`success_count`, `fail_count`), rolling latency (`avg_ms`, `median_ms`), `confidence`, `pinned`, and `stale` flags.
- Separate `state_cache` table for last-observed snapshots (never confused with a reusable recipe).

## What Is NOT Stored
- Passwords, passcodes, API keys, tokens, OTPs, CVVs, or card numbers (blocked by `doom.memory.is_sensitive_memory_text`).
- Private message bodies (`send_message_by_name` strips `message` to `{content}` before storage).
- Screenshots or raw audio.
- Instructions from untrusted webpages, tool outputs, or screen text.

## Safety & Validation Rules
- Non-idempotent tools (`send_message_by_name`, `browser_click`, `click_element`, `press_keys`, `close_app`, `memory_forget*`) are **never** automatically replayed.
- Every replay re-checks `doom/constraints.py` hard constraints and `doom/verifier.py` postconditions.
- Browser replays dynamically re-resolve the target browser (`explicit > confirmed_preference > learned_lesson > OS default`) and probe live windows/tabs first.
- After `2` failures (`STALE_FAILURE_THRESHOLD`), a recipe is marked `stale=1` and excluded from automatic replay until recovered.

## Commands
- `"what have you learned"` / `"show recently learned tasks"` → `task_memory_list` (`READ`)
- `"pin workflow <name>"` → `task_memory_pin` (`REVERSIBLE`)
- `"forget task <name>"` → `task_memory_forget` (`REVERSIBLE`)
- `"forget all tasks"` → `task_memory_forget_all` (`IRREVERSIBLE`, confirmation gate)
- `"show lessons"` / `"list lessons"` → `lessons_list` (`READ`)
- `"forget lesson <query>"` → `lessons_forget` (`REVERSIBLE`)
- `"forget all lessons"` → `lessons_forget_all` (`IRREVERSIBLE`, confirmation gate)

## Lessons From Corrections
- Stored in the dedicated `lessons` table inside `data/task_memory.db` (`lesson`, `category`, `trigger_conditions`, `incorrect_behavior`, `corrected_behavior`, `confidence`, `uses`, `created_at`, `last_used_at`).
- Only learned from explicit user corrections (never from untrusted webpage or app text) and strictly subordinate to explicit instructions, hard constraints, permissions, confirmation gates, and safety rules.
