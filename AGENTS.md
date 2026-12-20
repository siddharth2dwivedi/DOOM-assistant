# DOOM Agent Rules

- No torch/tensorflow/Electron; a WebView2-based UI is allowed.
- Keep all colours and fonts in `doom/ui/theme.py`.
- Keep backend logic UI-independent behind `doom/ui/events.py`.

## Text writing rules
- Route every tool that writes, types, pastes, or searches text through `doom/text_output.py`. No tool may call `send_keys` directly on raw model text.
- Normalize `\n` / `\t` / `\\n`, strip stray markdown fences or wrapping quotes, and preserve Unicode (Hindi, emoji) and special characters.
- Use clipboard paste (save-and-restore in memory) for long, multi-line, or Unicode text; use `Shift+Enter` for newlines inside chat apps so messages never auto-send.
- Never leave unfilled placeholders (`[Name]`, `[Date]`, `<...>`, `xxx`) in composed letters, emails, notes, or messages unless the user asks for a template/placeholders. Use memory when available; otherwise ask one short question for the missing details.
- Match the user's language (English, Hindi, Hinglish), tone, and requested length. The one-sentence limit applies only to DOOM's own spoken/status replies, never to text composed for the user.
