# DOOM Progress

## Status
- **Done**: M1–M4, M1.5a, Pilot port, WebView2 HUD, Part 2, Part 3, Hands-free voice & 60 fps HUD waves, Nemotron dual-fallback (single-step only), **generic name-based messaging (`doom/message_skill.py`, WhatsApp Desktop UIA verified visible: `Search or start a new chat`, `DataItem` list)**
- **Now**: Complete (54/54 unit tests green; zero hardcoded contacts/numbers)
- **Next**: Owner manual eye/ear checks (wave smoothness, false triggers with music, echo/cooldown)
- **Blockers**: `gemini-2.5-computer-use-preview-10-2025` returns `429 RESOURCE_EXHAUSTED` on free-tier `GEMINI_API_KEY`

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
