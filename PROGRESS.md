# DOOM Progress

## Status
- **Done**: M1–M4, M1.5a, Pilot port, WebView2 HUD (`pywebview` + `UIEventBus`), **Part 2** (on-request context + SQLite memory, `caef292`), **Part 3** (plugins + MCP client + model tier router, `8ab35aa`), **Part 4g** (`openwakeword==0.6.0` + `onnxruntime==1.32.0` installed on Python 3.14; `hey_jarvis` behind `wake_word.enabled: false`), **README** updated
- **Now**: Complete (46/46 unit tests green; Computer Use stopped honestly on 429 quota)
- **Next**: Owner manual checks; enable paid tier / alternate provider if live Computer Use or Nemotron (`NVIDIA_API_KEY`) is desired
- **Blockers**: `gemini-2.5-computer-use-preview-10-2025` returned `429 RESOURCE_EXHAUSTED` on this free-tier key (Part 4h stopped as instructed); `NVIDIA_API_KEY` not set in `.env`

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
