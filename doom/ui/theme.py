"""Single source of truth for DOOM colors, typography, and spacing."""

from __future__ import annotations

# Dark-monarch villain palette (original design — Emerald Core)
VOID = "#070B09"
PANEL = "#111A16"
GUNMETAL = "#1E2A25"
TITANIUM = "#4F5D57"
COPPER = "#9A6B41"    # Induction coils (MK1 reference)
BRONZE = "#5A3D24"    # Shaded coil wraps
STEEL = "#9AA8A3"
TEXT = "#E6EEEA"
EMERALD = "#19B36B"
CRYSTAL = "#7EFFC1"   # Inner faceted prism highlights
GLOW = "#3DFF9A"      # Active states only
GOLD = "#C9A227"      # Confirmation prompt
AMBER = "#D98E2B"     # Subtle warning indicator
DANGER = "#D64545"    # Error state

# Typography (standard Windows system font, wide letter-spacing on wordmark)
FONT_FAMILY = "Segoe UI"
WORDMARK_TEXT = "D  O  O  M"
FONT_WORDMARK = (FONT_FAMILY, 10, "bold")
FONT_BODY = (FONT_FAMILY, 10)
FONT_SMALL = (FONT_FAMILY, 9)
FONT_BUTTON = (FONT_FAMILY, 9, "bold")

# Layout constants
BORDER_WIDTH = 1
PILL_WIDTH = 148
PILL_HEIGHT = 32
EXPANDED_WIDTH = 430
EXPANDED_HEIGHT = 158
TOP_MARGIN = 10
BOTTOM_MARGIN = 52
REACTOR_WIDTH = 340
REACTOR_HEIGHT = 276

STATE_COLORS = {
    "idle": EMERALD,
    "wake": GLOW,
    "listening": GLOW,
    "thinking": GLOW,
    "speaking": EMERALD,
    "success": GLOW,
    "error": DANGER,
    "sleep": GUNMETAL,
    "confirm": GOLD,
}

STATE_LABELS = {
    "idle": "STANDBY",
    "wake": "DOOM ONLINE",
    "listening": "LISTENING...",
    "thinking": "PROCESSING...",
    "speaking": "SPEAKING...",
    "success": "COMPLETE",
    "error": "ERROR",
    "sleep": "SLEEP",
    "confirm": "CONFIRM",
}


def to_css_vars() -> dict[str, str]:
    """Export palette and font tokens so WebView2 HUD reads colours ONLY from theme.py."""
    return {
        "--void": VOID,
        "--panel": PANEL,
        "--gunmetal": GUNMETAL,
        "--titanium": TITANIUM,
        "--copper": COPPER,
        "--bronze": BRONZE,
        "--crystal": CRYSTAL,
        "--steel": STEEL,
        "--text": TEXT,
        "--emerald": EMERALD,
        "--glow": GLOW,
        "--gold": GOLD,
        "--amber": AMBER,
        "--danger": DANGER,
        "--font": FONT_FAMILY,
    }
