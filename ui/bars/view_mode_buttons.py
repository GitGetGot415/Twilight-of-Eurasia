"""The four red view-mode toggles (Resources/Blank/Units/Economy) for the
screens layered over the map (Orders, Production, Battle), in their bottom-left
corner beside the resource bar, so switching view types doesn't require backing
out to the map first. Kept in one place so their copies can't drift apart. The
map itself shows these toggles in its map-mode column (screens/game/map_buttons.py).
"""
import data.constants as c
from ui.widgets import ui_elements
from ui.widgets.ui_elements import Button

START_X = 10
STEP_X = 50
ROW_Y = c.SCREEN_HEIGHT - 50

MODES = ("RESOURCES", "BLANK", "UNITS", "ECONOMY")
_LABELS = {"RESOURCES": "Resources", "BLANK": "Blank", "UNITS": "Units", "ECONOMY": "Economy"}
_ICONS = {"RESOURCES": "resource", "BLANK": "blank", "UNITS": "unit", "ECONOMY": "industry"}

# Right edge of the row plus a margin. Orders draws the full-width bottom
# resource bar (ui.bars.resource_hud.draw_resource_bar) right where this row
# also sits, and Production a province owner's resources, so they start there
# instead of at their default x so the two don't overlap.
RESOURCE_BAR_OFFSET_X = START_X + STEP_X * len(MODES) + 40


def build(navigate):
    """Returns the four buttons. `navigate(mode)` fires on click -- pass a
    closure bound to the calling screen (see screens.game.map_input.navigate_view_mode)
    so the jump lands correctly regardless of which screen this row is drawn on.
    """
    icons = ui_elements.UI_ICONS
    return [
        Button(START_X + STEP_X * i, ROW_Y, "small_square", "red", _LABELS[mode],
               (lambda m=mode: navigate(m)), image=icons.get(_ICONS[mode]), show_text=False,
               sound_kind="select_view")
        for i, mode in enumerate(MODES)
    ]


def sync_highlight(buttons, secondary_mode):
    """Marks whichever button matches the map's current view mode selected."""
    for btn, mode in zip(buttons, MODES):
        btn.is_selected = (secondary_mode == mode)
