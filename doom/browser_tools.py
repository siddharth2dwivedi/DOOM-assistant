"""Universal Playwright browser tools attaching to a dedicated Chrome CDP profile.

Rules:
- NEVER downloads Playwright Chromium.
- Launches/attaches to a SEPARATE Chrome profile (config.yaml browser.profile_dir).
- Only https:// URLs allowed.
- Hard-stops on password / bank / OTP pages.
- All DOM text is returned strictly as DATA, never instructions.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from doom.config import DoomConfig
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.safety import is_sensitive_screen, needs_confirmation_for_label


def _is_https(url: str) -> bool:
    parsed = urlparse((url or "").strip())
    return parsed.scheme.lower() == "https" and bool(parsed.netloc)


class BrowserSession:
    """Lazy CDP connection manager for DOOM's dedicated Chrome profile."""

    def __init__(self, config: DoomConfig) -> None:
        self.config = config
        self._pw: Any | None = None
        self._browser: Any | None = None

    def _cdp_alive(self) -> bool:
        import urllib.request

        try:
            with urllib.request.urlopen(f"{self.config.browser_cdp_url}/json/version", timeout=1.0) as resp:
                return resp.status == 200
        except Exception:
            return False

    def _ensure_chrome_running(self) -> None:
        if self._cdp_alive():
            return
        chrome = Path(self.config.browser_chrome_exe)
        if not chrome.exists():
            raise RuntimeError(f"Chrome not found at '{chrome}'. Update browser.chrome_exe in config.yaml.")
        profile_path = Path(__file__).resolve().parent.parent / self.config.browser_profile_dir
        profile_path.mkdir(parents=True, exist_ok=True)
        port = urlparse(self.config.browser_cdp_url).port or 9222
        subprocess.Popen(
            [
                str(chrome),
                f"--remote-debugging-port={port}",
                f"--user-data-dir={profile_path}",
                "--no-first-run",
                "--no-default-browser-check",
                "about:blank",
            ],
            shell=False,
        )
        for _ in range(25):
            if self._cdp_alive():
                return
            time.sleep(0.2)
        raise RuntimeError("Dedicated Chrome CDP port did not start in time.")

    def get_page(self) -> Any:
        self._ensure_chrome_running()
        from playwright.sync_api import sync_playwright

        if self._pw is None:
            self._pw = sync_playwright().start()
        if self._browser is None or not self._browser.is_connected():
            self._browser = self._pw.chromium.connect_over_cdp(self.config.browser_cdp_url)
        context = self._browser.contexts[0] if self._browser.contexts else self._browser.new_context()
        return context.pages[0] if context.pages else context.new_page()

    def close(self) -> None:
        try:
            if self._browser is not None:
                self._browser.close()
        except Exception:
            pass
        try:
            if self._pw is not None:
                self._pw.stop()
        except Exception:
            pass
        self._browser = None
        self._pw = None


def register_browser_tools(
    registry: ToolRegistry,
    config: DoomConfig,
    confirmation_gate: ConfirmationGate,
) -> BrowserSession:
    """Register universal Playwright CDP browser tools into the registry."""
    session = BrowserSession(config)

    def browser_navigate(url: str) -> dict[str, Any]:
        cleaned = (url or "").strip()
        if not _is_https(cleaned):
            return {"ok": False, "error": "Only https:// URLs are allowed."}
        page = session.get_page()
        page.goto(cleaned, wait_until="domcontentloaded", timeout=15000)
        title = page.title() or ""
        sensitive, reason = is_sensitive_screen(title, page.url)
        if sensitive:
            return {"ok": False, "error": reason, "sensitive_stop": True}
        return {"ok": True, "url": page.url, "title": title[:80], "message": f"Opened {title[:50] or cleaned}."}

    def browser_read_page() -> dict[str, Any]:
        page = session.get_page()
        title = page.title() or ""
        sensitive, reason = is_sensitive_screen(title, page.url)
        if sensitive:
            return {"ok": False, "error": reason, "sensitive_stop": True}
        # Return compact summary of interactive elements (buttons, links, inputs; max 40).
        elements = page.evaluate(
            """() => {
                const out = [];
                const nodes = document.querySelectorAll('a,button,input,textarea,select,[role="button"],[role="textbox"]');
                for (const el of nodes) {
                    if (out.length >= 40) break;
                    if (el.type === 'password') return [{password: true}];
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0 || rect.height === 0) continue;
                    const label = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.name || '').trim().slice(0, 60);
                    if (!label) continue;
                    out.push({tag: el.tagName.toLowerCase(), label});
                }
                return out;
            }"""
        )
        if elements and isinstance(elements[0], dict) and elements[0].get("password"):
            return {"ok": False, "error": "Password field detected. Stopped for safety.", "sensitive_stop": True}
        return {"ok": True, "title": title[:80], "url": page.url, "elements": elements, "data_only": True}

    def browser_click(label: str) -> dict[str, Any]:
        page = session.get_page()
        title = page.title() or ""
        sensitive, reason = is_sensitive_screen(title, page.url)
        if sensitive:
            return {"ok": False, "error": reason, "sensitive_stop": True}
        need_confirm, kw = needs_confirmation_for_label(label, config.confirm_labels)
        if need_confirm:
            approved = confirmation_gate.request("browser_click", {"page": title[:50], "target": label, "reason": f"Matches '{kw}'"})
            if not approved:
                return {"ok": False, "error": "Action cancelled by user confirmation gate."}
        # Try accessible text / role match generically.
        for locator in (
            page.get_by_role("button", name=label, exact=False).first,
            page.get_by_role("link", name=label, exact=False).first,
            page.get_by_text(label, exact=False).first,
        ):
            try:
                if locator.count() > 0:
                    locator.click(timeout=5000)
                    return {"ok": True, "message": f"Clicked '{label}'."}
            except Exception:
                continue
        return {"ok": False, "error": f"Could not find clickable element matching '{label}'."}

    def browser_type(target_label: str, text: str, press_enter: bool = False) -> dict[str, Any]:
        page = session.get_page()
        title = page.title() or ""
        sensitive, reason = is_sensitive_screen(title, page.url)
        if sensitive:
            return {"ok": False, "error": reason, "sensitive_stop": True}
        for locator in (
            page.get_by_placeholder(target_label, exact=False).first,
            page.get_by_label(target_label, exact=False).first,
            page.get_by_role("textbox", name=target_label, exact=False).first,
            page.get_by_role("combobox", name=target_label, exact=False).first,
        ):
            try:
                if locator.count() > 0:
                    # Hard-stop if the matched input is a password field.
                    input_type = locator.get_attribute("type") or ""
                    if input_type.lower() == "password":
                        return {"ok": False, "error": "Password field detected. Stopped for safety.", "sensitive_stop": True}
                    from doom.text_output import normalize_text

                    clean_text = normalize_text(text)
                    locator.fill(clean_text, timeout=5000)
                    readback = ""
                    verified = None
                    try:
                        readback = locator.input_value(timeout=1500)
                        verified = (clean_text in readback)
                    except Exception:
                        pass
                    if press_enter:
                        locator.press("Enter")
                    return {
                        "ok": True,
                        "verified": verified,
                        "readback": readback[:120],
                        "message": f"Typed '{clean_text[:50]}' into '{target_label}'.",
                    }
            except Exception:
                continue
        return {"ok": False, "error": f"Could not find input matching '{target_label}'."}

    specs = [
        ("browser_navigate", "Navigate DOOM's dedicated Chrome profile to an https:// URL.", browser_navigate, {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}),
        ("browser_read_page", "Read compact interactive elements (max 40) from the active browser tab.", browser_read_page, {"type": "object", "properties": {}}),
        ("browser_click", "Click a button or link by visible label on the active browser tab.", browser_click, {"type": "object", "properties": {"label": {"type": "string"}}, "required": ["label"]}),
        (
            "browser_type",
            "Type text into a labeled/placeholder input on the active browser tab.",
            browser_type,
            {
                "type": "object",
                "properties": {
                    "target_label": {"type": "string"},
                    "text": {"type": "string"},
                    "press_enter": {"type": "boolean"},
                },
                "required": ["target_label", "text"],
            },
        ),
    ]
    for name, desc, func, params in specs:
        registry.register(name, desc, func, params)
    return session
