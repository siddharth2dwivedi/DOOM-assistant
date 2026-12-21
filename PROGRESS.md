# DOOM Progress

## Status
- **Done**: M1–M4, M1.5a, Pilot port, WebView2 HUD, Part 2, Part 3, Hands-free voice, Nemotron single-step fallback, generic name-based messaging, shared text pipeline, Double Shift hotkey, Universal Generality Architecture (`AGENTS.md` rule + anti-hardcode test, `doom/resolver.py`, `doom/apps_index.py` indexing 144 Start Menu apps, `doom/ui_actions.py`, `doom/failure.py`, `doom/conversation.py`, `doom/voice/tts_select.py`), **and live generality proofs + fixes** (wired `ConversationMemory` into `DoomBrain` + `doom/__main__.py`; fixed WhatsApp WebView2 96x `RootWebArea` walk, empty-name `Edit` search box fallback, `activate_element` row click, and timestamp/preview deduplication).
- **Now**: Complete (111/111 tests green; zero hardcoded personal/song names; real proofs reported honestly).
- **Next**: Owner manual checks (install Windows Hindi voice if spoken Hindi TTS is desired; wave smoothness; false triggers with music).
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
