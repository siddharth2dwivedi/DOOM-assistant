# DOOM Agent Rules

- No torch/tensorflow/Electron; a WebView2-based UI is allowed.
- Keep all colours and fonts in `doom/ui/theme.py`.
- Keep backend logic UI-independent behind `doom/ui/events.py`.

## Generality rule
- No personal names, contact names, song names, or app-specific logic in code.
- App-specific details live only as small data entries in `config.yaml` (aliases, overrides, recipes).
- Every feature must be proven with multiple diverse targets (parametrized tests with 10+ names per kind, and real runs across 3+ targets).

## Text writing rules
- Route every tool that writes, types, pastes, or searches text through `doom/text_output.py`. No tool may call `send_keys` directly on raw model text.
- Normalize `\n` / `\t` / `\\n`, strip stray markdown fences or wrapping quotes, and preserve Unicode (Hindi, emoji) and special characters.
- Use clipboard paste (save-and-restore in memory) for long, multi-line, or Unicode text; use `Shift+Enter` for newlines inside chat apps so messages never auto-send.
- Never leave unfilled placeholders (`[Name]`, `[Date]`, `<...>`, `xxx`) in composed letters, emails, notes, or messages unless the user asks for a template/placeholders. Use memory when available; otherwise ask one short question for the missing details.
- Match the user's language (English, Hindi, Hinglish), tone, and requested length. The one-sentence limit applies only to DOOM's own spoken/status replies, never to text composed for the user.

## Permanent development principles
1. Examples are illustrations of bug classes, not implementation requirements.
2. Every new capability must be generic and reusable.
3. Never hardcode an example's application, website, contact, player, browser, or command.
4. Fix root causes rather than adding temporary workarounds.
5. Preserve existing working functionality.
6. Every successful action requires postcondition verification.
7. Learn from successful execution paths and user corrections.
8. Never repeat expensive discovery unnecessarily when verified information already exists.
9. Never let learned preferences override explicit user instructions.
10. Never weaken safety, permission, or confirmation requirements to improve speed.
11. Test every capability using at least five different cases wherever practical.
12. Distinguish verified functionality from assumed or unverified functionality.
