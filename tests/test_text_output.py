"""Tests for the single shared text pipeline (doom/text_output.py) across tools."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

from doom.config import load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.text_output import (
    _needs_clipboard_paste,
    allow_placeholders_requested,
    escape_for_send_keys,
    find_placeholders,
    insert_text,
    normalize_text,
    sanitize_query,
)
from doom.universal_tools import register_universal_tools


def test_normalize_escapes_and_strips_artifacts() -> None:
    assert normalize_text("Line 1\\nLine 2\\tEnd") == "Line 1\nLine 2\tEnd"
    # Double-escaped \\n stays literal \n
    assert normalize_text("Path C:\\\\new\\\\test") == "Path C:\\new\\test"
    # Stray markdown fence & quotes stripped
    assert normalize_text("```text\nHello world\n```") == "Hello world"
    assert normalize_text('"Quoted message"') == "Quoted message"
    # Preserve Unicode (Hindi + emoji) & special chars
    rich = "नमस्ते 🙏 [test] {a+b}^%~(1)"
    assert normalize_text(rich) == rich


def test_escape_for_send_keys_covers_all_metachars() -> None:
    out = escape_for_send_keys("a+b^c%d~e(f)g[h]i{j}")
    assert out == "a{+}b{^}c{%}d{~}e{(}f{)}g{[}h{]}i{{}j{}}"


def test_clipboard_selection_for_long_multiline_unicode() -> None:
    assert _needs_clipboard_paste("hello") is False
    assert _needs_clipboard_paste("line 1\nline 2") is True
    assert _needs_clipboard_paste("नमस्ते") is True
    assert _needs_clipboard_paste("hi 😊") is True
    assert _needs_clipboard_paste("x" * 60) is True


def test_placeholder_detection_and_template_opt_in() -> None:
    hits = find_placeholders("Dear [Manager Name], I need leave from [Date] to <End Date>. Ref: xxx")
    assert "[Manager Name]" in hits
    assert "[Date]" in hits
    assert "<End Date>" in hits
    assert "xxx" in hits
    assert find_placeholders("Dear Sir, I need leave from 5 January to 19 January. Regards, Siddharth") == []
    assert allow_placeholders_requested("write a leave request template") is True
    assert allow_placeholders_requested("write a leave request for Siddharth") is False


def test_type_text_rejects_placeholders_unless_allowed(tmp_path: Path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    gate = ConfirmationGate()
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), gate, ks)
    register_universal_tools(reg, cfg, gate)

    with patch("doom.universal_tools._get_foreground_title", return_value="Notepad"):
        blocked = reg.dispatch("type_text", {"text": "Dear [Name], hello."})
    assert blocked["ok"] is False
    assert "[Name]" in blocked["error"]

    with patch("doom.universal_tools._get_foreground_title", return_value="Notepad"):
        with patch("pywinauto.keyboard.send_keys") as mock_keys:
            allowed = reg.dispatch("type_text", {"text": "Dear [Name], hello.", "allow_placeholders": True})
    assert allowed["ok"] is True
    mock_keys.assert_called_once()
    assert "{[}Name{]}" in mock_keys.call_args[0][0]


def test_insert_text_chat_multiline_uses_shift_enter() -> None:
    sent_keys: list[str] = []
    pasted: list[str] = []

    with patch("pywinauto.keyboard.send_keys", side_effect=lambda k, **kw: sent_keys.append(k)):
        with patch("doom.text_output._paste_via_clipboard", side_effect=pasted.append):
            res = insert_text("Line 1\\nनमस्ते 🙏", chat_multiline=True)

    assert res["ok"] is True
    assert res["method"] == "clipboard_shift_enter"
    assert "+{ENTER}" in sent_keys
    assert "नमस्ते 🙏" in pasted


def test_sanitize_query_keeps_unicode_and_special_chars() -> None:
    q = sanitize_query('"lofi + chill [2026]\\nmix"')
    assert "\n" not in q
    assert "lofi + chill [2026]" in q


def test_browser_type_verifies_readback(tmp_path: Path) -> None:
    from doom.browser_tools import register_browser_tools

    cfg = load_config()
    ks = KillSwitch()
    gate = ConfirmationGate()
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), gate, ks)
    session = register_browser_tools(reg, cfg, gate)

    fake_loc = MagicMock()
    fake_loc.count.return_value = 1
    fake_loc.get_attribute.return_value = "text"
    fake_loc.input_value.return_value = "a+b [test]"

    fake_page = MagicMock()
    fake_page.title.return_value = "Search"
    fake_page.url = "https://example.com"
    fake_page.get_by_placeholder.return_value.first = fake_loc

    with patch.object(session, "get_page", return_value=fake_page):
        res = reg.dispatch("browser_type", {"target_label": "Search", "text": '"a+b [test]"'})
    assert res["ok"] is True
    assert res["verified"] is True
