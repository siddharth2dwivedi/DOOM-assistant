# DOOM — Personal Computer Agent

Lightweight Windows 11 voice & computer agent with a dark-monarch WebView2 HUD, strict push-to-talk (Groq Whisper → Gemini text function calling → Windows SAPI TTS), offline fast-path rules, config-driven safety gates, SQLite local memory, plugins, MCP client, and universal UIA / SMTC / Playwright CDP control.

## Setup (<= 10 commands)

```powershell
cd c:\Users\siddh\Downloads\DOOM
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env   # add GEMINI_API_KEY (and optional GROQ_API_KEY / NVIDIA_API_KEY)
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m doom --text "open notepad"
.\.venv\Scripts\python.exe -m doom
```

## `.env` Keys (never commit `.env`)
- `GEMINI_API_KEY`: Required for agent planning, function calling, and optional Live API.
- `GROQ_API_KEY`: Fast push-to-talk STT (`whisper-large-v3-turbo`, `~326–466 ms`).
- `NVIDIA_API_KEY`: Optional fallback provider (`config.yaml` tiers `fallback` + `fallback_2`). **Privacy note**: with the NVIDIA fallback on, command text goes to NVIDIA (`integrate.api.nvidia.com`).

## Key `config.yaml` Options
- `preferences`: Editable defaults (`music_platform`, `browser`, `known_browsers`, `known_platforms`). Explicit user instructions **always** override preferences and learned lessons.
- `voice.backend`: `"handsfree"` (wake word + silence endpointing + Groq STT + SAPI TTS), `"hybrid"` (PTT), `"live"` (optional Gemini Live), `"fallback"`.
- `hotkey`: Double Shift activation (`key: "either"`, `double_tap_ms: 350`, `max_tap_hold_ms: 250`, `cooldown_ms: 600`).
- `wake_word.enabled`: `true` (`hey_jarvis` placeholder via `openwakeword`, local mic in RAM only).
- `ui.mode`: `"hud"` (WebView2 `pywebview`) or `"island"` (CustomTkinter fallback). `ui.max_fps: 60`, `ui.reduced_motion: false`, `ui.pilot_cursor: false`.
- `agent`: `max_steps: 10`, `max_gemini_requests_per_command: 10`, `max_ui_elements: 40`.
- `confirm_rules`: Config-driven confirmation categories (`send_message`, `send_email`, `delete`, `pay_or_buy`, `close_unsaved`, `uninstall`, `post_publicly`) and `confirm_close_only_if_unsaved: true`.
- `plugins.enabled`: List plugin names from `plugins/*.py` (all disabled by default).
- `mcp_servers`: Add stdio MCP servers (tools default to `IRREVERSIBLE`; results are `DATA`).
- `browser`: Defaults to the **actual Windows default browser** from the registry (`doom/browser_window.py`) via UIA + shortcuts (reusing existing windows & logins). Playwright/CDP (`.doom_chrome_profile`, port `9222`) is used only when deep DOM automation is needed.

## Task Memory & Lessons (`TASK_MEMORY.md`)
- `data/task_memory.db` (git-ignored) stores parameterized verified workflow recipes (`task_recipes`), separate state snapshots (`state_cache`), and generalized lessons learned from explicit corrections (`lessons`).
- Inspect or clear anytime: `"what have you learned"`, `"pin workflow <name>"`, `"forget task <name>"`, `"forget all tasks"`, `"show lessons"`, `"forget lesson <name>"`, `"forget all lessons"`.
- Secrets, OTPs, tokens, and private message contents are blocked from storage; non-idempotent actions are never auto-replayed.

## Privacy & Safety Notice
- **First-run notice**: When screen observation (`screenshot_observe`) or Computer Use is active, in-memory screenshots are sent **only** to the chosen provider (`GEMINI_API_KEY`). They are never saved to disk.
- Mic audio stays in RAM only (never saved to disk). Clipboard/selection are read only on explicit request and never logged.
- `data/memory.db` (SQLite) is git-ignored and refuses passwords, API keys, card numbers, and OTP text.
- **Power actions (`doom/power_tools.py`):** Fixed allowlist (`shutdown`, `restart`, `sleep`, `hibernate`, `lock`, `sign_out`), fixed argument lists (`shell=False`), always `IRREVERSIBLE` behind the confirmation gate, checks open windows for unsaved work, and logs `{kind, voice_verified, outcome}` to `logs/actions.jsonl` (no audio/embeddings). Cancel any countdown anytime with `"ruko"`, `Ctrl+Alt+Esc`, `Esc` twice, or `power_abort` (`shutdown.exe /a`).
- **Speaker verification (`doom/speaker_id.py`):** Disabled by default (`speaker_verification.enabled: false`) until an ONNX speaker-embedding model download is approved. When enabled, stores **only** the normalized float32 embedding vector in `data/voiceprint.npz` (git-ignored, **zero raw audio saved, zero cloud upload**). Delete anytime by saying **`"delete my voiceprint"`** (or deleting `data/voiceprint.npz`). **Limits:** voice ID is an *extra factor only* (never replaces the confirmation gate) and cannot reliably defeat high-quality replay attacks or identical-sounding speakers — failed matches always fall back to the on-screen gold `CONFIRM` click.
- Stop anytime: `Ctrl+Alt+Esc`, `"DOOM stop"`, press `Esc` twice in 1s, or nudge the mouse (`40px`).
