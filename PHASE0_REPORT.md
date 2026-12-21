# Phase 0 Report — Principles, Baseline Latency & Browser Investigation

**Date:** 2026-12-21  
**Scope:** Phase 0 only (no application code modified).  
**Test baseline:** `.venv\Scripts\python.exe -m pytest -q` → **`111 passed in 3.90s`**

---

## 1. Permanent Development Principles
Added the 12 permanent development principles to [AGENTS.md](AGENTS.md).

---

## 2. Cold Baseline Latency Measurements
Measured via read-only diagnostic script (no side effects, no private data printed):

| Stage / Operation | Cold Latency (ms) | Notes |
|---|---:|---|
| `config_load` | `36.4` | Reads `config.yaml` + `.env` |
| `runtime_build` | `28.1` | Wires registry, tools, brain, memory |
| `apps_index_refresh_cold` | `4412.3` | `Get-StartApps` indexed `144` apps — **expensive, cache/reuse** |
| `apps_index_resolve_fuzzy` | `15.0` | `"Sniping Tol"` → `unique:Snipping Tool` |
| `fast_path_parse` | `0.1` | Regex local rule matching |
| `fast_path_e2e_tell_time` (`"what time is it"`) | `12390.6` | **Root cause found:** missed `_TIME_RE` in `fast_path.py` and fell through to Gemini multi-step loop! |
| `tool_list_windows` | `5.8` | Win32 `EnumWindows` (`6` windows) |
| `tool_get_active_window` | `2.8` | Win32 foreground title |
| `tool_media_list_sessions` | `181.7` | `winrt` SMTC (`1` session) |
| `agent_compact_observe` | `1.7` | Active window read |
| `gemini_cold_plan` (`gemini-3.5-flash-lite`) | `3153.2` | Single planning call returning tool call |
| `cdp_probe` (`http://127.0.0.1:9222`) | `1031.2` | Timed out because dedicated CDP Chrome was not running |

---

## 3. Browser Architecture Investigation (Real Evidence)

### Actual Windows Default Browser
- Registry `HKCU\Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice\ProgId`: **`BraveHTML`**
- Command: `"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe" --single-argument %1`
- **Why previous runs created separate windows & wrong browser:**
  1. `open_url` and `search_web` (`doom/tools.py`) call `webbrowser.open()` → opens in **Brave** (actual Windows default).
  2. `browser_*` (`doom/browser_tools.py`) hardcode `config.browser_chrome_exe` (`chrome.exe`) and spawn a **separate** `--user-data-dir=.doom_chrome_profile` window on port `9222`.
  3. `BrowserSession.get_page()` always selects `context.pages[0]`, with no multi-tab or window-reuse management.

### Running Browsers UIA Check (No Private Tab Titles Printed)
| Browser Process | `hwnd` | `uia_ok` | `TabItem` count | Address bar (`Edit`) | UIA scan (ms) |
|---|---:|---:|---:|---:|---:|
| `brave` (default) | `66476` | `True` | `5` | `True` | `2184.8` |
| `chrome` | `1771138` | `True` | `2` | `True` | `592.2` |

### Playwright / CDP Check
- `config.browser_cdp_url`: `http://127.0.0.1:9222` (`cdp_alive: False`, probe took `1031.2 ms`)
- `config.browser_chrome_exe`: `C:\Program Files\Google\Chrome\Application\chrome.exe` (`exists: True`)
- Workspace `.doom_chrome_profile`: `exists: True`

---

## 4. Trade-Off Comparison

| Dimension | A. Real Default Browser (UIA + shortcuts) | B. Playwright / CDP (dedicated profile) |
|---|---|---|
| Browser selection | Respects actual Windows default (`BraveHTML` here) | Hardcoded to Chrome unless reconfigured |
| Existing user logins/sessions | **Available immediately** | Separate empty profile (requires re-login) |
| Window reuse | **Reuses existing window naturally** | Spawns a separate Chrome window |
| Tab management (open/switch/close/order) | Reliable via `TabItem` UIA + standard shortcuts (`Ctrl+T`, `Ctrl+L`, `Ctrl+W`, `Ctrl+Shift+T`, `Ctrl+Tab`, `Ctrl+1..8`) | Very reliable via CDP `context.pages` |
| Deep DOM inspection / form filling | Limited (address bar + UIA text only) | **Full DOM access** (`querySelector`, `fill`, `click`) |
| Latency when already open | `592–2185 ms` UIA scan (`~50 ms` for shortcut-only) | Low once CDP connected; `~1031 ms` dead probe + launch delay if cold |
| Safety / sensitive pages | Title/UIA check only | Title + URL + `input[type="password"]` check |

---

## 5. Risks & Recommendation for Phase 4
- **Risks:**
  - UIA `descendants()` on browsers with many tabs takes `~0.6–2.2 s` per full scan; cache tab handles/window info and use keyboard shortcuts when safe.
  - Launching Chromium-family browsers with `--remote-debugging-port` against the user's real profile is blocked/unsafe by modern Chrome/Brave versions.
- **Recommendation (Hybrid, Constraint-Driven):**
  - **Default for navigation, search, multi-tab ordering, switching, closing, reloading, and back/forward:** Use **Option A (actual Windows default browser via registry detection + UIA + standard keyboard shortcuts)** — respects user's real browser (`BraveHTML` or whatever OS default is), reuses existing windows, and keeps real logins.
  - **Use Option B (Playwright/CDP dedicated profile):** Only when a task explicitly requires **deep DOM automation** (clicking/reading complex page elements) or when explicitly requested.
  - **Never assume Chrome** in code; resolve browser via `explicit > confirmed preference > Windows registry default > ask once`.

---

## 6. Readiness for Phase 1
Zero application files were modified in Phase 0. Waiting for owner approval to begin **Phase 1 — Structured Intent, Hard Constraints & Platform Enforcement**.
