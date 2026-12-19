# DOOM — Personal Voice Assistant (Phase 1)

Lightweight Windows 11 voice assistant with a dark-monarch Dynamic Island UI, offline fast-path commands, Gemini Live API (with local fallback), permission levels, confirmation gate, kill switch, undo, and action logging.

## Setup (<= 10 commands)

```powershell
# 1. Open project folder
cd c:\Users\siddh\Downloads\DOOM

# 2. Create virtual environment
python -m venv .venv

# 3. Install dependencies
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 4. Copy .env template and add your GEMINI_API_KEY
Copy-Item .env.example .env

# 5. Run unit tests
.\.venv\Scripts\python.exe -m pytest -v

# 6. Try offline text mode (no API key needed)
.\.venv\Scripts\python.exe -m doom --text "open notepad"

# 7. Launch DOOM Dynamic Island UI + global hotkeys
.\.venv\Scripts\python.exe -m doom
```

## Hotkeys & Controls
- **Push-to-talk / wake / barge-in**: `Ctrl+Alt+Space` (configurable in `config.yaml`)
- **Kill switch (abort instantly)**: `Ctrl+Alt+Esc` or say `"DOOM stop"`
- **Offline fast-path commands**: `open notepad`, `volume 30`, `mute`, `unmute`, `play pause`, `what's the time`, `undo`, `what did you do today`

## Optional Features
- **Fallback STT** (only if Gemini Live API fails): `.\.venv\Scripts\python.exe -m pip install faster-whisper`
- **Wake word** (`hey_jarvis` placeholder): `.\.venv\Scripts\python.exe -m pip install openwakeword` and set `wake_word.enabled: true` in `config.yaml`.

## Safety
- Secrets live only in `.env` (git-ignored) and are redacted from `logs/actions.jsonl`.
- Mic audio stays in memory only and is never saved to disk.
- All tools run through the allowlist in `config.yaml` with `READ` / `REVERSIBLE` / `IRREVERSIBLE` permission levels (unknown defaults to `IRREVERSIBLE`).
