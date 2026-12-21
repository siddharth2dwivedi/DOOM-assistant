# DOOM Progress

## Status
- **Done**: M1–M4, M1.5a, Pilot port, WebView2 HUD, Part 2, Part 3, Hands-free voice, Nemotron single-step fallback, generic name-based messaging, shared text pipeline, Double Shift hotkey, Universal Generality Architecture, live generality proofs (`d888f23`), and **Master Roadmap Phases 0–7**:
  - Phase 0 (`147d961`): 12 permanent principles in `AGENTS.md`, baseline latencies, real default browser `BraveHTML` investigation
  - Phase 1 (`d600f4b`): `doom/intent.py` + `doom/constraints.py` + platform enforcement + `AppsIndex` fast path (`"what time is it"` `12390.6 ms` → `32.05 ms`)
  - Phase 2 (`62214b4`): `doom/verifier.py` postcondition verifier + `make_failure()` + safe idempotent-only 1-retry guard
  - Phase 4A (`95a9831`): `doom/browser_window.py` dynamic Windows default browser, ordered tabs, window reuse
  - Phase 3 (`022f4d4`): `doom/task_memory.py` SQLite `data/task_memory.db` parameterized recipes, stale invalidation, privacy guard
  - Phase 4B (`70ff70d`): `doom/browser_memory.py` live revalidation + replay bridge, `TASK_MEMORY.md` playbook
  - Phase 5 (`cea51b1`): `doom/lessons.py` EN/HI/Hinglish correction learning, SQLite `lessons` DB, `ConversationMemory` wired into `AgentLoop`
  - Phase 6 (`31ad365`): `doom/providers.py` schema/capabilities/circuit breakers/telemetry + `ModelRouter` wired into `AgentLoop`
  - Phase 7 (`052157b`): `tests/test_master_suite.py`, updated `README.md`, `PHASE7_FINAL_REPORT.md`
  - **Emerald Core 3D HUD** (`2b911b1`): initial real offline WebGL 3D Arc Reactor (`doom/ui/hud.html`, `doom/ui/hud.py`, `doom/ui/theme.py`, `doom/__main__.py`)
  - **MK1 Emerald Core Upgrade**: matched uploaded reference image (`makeHexBolts`, `plasmaOuter`/`plasmaInner`, `makeCoilBank` copper/bronze coils, `makeCrystalDome`, triple nested inverted triangle core), Web Audio API SFX, expandable settings + manual text fallback, `WakeWordListener` cooldown/mute/error guards, `HandsFreeVoiceBackend` mic-off/sleep & `success` state (`212 passed in 8.61s`)
- **Now**: All Master Roadmap phases (0–7) + MK1 Emerald Core 3D HUD complete!
- **Next**: Owner manual checks (optional Windows Hindi speech pack, wave smoothness, false triggers with music, echo cooldown) & push to GitHub when ready.
- **Blockers**: `gemini-2.5-computer-use-preview-10-2025` returns `429 RESOURCE_EXHAUSTED` on free-tier `GEMINI_API_KEY`; no Hindi SAPI voice installed (`David` & `Zira` EN-US `409` only); no second chat app installed; `Media Player` (WinUI 3) exposes only title-bar buttons to UIA.

## Milestones
- [x] Recon & Plan approved (Windows 11, 7.28 GB RAM, Python 3.14.7, Git 2.56.1)
- [x] M1: Core logic + config + fast path + permissions + gate + kill switch + log + undo + CLI
- [x] M2: Strict PTT `HybridVoiceBackend` (Groq Whisper `326–466 ms` → Gemini `gemini-3.5-flash-lite` → SAPI TTS) + TTFA/TTS log
- [x] M3/4g: `openwakeword` behind `wake_word.enabled: false` (custom `"DOOM"` training requires Google Colab/GPU — documented in final report)
- [x] M4: WebView2 DOOM HUD (`pywebview` + `UIEventBus` + `theme.py`) + `README.md`
- [x] M1.5a + Pilot port: `doom/agent.py`, `doom/safety.py`, `doom/universal_tools.py`, `doom/browser_tools.py`, `doom/spotify_skill.py`, `doom/stop_watch.py`
- [x] Part 2: `doom/context_tools.py` + `doom/memory.py` (SQLite, secret guard, `data/` git-ignored)
- [x] Part 3: `doom/plugins.py` + `plugins/sample_greet.py` + `doom/mcp_client.py` + `doom/router.py`
- [ ] Part 4h: Live Computer Use — **BLOCKED**: `429 RESOURCE_EXHAUSTED` on free-tier `GEMINI_API_KEY`

## Roadmap / Ideas for later
- Custom `"DOOM"` wake word `.onnx` trained on Google Colab (synthetic TTS + augmentation) and dropped into `wake_word.model_name`.
- Alternate CU/vision provider or paid Gemini tier to unblock `gemini-2.5-computer-use-preview-10-2025`.
