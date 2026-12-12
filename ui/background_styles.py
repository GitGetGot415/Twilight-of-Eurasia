"""Shared background colors and gradient strengths.

Edit these tables, then restart the game.
Colors use red, green, blue (RGB) values from 0 to 255.
A fourth color value sets opacity from 0 to 255.
Gradient strength must be zero or greater: 0 gives a flat fill; 1 gives standard shading.
Values above 1 increase contrast. Borders and bevels keep their existing appearance.
"""

import data.constants as c

COLOR_SLIDER_TRACK = (100, 100, 100)
COLOR_SLIDER_HANDLE = (200, 200, 200)

EDITOR_BG = (23, 35, 61, 245)

TEXT_INPUT_STYLE = {"color": (0, 0, 0), "gradient_strength": 0.0}

# Credits, help, confirmations, and other dialogs share this background.
DIALOG_STYLES = {
    "main": {"color": (40, 40, 40), "gradient_strength": 0.5},
    "file_browser": {"color": c.MODAL_BG, "gradient_strength": 1.0},
}

# Game panels retain their borders and layout in their screen modules.
COUNTRY_SUMMARY_STYLES = {
    "card": {"color": (35, 41, 53), "gradient_strength": 1.0},
}

# "other" and "infantry" are the styles named in production.SECTION_PANELS.
PRODUCTION_PANEL_STYLES = {
    "other": {"color": (60, 40, 20), "gradient_strength": 0.0},
    "infantry": {"color": (30, 60, 30), "gradient_strength": 0.0},
    "stats": {"color": (40, 40, 40), "gradient_strength": 0.0},
}

COMBAT_PANEL_STYLES = {
    "main": {"color": c.PANEL_THEME_DANGER[0], "gradient_strength": 0.5},
}

EDITOR_PANEL_STYLES = {
    "starting_economy": {"color": c.PANEL_THEME_INFO[0], "gradient_strength": 0.5},
    "starting_economy_list": {"color": c.PANEL_THEME_CONFIRM[0], "gradient_strength": 0.5},
}

# The research timeline is shared by play, spectators, and the country editor.
RESEARCH_PANEL_STYLES = {
    "slots": {"color": (40, 40, 60), "gradient_strength": 1.0},
    "details": {"color": (30, 30, 40), "gradient_strength": 1.0},
}

MUSIC_PANEL_STYLES = {
    "albums": {"color": (35, 35, 45), "gradient_strength": 1.0},
    "header": {"color": (25, 25, 30), "gradient_strength": 0.5},
    "controls": {"color": (35, 35, 45), "gradient_strength": 1.0},
}

# Shared sliders, scrollbars, and music progress use these RGB colors.
# Replace a color reference with an RGB tuple to override its default.
SLIDER_STYLES = {
    "track": {"color": COLOR_SLIDER_TRACK, "gradient_strength": 0.5},
    "handle": {"color": COLOR_SLIDER_HANDLE, "gradient_strength": 0.5},
    "locked": {"color": (60, 40, 40), "gradient_strength": 0.5},
    "progress": {"color": (255, 150, 50), "gradient_strength": 0.5},
}

# The main style applies to both the army editor and the custom emblem editor.
ARMY_EDITOR_STYLES = {
    "main": {"color": EDITOR_BG, "gradient_strength": 0.0},
    "name_field": {"color": (0, 0, 0), "gradient_strength": 0.0},
    "emblem_preview": {"color": (10, 20, 40), "gradient_strength": 1.0},
}

ARMY_BUTTON_STYLES = {
    "create": {"color": (42, 98, 73), "gradient_strength": 0.5},
    # Army cards use each army's symbol color. Unassigned uses constants.UNASSIGNED_ARMY_COLOR.
    "army_group": {"gradient_strength": 0.5},
    "unassigned": {"gradient_strength": 0.0},
}
