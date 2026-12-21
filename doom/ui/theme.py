"""Single source of truth for DOOM colors, typography, and spacing."""

from __future__ import annotations

# Dark-monarch villain palette (original design)
VOID = "#070B09"
PANEL = "#111A16"
GUNMETAL = "#1E2A25"
STEEL = "#9AA8A3"
TEXT = "#E6EEEA"
EMERALD = "#19B36B"
GLOW = "#3DFF9A"      # Active states only
GOLD = "#C9A227"      # Confirmation prompt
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

STATE_COLORS = {
    "idle": EMERALD,
    "listening": GLOW,
    "thinking": GLOW,
    "speaking": EMERALD,
    "error": DANGER,
    "confirm": GOLD,
}


def to_css_vars() -> dict[str, str]:
    """Export palette and font tokens so WebView2 HUD reads colours ONLY from theme.py."""
    return {
        "--void": VOID,
        "--panel": PANEL,
        "--gunmetal": GUNMETAL,
        "--steel": STEEL,
        "--text": TEXT,
        "--emerald": EMERALD,
        "--glow": GLOW,
        "--gold": GOLD,
        "--danger": DANGER,
        "--font": FONT_FAMILY,
    }
