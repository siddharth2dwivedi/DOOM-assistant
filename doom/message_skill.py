"""Generic name-based messaging skill (config-driven recipes, zero hardcoded contacts).

Flow:
1. Optional memory alias lookup (e.g. "remember Alex is my friend Alex Smith").
2. Open/focus chat app from config.yaml messaging_recipes (wait until ready).
3. Find & focus search box via UIA, type recipient name.
4. Read compact result list (names only, never message body contents in logs).
5. Match recipient (exact -> unique fuzzy/substring). Ask if ambiguous, abort if none.
6. Open chat & verify chat header shows the intended name.
7. Type message text into message box (NO Enter yet!).
8. STOP at confirmation gate showing exact recipient name and exact message text.
9. Send ONLY after explicit user yes.
"""

from __future__ import annotations

import difflib
import os
import re
import time
from typing import Any

from doom.config import DoomConfig
from doom.permissions import ConfirmationGate
from doom.registry import ToolRegistry
from doom.safety import is_sensitive_screen
from doom.universal_tools import _find_window, _find_window_by_process, _wait_for_window


def _escape_send_keys(text: str) -> str:
    escape_map = {
        "{": "{{}",
        "}": "{}}",
        "+": "{+}",
        "^": "{^}",
        "%": "{%}",
        "~": "{~}",
        "(": "{(}",
        ")": "{)}",
    }
    return "".join(escape_map.get(ch, ch) for ch in text)


def pick_chat_match(target_name: str, candidates: list[str]) -> tuple[str, list[str]]:
    """Return ('unique', [name]), ('ambiguous', [a, b, ...]), or ('none', [])."""
    q = " ".join((target_name or "").strip().split()).lower()
    if not q:
        return "none", []

    # Deduplicate while preserving order.
    unique_cands: list[str] = []
    seen_low: set[str] = set()
    for raw in candidates:
        c = " ".join((raw or "").strip().split())
        if not c or c.lower() in seen_low:
            continue
        seen_low.add(c.lower())
        unique_cands.append(c)

    # 1. Exact case-insensitive match
    exact = [c for c in unique_cands if c.lower() == q]
    if len(exact) == 1:
        return "unique", exact

    # 2. Substring match (all query words contained)
    q_words = [w for w in q.split() if w]
    sub = [c for c in unique_cands if all(w in c.lower() for w in q_words)]
    if len(sub) == 1:
        return "unique", sub
    if len(sub) >= 2:
        return "ambiguous", sub[:4]

    # 3. Fuzzy match
    close = difflib.get_close_matches(target_name.strip(), unique_cands, n=3, cutoff=0.6)
    if len(close) == 1:
        return "unique", close
    if len(close) >= 2:
        return "ambiguous", close

    return "none", []


def verify_chat_header(expected_name: str, header_texts: list[str]) -> bool:
    """Return True if any chat header text matches the intended recipient name."""
    q_words = [w for w in expected_name.strip().lower().split() if len(w) >= 2]
    if not q_words:
        return False
    for text in header_texts:
        t = (text or "").strip().lower()
        if t and all(w in t for w in q_words):
            return True
    return False


def _resolve_alias(name: str, memory_store: Any | None) -> str:
    """If user stored e.g. 'Alex is my friend Alex Sharma', expand nickname cleanly."""
    if memory_store is None:
        return name
    try:
        rows = memory_store.search_relevant(name, limit=3)
    except Exception:
        return name
    pat = re.compile(rf"^{re.escape(name.strip())}\s+is\s+(?:my\s+\w+\s+)?(.+)$", re.IGNORECASE)
    for line in rows:
        m = pat.match(str(line).strip())
        if m:
            candidate = m.group(1).strip(" .")
            if candidate:
                return candidate
    return name


def _send_via_uia(
    recipe: dict[str, Any],
    recipient: str,
    message_text: str,
    confirmation_gate: ConfirmationGate,
) -> dict[str, Any]:
    from pywinauto import Desktop, keyboard

    app_label = str(recipe.get("window_query", "WhatsApp"))
    search_hints = [str(h).lower() for h in recipe.get("search_box_hints", ["search"])]
    msg_hints = [str(h).lower() for h in recipe.get("message_box_hints", ["type a message", "message"])]
    send_hints = [str(h).lower() for h in recipe.get("send_button_hints", ["send"])]

    wi = _find_window_by_process(recipe.get("app_name", app_label)) or _find_window(app_label)
    if wi is None:
        uri = f"{str(recipe.get('app_name', '')).lower()}:"
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
        except Exception:
            pass
        wi = _wait_for_window(app_label, timeout_s=6.0)
    if wi is None:
        return {"ok": False, "error": f"{app_label} window did not open in time."}

    sensitive, reason = is_sensitive_screen(wi.get("title", ""))
    if sensitive:
        return {"ok": False, "error": reason, "sensitive_stop": True}

    desktop = Desktop(backend="uia")
    win = next((w for w in desktop.windows() if getattr(w, "handle", None) == wi["hwnd"]), None)
    if win is None:
        return {"ok": False, "error": f"Could not attach UIA to {app_label}."}

    try:
        win.set_focus()
    except Exception:
        pass
    time.sleep(0.25)

    # Find & focus search box
    search_box = None
    for elem in win.descendants():
        try:
            info = elem.element_info
            if str(getattr(info, "control_type", "")) != "Edit":
                continue
            name_low = (getattr(info, "name", "") or "").strip().lower()
            if any(h in name_low for h in search_hints):
                search_box = elem
                break
        except Exception:
            continue

    if search_box is None:
        return {"ok": False, "error": f"Could not find the search box in {app_label}."}

    try:
        search_box.click_input()
    except Exception:
        search_box.set_focus()
    time.sleep(0.15)
    keyboard.send_keys("^a{BACKSPACE}", pause=0.02)
    keyboard.send_keys(_escape_send_keys(recipient), with_spaces=True, pause=0.01)
    time.sleep(0.8)

    # Collect compact candidate chat names ONLY (never log message previews/bodies).
    candidates: list[str] = []
    cand_elems: dict[str, Any] = {}
    for elem in win.descendants():
        try:
            info = elem.element_info
            role = str(getattr(info, "control_type", "") or "")
            if role not in {"DataItem", "ListItem", "Button"}:
                continue
            raw_name = (getattr(info, "name", "") or "").strip()
            if not raw_name or len(raw_name) > 50:
                continue
            # Keep only short single-line chat title candidates
            title_part = raw_name.splitlines()[0].strip()
            low = title_part.lower()
            if any(
                skip in low
                for skip in (
                    "search",
                    "new chat",
                    "chats",
                    "status",
                    "channels",
                    "communities",
                    "settings",
                    "profile",
                    "contact info",
                    "voice call",
                    "video call",
                    "attach",
                    "send document",
                )
            ):
                continue
            if title_part not in cand_elems:
                candidates.append(title_part)
                cand_elems[title_part] = elem
        except Exception:
            continue

    status, matches = pick_chat_match(recipient, candidates)
    if status == "none":
        return {"ok": False, "error": f"I couldn't find {recipient} in {app_label}."}
    if status == "ambiguous":
        options = " or ".join(matches[:2])
        return {"ok": False, "error": f"{options}?", "ambiguous": True, "matches": matches}

    chosen = matches[0]
    try:
        cand_elems[chosen].click_input()
    except Exception:
        try:
            cand_elems[chosen].invoke()
        except Exception:
            return {"ok": False, "error": f"Found '{chosen}' in {app_label}, but could not open the chat."}
    time.sleep(0.6)

    # Verify chat header contains the intended recipient name (ignore timestamps on DataItem rows).
    # WhatsApp Desktop puts the open chat header past the sidebar elements, so do not stop at 60.
    header_texts: list[str] = []
    for elem in win.descendants():
        try:
            info = elem.element_info
            role = str(getattr(info, "control_type", "") or "")
            if role in {"Text", "Button", "Heading"}:
                name = (getattr(info, "name", "") or "").strip()
                if name and len(name) <= 60:
                    header_texts.append(name)
        except Exception:
            continue

    # Verify chat header contains the intended recipient name (ignore timestamps on DataItem rows).
    if not verify_chat_header(recipient, header_texts):
        return {"ok": False, "error": f"Header mismatch: opened chat did not match '{recipient}'. Stopped without sending."}

    # Focus message input box and type text WITHOUT sending yet.
    msg_box = None
    for elem in win.descendants():
        try:
            info = elem.element_info
            if str(getattr(info, "control_type", "")) != "Edit":
                continue
            name_low = (getattr(info, "name", "") or "").strip().lower()
            if any(h in name_low for h in msg_hints):
                msg_box = elem
                break
        except Exception:
            continue

    if msg_box is not None:
        try:
            msg_box.click_input()
        except Exception:
            msg_box.set_focus()
        time.sleep(0.15)
        keyboard.send_keys(_escape_send_keys(message_text), with_spaces=True, pause=0.01)

    # Clean timestamp suffix for display in the confirmation prompt
    clean_recipient = re.sub(r"\s+\d{1,2}:\d{2}\s*(?:am|pm)?\s*$", "", chosen, flags=re.IGNORECASE).strip() or chosen
    is_group = "group" in chosen.lower()
    display_recipient = f"Group: {clean_recipient}" if is_group else clean_recipient

    # MANDATORY confirmation gate showing exact recipient name and exact message text.
    approved = confirmation_gate.request(
        "send_message_by_name",
        {"app": app_label, "recipient": display_recipient, "message": message_text},
    )
    if not approved:
        return {
            "ok": False,
            "error": f"Message to {display_recipient} cancelled.",
            "recipient": display_recipient,
            "message_preview": message_text,
        }

    # Click Send button (preferred) or press Enter only AFTER explicit confirmation.
    for elem in win.descendants():
        try:
            info = elem.element_info
            if str(getattr(info, "control_type", "")) == "Button":
                name_low = (getattr(info, "name", "") or "").strip().lower()
                if any(h == name_low for h in send_hints):
                    elem.click_input()
                    return {"ok": True, "message": f"Sent to {chosen}."}
        except Exception:
            continue
    keyboard.send_keys("{ENTER}")
    return {"ok": True, "message": f"Sent to {chosen}."}


def register_message_skill(
    registry: ToolRegistry,
    config: DoomConfig,
    confirmation_gate: ConfirmationGate,
    memory_store: Any | None = None,
) -> None:
    """Register generic send_message_by_name tool driven by config.yaml messaging_recipes."""
    recipes = dict(config.raw.get("messaging_recipes") or {})

    def send_message_by_name(app: str, recipient_name: str, message: str) -> dict[str, Any]:
        app_key = (app or "whatsapp").strip().lower()
        recipe = recipes.get(app_key)
        if not recipe:
            return {"ok": False, "error": f"I don't have a messaging recipe for '{app}' in config.yaml."}
        if not (recipient_name or "").strip():
            return {"ok": False, "error": "Recipient name is required."}
        if not (message or "").strip():
            return {"ok": False, "error": "Message text is required."}

        resolved_name = _resolve_alias(recipient_name, memory_store)
        return _send_via_uia(recipe, resolved_name, message, confirmation_gate)

    registry.register(
        "send_message_by_name",
        "Send a message to a contact by NAME in a configured chat app (e.g. whatsapp). Always searches by name, verifies header, and stops at the confirmation gate before sending. Never ask for a phone number.",
        send_message_by_name,
        {
            "type": "object",
            "properties": {
                "app": {"type": "string", "description": "Chat app name from config.yaml messaging_recipes (e.g. whatsapp)."},
                "recipient_name": {"type": "string", "description": "Contact display name to search for."},
                "message": {"type": "string", "description": "Exact message text."},
            },
            "required": ["app", "recipient_name", "message"],
        },
    )
