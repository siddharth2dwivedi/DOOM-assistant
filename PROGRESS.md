# DOOM Progress

## Status
- **Done**: M1–M4, M1.5a, config-driven `confirm_rules`, Playwright CDP browser tools, generic Spotify skill, **OpenUltron Pilot patterns ported** (`THIRD_PARTY.md`, `doom/stop_watch.py`, fuzzy UIA + click recovery, wait-until-ready, max 8 screenshots, `press_enter` chat-send safety fix)
- **Now**: 37/37 unit tests pass; 5 real proof runs completed (2 passed, 2 stopped by live mouse movement, 1 exposed & fixed `type_text(press_enter=True)` send-gate bypass)
- **Next**: Re-run Calculator/Notepad/WhatsApp proof hands-off (without moving mouse)
- **Blockers**: None

## Milestones
- [x] Recon (Windows 11, 7.28 GB RAM, Python 3.14.7, Git 2.56.1, PyPI cp314 wheels)
- [x] Implementation Plan approved
- [x] M1: Core logic + config + fast path + permissions + gate + kill switch + log + undo + CLI + tests (12 passed, 30.55 MB RAM)
- [x] M2: Voice backend (`HybridVoiceBackend` default strict PTT + optional `live`) + `pynput` hotkeys + barge-in + separate `time_to_first_audio_ms` / `tts_total_ms` log
- [x] M3: Wake word (`openwakeword`, "hey jarvis") behind `wake_word.enabled: false`
- [x] M4: Island UI + `theme.py` + `README.md` + Hinglish walkthrough
- [x] M1.5a + Phase 2A base: `doom/agent.py`, `doom/safety.py` (config-driven), `doom/universal_tools.py`, `doom/browser_tools.py` (Playwright CDP), `doom/spotify_skill.py` (generic English + Hindi/Hinglish Spotify playback, 33 tests passed)

## Roadmap (NOT Phase 1)
- Phase 2: Context awareness (active window, selection, clipboard on request), editable local memory ("forget this"), Playwright browser tools.
- Phase 3: Plugin system (one skill = one file, later MCP), additional model tiers.
- Phase 4: Custom "DOOM" wake word, screen control with glowing border that auto-stops on password/bank screens.

## Ideas for later
- Custom SAPI / neural voice tuning for Hinglish phrasing.
- Elevated-window hotkey helper if user ever needs hotkeys over Task Manager.
