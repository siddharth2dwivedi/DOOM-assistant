"""Tests for Phase 4A: Universal Browser Foundation (never assumes Chrome)."""

from __future__ import annotations

from unittest.mock import patch

from doom.browser_window import (
    BrowserInfo,
    _extract_exe_from_command,
    _match_tab_index,
    register_browser_window_tools,
    resolve_browser,
)
from doom.config import load_config
from doom.killswitch import KillSwitch
from doom.logger import ActionLogger
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry


def test_extract_exe_from_command() -> None:
    cmd = r'"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe" --single-argument %1'
    assert _extract_exe_from_command(cmd) == r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"
    assert _extract_exe_from_command(r"C:\Apps\firefox.exe %1") == r"C:\Apps\firefox.exe"


def test_resolve_browser_hierarchy_never_assumes_chrome() -> None:
    fake_default = BrowserInfo("brave", "brave", r"C:\brave.exe", "os_default", "BraveHTML")
    with patch("doom.browser_window.detect_default_browser", return_value=fake_default):
        assert resolve_browser().name == "brave"
        assert resolve_browser().source == "os_default"
        assert resolve_browser(confirmed_preference="firefox").name == "firefox"
        assert resolve_browser(confirmed_preference="firefox").source == "confirmed_preference"
        assert resolve_browser(explicit="edge", confirmed_preference="firefox").name == "edge"
        assert resolve_browser(explicit="edge", confirmed_preference="firefox").source == "explicit"


def test_match_tab_index_selectors() -> None:
    tabs = [
        {"index": 1, "title": "Example Docs"},
        {"index": 2, "title": "python.org - Welcome"},
        {"index": 3, "title": "Local Dashboard"},
    ]
    assert _match_tab_index("1", tabs) == 0
    assert _match_tab_index("2", tabs) == 1
    assert _match_tab_index("first", tabs) == 0
    assert _match_tab_index("last", tabs) == 2
    assert _match_tab_index("python.org", tabs) == 1
    assert _match_tab_index("dashboard", tabs) == 2
    assert _match_tab_index("missing", tabs) is None


def test_browser_open_tabs_reuses_window_and_respects_new_window_and_https(tmp_path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    gate = ConfirmationGate(lambda *_: False)
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), gate, ks)
    register_browser_window_tools(reg, cfg, gate)

    # Reject non-https
    bad = reg.dispatch("browser_open_tabs", {"urls": ["http://insecure.example"]})
    assert bad["ok"] is False
    assert bad["step_failed"] == "validate_url"

    fake_b = BrowserInfo("brave", "brave", r"C:\brave.exe", "os_default")
    fake_win = {"hwnd": 100, "title": "Brave", "pid": 42, "process": "brave"}
    snaps = iter(
        [
            {"ok": True, "hwnd": 100, "title": "Tab 1", "url": "https://a.com", "tab_count": 1, "tabs": [{"index": 1, "title": "Tab 1"}], "_tab_elems": []},
            {"ok": True, "hwnd": 100, "title": "Tab 3", "url": "https://c.com", "tab_count": 3, "tabs": [{"index": 1, "title": "Tab 1"}, {"index": 2, "title": "b.com"}, {"index": 3, "title": "c.com"}], "_tab_elems": []},
        ]
    )
    with (
        patch("doom.browser_window.detect_default_browser", return_value=fake_b),
        patch("doom.browser_window.find_browser_windows", return_value=[fake_win]),
        patch("doom.browser_window.scan_browser_tabs", side_effect=lambda h: next(snaps)),
        patch("doom.browser_window._focus_hwnd", return_value=True),
        patch("doom.browser_window.insert_text") as mock_insert,
        patch("pywinauto.keyboard.send_keys"),
    ):
        res = reg.dispatch("browser_open_tabs", {"urls": ["https://b.com", "https://c.com"], "new_window": False})
        assert res["ok"] is True
        assert res["verified"] is True
        assert res["new_window"] is False
        assert res["browser"] == "brave"
        assert [c.args[0] for c in mock_insert.call_args_list] == ["https://b.com", "https://c.com"]


def test_browser_open_tabs_explicit_new_window_and_verification_failure(tmp_path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    gate = ConfirmationGate(lambda *_: False)
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), gate, ks)
    register_browser_window_tools(reg, cfg, gate)

    fake_b = BrowserInfo("brave", "brave", r"C:\brave.exe", "os_default")
    fake_win = {"hwnd": 200, "title": "New Brave", "pid": 99, "process": "brave"}
    snaps = iter(
        [
            {"ok": True, "hwnd": 200, "title": "Tab 1", "url": "https://a.com", "tab_count": 1, "tabs": [{"index": 1, "title": "Tab 1"}], "_tab_elems": []},
            # Simulate failed tab creation (count stayed 1)
            {"ok": True, "hwnd": 200, "title": "Tab 1", "url": "https://a.com", "tab_count": 1, "tabs": [{"index": 1, "title": "Tab 1"}], "_tab_elems": []},
        ]
    )
    with (
        patch("doom.browser_window.detect_default_browser", return_value=fake_b),
        patch("doom.browser_window.find_browser_windows", side_effect=[[], [], [fake_win]]),
        patch("doom.browser_window.subprocess.Popen") as mock_popen,
        patch("doom.browser_window.Path.exists", return_value=True),
        patch("doom.browser_window.scan_browser_tabs", side_effect=lambda h: next(snaps)),
        patch("doom.browser_window._focus_hwnd", return_value=True),
        patch("doom.browser_window.insert_text"),
        patch("pywinauto.keyboard.send_keys"),
    ):
        res = reg.dispatch("browser_open_tabs", {"urls": ["https://a.com", "https://b.com"], "new_window": True})
        assert res["ok"] is False
        assert res["verified"] is False
        assert "--new-window" in mock_popen.call_args.args[0]


def test_browser_close_tab_verifies_count_decrease(tmp_path) -> None:
    cfg = load_config()
    ks = KillSwitch()
    gate = ConfirmationGate(lambda *_: False)
    reg = ToolRegistry(cfg.allowlist, cfg.permissions, ActionLogger(tmp_path / "a.jsonl"), gate, ks)
    register_browser_window_tools(reg, cfg, gate)

    fake_b = BrowserInfo("brave", "brave", r"C:\brave.exe", "os_default")
    fake_win = {"hwnd": 100, "title": "Brave", "pid": 42, "process": "brave"}
    snaps = iter(
        [
            {"ok": True, "hwnd": 100, "title": "Normal Page", "url": "https://a.com", "tab_count": 3, "tabs": [], "_tab_elems": []},
            {"ok": True, "hwnd": 100, "title": "Other Page", "url": "https://b.com", "tab_count": 2, "tabs": [], "_tab_elems": []},
        ]
    )
    with (
        patch("doom.browser_window.detect_default_browser", return_value=fake_b),
        patch("doom.browser_window.find_browser_windows", return_value=[fake_win]),
        patch("doom.browser_window.scan_browser_tabs", side_effect=lambda h: next(snaps)),
        patch("doom.browser_window._focus_hwnd", return_value=True),
        patch("pywinauto.keyboard.send_keys"),
    ):
        res = reg.dispatch("browser_close_tab", {})
        assert res["ok"] is True
        assert res["verified"] is True
        assert res["tab_count"] == 2
