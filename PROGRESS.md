# DOOM Progress

## Status
- **Done**: Recon, Plan, M1, M2 (+ strict PTT `HybridVoiceBackend` default, optional `live`), M3 (wake word flag), M4 (island UI + README), detected apps map & URI allowlist
- **Now**: Strict PTT hybrid voice active; waiting on owner's `GROQ_API_KEY` in `.env` (optional) and manual mic/speaker test
- **Next**: Phase 1.5 architecture plan (waiting approval) -> native media + `pywinauto` UIA agent loop
- **Blockers**: `GROQ_API_KEY` not in `.env` yet (Groq Whisper live call unverified); `faster-whisper` not installed yet (`~55 MB` wheels + `~145 MB` model)

## Milestones
- [x] Recon (Windows 11, 7.28 GB RAM, Python 3.14.7, Git 2.56.1, PyPI cp314 wheels)
- [x] Implementation Plan approved
- [x] M1: Core logic + config + fast path + permissions + gate + kill switch + log + undo + CLI + tests (12 passed, 30.55 MB RAM)
- [x] M2: Voice backend (`GeminiLiveBackend` + `FallbackVoiceBackend` + `AutoVoiceBackend`) + `pynput` hotkeys + barge-in + latency log + Live 1011 fix
- [x] M3: Wake word (`openwakeword`, "hey jarvis") behind `wake_word.enabled: false`
- [x] M4: Island UI + `theme.py` + `README.md` + Hinglish walkthrough

## Roadmap (NOT Phase 1)
- Phase 2: Context awareness (active window, selection, clipboard on request), editable local memory ("forget this"), Playwright browser tools.
- Phase 3: Plugin system (one skill = one file, later MCP), additional model tiers.
- Phase 4: Custom "DOOM" wake word, screen control with glowing border that auto-stops on password/bank screens.

## Ideas for later
- Custom SAPI / neural voice tuning for Hinglish phrasing.
- Elevated-window hotkey helper if user ever needs hotkeys over Task Manager.
