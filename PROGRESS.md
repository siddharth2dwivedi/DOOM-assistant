# DOOM Progress

## Status
- **Done**: Recon, Plan, M1 (core + CLI + tests), M2 (voice backend + hotkeys), M3 (wake word flag), M4 (island UI + theme + README)
- **Now**: Complete (pending owner's `.env` key test + manual checks)
- **Next**: Phase 2 (context awareness, editable local memory, Playwright browser tools)
- **Blockers**: `.env` with `GEMINI_API_KEY` not created yet (Live API live call pending owner's key)

## Milestones
- [x] Recon (Windows 11, 7.28 GB RAM, Python 3.14.7, Git 2.56.1, PyPI cp314 wheels)
- [x] Implementation Plan approved
- [x] M1: Core logic + config + fast path + permissions + gate + kill switch + log + undo + CLI + tests (12 passed, 30.55 MB RAM)
- [x] M2: Voice backend (`GeminiLiveBackend` + `FallbackVoiceBackend`) + `pynput` hotkeys + barge-in + latency log
- [x] M3: Wake word (`openwakeword`, "hey jarvis") behind `wake_word.enabled: false`
- [x] M4: Island UI + `theme.py` + `README.md` + Hinglish walkthrough
- [ ] M2: Voice backend + hotkeys + barge-in + latency log
- [ ] M3: Wake word (`openwakeword`, "hey jarvis") behind flag
- [ ] M4: Island UI + theme + README + Hinglish walkthrough

## Roadmap (NOT Phase 1)
- Phase 2: Context awareness (active window, selection, clipboard on request), editable local memory ("forget this"), Playwright browser tools.
- Phase 3: Plugin system (one skill = one file, later MCP), additional model tiers.
- Phase 4: Custom "DOOM" wake word, screen control with glowing border that auto-stops on password/bank screens.

## Ideas for later
- Custom SAPI / neural voice tuning for Hinglish phrasing.
- Elevated-window hotkey helper if user ever needs hotkeys over Task Manager.
