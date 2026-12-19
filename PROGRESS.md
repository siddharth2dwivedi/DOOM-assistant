# DOOM Progress

## Status
- **Done**: Step 0 (Recon), Step 1 (Plan approved), M1 (Core logic, CLI, tests, checks)
- **Now**: M2 — Voice backend (Live API / fallback), hotkeys, barge-in, latency log
- **Next**: M3 (wake word flag), M4 (island UI + theme + README + Hinglish walkthrough)
- **Blockers**: `.env` with `GEMINI_API_KEY` not created yet (Live API live call pending owner's key)

## Milestones
- [x] Recon (Windows 11, 7.28 GB RAM, Python 3.14.7, Git 2.56.1, PyPI cp314 wheels)
- [x] Implementation Plan approved
- [x] M1: Core logic + config + fast path + permissions + gate + kill switch + log + undo + CLI + tests (12 passed, 30.55 MB RAM)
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
