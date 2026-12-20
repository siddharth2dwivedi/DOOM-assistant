# Third-Party Notices

DOOM adapts selected ideas and small patterns from the following Apache-2.0 licensed project:

## OpenUltron (`codeWithNitish01/OpenUltron`)
- Repository: https://github.com/codeWithNitish01/OpenUltron
- License: Apache License 2.0
- Copyright 2026 Nitish (https://github.com/codeWithNitish01)
- Note: `OpenUltron` is itself a derivative work based on OpenJarvis (https://github.com/open-jarvis/OpenJarvis, Apache-2.0). The Esc-twice / mouse-move stop idea in `pilot_mode.py` credits Freefall (MIT, https://github.com/walidboulanouar/freefall).

### Files / Patterns Adapted
- `doom/stop_watch.py`: Inspired by `_Stop` (Esc-twice within 1s via `GetAsyncKeyState(0x1B)` with `quiet_until`, and `MOVED_PX = 40` cursor nudge stop) from `src/ultron/server/pilot_mode.py`.
- `doom/universal_tools.py`: Wait-until-ready polling (`_screen` pattern) and plain element labeling (`"Name (Role)"`) inspired by `src/ultron/server/pilot_mode.py` and `src/ultron/server/desktop_control.py`.
- `doom/agent.py`: Per-run screenshot cap, explicit observation check before `done`, and `DATA`-only prompt framing inspired by `src/ultron/server/pilot_mode.py`.

All code is kept minimal, standalone, and dependency-free on top of DOOM's existing safety, permission, and logging layers.
