# DOOM Progress

## Status
- **Done**: Recon, Plan, M1, M2 (strict PTT hybrid: Groq STT -> `gemini-3.5-flash-lite` -> SAPI TTS), M3 (wake word flag), M4 (island UI + README), **M1.5a (general agent loop + universal tools + generic safety)**
- **Now**: Stopping after M1.5a — waiting for owner approval before Phase 2A (Playwright browser work)
- **Next**: Phase 2A (Playwright DOM browser agent) after approval
- **Blockers**: None

## Milestones
- [x] Recon (Windows 11, 7.28 GB RAM, Python 3.14.7, Git 2.56.1, PyPI cp314 wheels)
- [x] Implementation Plan approved
- [x] M1: Core logic + config + fast path + permissions + gate + kill switch + log + undo + CLI + tests (12 passed, 30.55 MB RAM)
- [x] M2: Voice backend (`HybridVoiceBackend` default strict PTT + optional `live`) + `pynput` hotkeys + barge-in + latency log
- [x] M3: Wake word (`openwakeword`, "hey jarvis") behind `wake_word.enabled: false`
- [x] M4: Island UI + `theme.py` + `README.md` + Hinglish walkthrough
- [x] M1.5a: `doom/agent.py`, `doom/safety.py`, `doom/universal_tools.py` (28 tests passed; live verified Notepad typing, Spotify SMTC pause, confirmed Spotify close)

## Roadmap (NOT Phase 1)
- Phase 2: Context awareness (active window, selection, clipboard on request), editable local memory ("forget this"), Playwright browser tools.
- Phase 3: Plugin system (one skill = one file, later MCP), additional model tiers.
- Phase 4: Custom "DOOM" wake word, screen control with glowing border that auto-stops on password/bank screens.

## Ideas for later
- Custom SAPI / neural voice tuning for Hinglish phrasing.
- Elevated-window hotkey helper if user ever needs hotkeys over Task Manager.
