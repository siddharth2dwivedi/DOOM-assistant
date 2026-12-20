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
- `voice.backend`: `"hybrid"` (default strict PTT), `"live"` (optional Gemini Live), `"fallback"`.
- `wake_word.enabled`: `false` by default (`hey_jarvis` placeholder via `openwakeword`).
- `ui.mode`: `"hud"` (WebView2 `pywebview`) or `"island"` (CustomTkinter fallback). `ui.max_fps: 30`, `ui.pilot_cursor: false`.
- `agent`: `max_steps: 10`, `max_gemini_requests_per_command: 10`, `max_ui_elements: 40`.
- `confirm_rules`: Config-driven confirmation keywords (`send`, `delete`, `pay`, `buy`, `uninstall`, etc.) and `confirm_close_only_if_unsaved: true`.
- `plugins.enabled`: List plugin names from `plugins/*.py` (all disabled by default).
- `mcp_servers`: Add stdio MCP servers (tools default to `IRREVERSIBLE`; results are `DATA`).
- `browser`: Attaches Playwright to a dedicated Chrome profile (`.doom_chrome_profile`, CDP port `9222`) — never downloads Chromium.

## Privacy & Safety Notice
- **First-run notice**: When screen observation (`screenshot_observe`) or Computer Use is active, in-memory screenshots are sent **only** to the chosen provider (`GEMINI_API_KEY`). They are never saved to disk.
- Mic audio stays in RAM only (never saved to disk). Clipboard/selection are read only on explicit request and never logged.
- `data/memory.db` (SQLite) is git-ignored and refuses passwords, API keys, card numbers, and OTP text.
- Stop anytime: `Ctrl+Alt+Esc`, `"DOOM stop"`, press `Esc` twice in 1s, or nudge the mouse (`40px`).
