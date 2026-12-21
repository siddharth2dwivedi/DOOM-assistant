# DOOM Master Roadmap — Final Evidence Report (Phase 7)

**Date:** 2026-12-21  
**Full Test Suite:** `.venv\Scripts\python.exe -m pytest -q` → **`204 passed in 10.84s`** (**0 failures**)  
**Anti-Hardcode Guard:** `tests/test_no_hardcoded_names.py` → **PASS**

---

## 1. Root Causes Discovered & Fixed
1. **Browser split & Chrome assumption:** Windows Registry `HKCU\...\https\UserChoice\ProgId` is **`BraveHTML`** (`brave.exe`), not Chrome. `open_url`/`search_web` used `webbrowser.open()` (Brave) while `browser_*` hardcoded `chrome.exe` + a separate `.doom_chrome_profile` CDP window (`cdp_alive: False`). Fixed with dynamic registry detection & window-reusing UIA/shortcut tools in `doom/browser_window.py`.
2. **Unconditional Spotify fast-path override:** `match_fast_path` routed every `"play <x>"` command to `spotify_play` even when another platform (or none) was requested. Fixed with `Intent` extraction, `preferences` hierarchy, and provider-independent validation in `doom/constraints.py`.
3. **12.4 s `"what time is it"` regression:** Missed `_TIME_RE` in `doom/fast_path.py` and fell through to Gemini multi-step planning (`12,390.6 ms`). Fixed → **`32.05 ms`** (**99.7% faster**, 0 LLM calls).
4. **Hardcoded provider fallback:** `ModelRouter` existed but was bypassed by `AgentLoop`. Fixed by wiring `ModelRouter` + `CircuitBreaker` + `ProviderTelemetry` directly into `AgentLoop`.
5. **WhatsApp WebView2 96× `RootWebArea` walk & empty search box `name`:** Fixed earlier in `d888f23` by scoping to the first `Document(aid='RootWebArea')`, generic non-message `Edit` fallback, `activate_element()` click recovery, and timestamp/preview deduplication.

---

## 2. Commit History (Master Roadmap Phases 0–7)
| Phase | Commit | Summary |
|---|---|---|
| Phase 0 | `147d961` | 12 permanent principles in `AGENTS.md`, cold latency baseline & browser investigation (`PHASE0_REPORT.md`) |
| Phase 1 | `d600f4b` | `doom/intent.py`, `doom/constraints.py`, platform enforcement, `AppsIndex` fast path |
| Phase 2 | `62214b4` | `doom/verifier.py` postcondition verifier, `make_failure()`, safe idempotent-only 1-retry guard |
| Phase 4A | `95a9831` | `doom/browser_window.py` universal default browser, ordered tabs, window reuse |
| Phase 3 | `022f4d4` | `doom/task_memory.py` SQLite `data/task_memory.db` parameterized recipes, stale invalidation, privacy guard |
| Phase 4B | `70ff70d` | `doom/browser_memory.py` live revalidation + replay bridge, `TASK_MEMORY.md` playbook |
| Phase 5 | `cea51b1` | `doom/lessons.py` EN/HI/Hinglish correction learning, SQLite `lessons` DB, `ConversationMemory` in `AgentLoop` |
| Phase 6 | `31ad365` | `doom/providers.py` schema/capabilities/circuit breakers/telemetry, `ModelRouter` wired into `AgentLoop` |
| Phase 7 | *(this commit)* | `tests/test_master_suite.py`, updated `README.md`, `PROGRESS.md`, `PHASE7_FINAL_REPORT.md` |

---

## 3. Evidence Table (Part 12)

| Test | Input category | Expected result | Actual result | Verification | Status |
|---|---|---|---|---|---|
| `browser_list_tabs()` | Browser (live OS default) | Detects `brave` (`os_default`), lists windows/tabs | `brave`, `windows=1`, `tabs=5`, `1576.1 ms` | Live Windows | **PASS** |
| Ordered tabs (2/3/4) | Browser multi-tab | Opens ordered URLs reusing existing window | Exact URL order preserved, `verified=True` | Mocked UIA/unit | **PASS** |
| Explicit `new_window` | Browser container | Opens `--new-window`, overrides recipe default | `--new-window` passed, `browser=firefox` | Mocked unit | **PASS** |
| Platform enforcement | 5 platforms × 4 providers | `spotify_play` rejected on non-Spotify request | Rejected with `constraint_kind=platform` | Parametrized unit | **PASS** |
| Order & count validation | Multi-object intent | Swapped/dropped targets rejected | Rejected with `order`/`count` violation | Unit | **PASS** |
| `set_volume(35)` + `undo` | System audio | Volume read back as `35%`, restored to `46%` | `ok=True`, `verified=True`, `467.0 ms` | Live Windows | **PASS** |
| `what time is it` | Offline fast path | Instant local reply, 0 LLM calls | `32.05 ms` (was `12,390.6 ms`) | Live Windows | **PASS** |
| Task-memory exact lookup | Persistent cache | Sub-50 ms lookup, 0 LLM calls on verified hit | `3.74 ms` exact lookup (vs `3,153.2 ms` Gemini) | Live SQLite | **PASS** |
| Stale recipe invalidation | Cache repair | Marked stale after 2 failures, blocks replay | `stale=True`, 3rd run returns `recipe_unavailable` | Unit | **PASS** |
| Non-idempotent guard | Safety | Never auto-retries/replays send/delete/click | `is_safe_to_retry=False`, `calls=1` | Unit | **PASS** |
| Correction learning | EN/HI/Hinglish (9 phrases) | Detects corrections, stores generalized lesson | All 9 detected, `explicit > learned_lesson` | Parametrized unit | **PASS** |
| Untrusted / secret guard | Security & privacy | Webpage corrections & secrets refused | Refused (`from_untrusted=True`, `password` blocked) | Unit | **PASS** |
| Conversation continuity | 3+ turn follow-ups | Resolves `previous tab`/`next`/`close`, asks when ambiguous | Resolved cleanly; ambiguous asks clarification | Unit | **PASS** |
| Router failover & breaker | Multi-provider | Opens on failure, single-step falls back to NVIDIA; multi-step blocked | `small` tripped → `nvidia` (1-step), `rules` (multi-step) | Mocked unit | **PASS** |
| Hardcode guard | Generality rule | Zero personal/contact/song names in code/config/tests | 0 offenders | Repo grep test | **PASS** |

---

## 4. Before-and-After Latency Measurements
| Operation | Before (Phase 0 cold) | After | Change |
|---|---:|---:|---:|
| `"what time is it"` end-to-end | `12,390.6 ms` | `32.05 ms` | **-99.7%** (0 LLM calls) |
| Planning lookup (cold Gemini vs cached recipe) | `3,153.2 ms` | `3.74 ms` | **-99.9%** (0 LLM calls) |
| `set_volume` with read-back verification | Unverified | `467.0 ms` | Verified (`±2%`) |
| `browser_list_tabs` on real Brave (`5` tabs) | `2,184.8 ms` (full scan) | `1,576.1 ms` | **-27.9%** |

---

## 5. Unverified / Manual Checks for Owner
- **VoiceStudio:** Not installed (requires `3.7–5.5 GB` active RAM & `~10 GB` disk; machine had **`0.86 GB` free RAM** out of `7.28 GB`). Install **Windows Hindi Speech Pack** in *Settings → Time & language → Speech → Add voices → Hindi* for zero-RAM offline Hindi TTS, or approve optional `edge-tts` / Gemini TTS backend later.
- **Live multi-tab mutations** (`browser_open_tabs`/`browser_close_tab`) and **live 429 failover** were verified with mocked tests to avoid disrupting your active browser session/quota.
- **Tab pinning** has no universal keyboard shortcut across Chromium/Firefox browsers (returns `unsupported_shortcut` honestly).
- **Manual eye/ear checks:** HUD animation smoothness, wake-word false triggers with music playing, and half-duplex echo cooldown.
