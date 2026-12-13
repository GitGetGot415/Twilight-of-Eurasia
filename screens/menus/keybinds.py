import pygame
from ui.navigation.screen import Screen
from ui.widgets.ui_elements import Button, make_back_button
import data.constants as c
from data.settings_io import default_keybinds, save_settings
from ui.widgets import text_utils
from ui.rendering.font_manager import fonts

# --- Keybinds screen layout ---
KEYBINDS_BUTTON_SIZE = (355, 36)
KEYBINDS_LABEL_MARGIN = 8
KEYBINDS_COLUMN_GAP_X = 24
KEYBINDS_ROW_START_Y = 150
KEYBINDS_ROW_GAP_Y = 42
KEYBINDS_RESET_Y = c.SCREEN_HEIGHT - 70
# A section's heading sits this far above its first row; a later section in a
# column starts this far below the last row of the one before it.
KEYBINDS_HEADING_OFFSET_Y = 20
KEYBINDS_SECTION_GAP_Y = 50
KEYBINDS_WARNING_TOP_Y = 600
KEYBINDS_WARNING_SIDE_MARGIN = 55
# Each binding gets an adjacent clear button.
KEYBINDS_REMOVE_GAP_X = 5
KEYBINDS_REMOVE_SIZE = (30, 30)
KEYBINDS_REMOVE_Y_NUDGE = (KEYBINDS_BUTTON_SIZE[1] - KEYBINDS_REMOVE_SIZE[1]) // 2
KEYBINDS_COLUMN_WIDTH = KEYBINDS_BUTTON_SIZE[0] + KEYBINDS_REMOVE_GAP_X + KEYBINDS_REMOVE_SIZE[0]

# (action, label) in screen order. Bindings belong to starting_defaults.json.
KEYBIND_ACTIONS = (
    ("FULLSCREEN", "Fullscreen"),
    ("BACK", "Back"),
    ("CLEAR_ORDERS", "Clear Orders"),
    ("PAUSE", "Pause"),
    ("SPEED_UP", "Faster"),
    ("SPEED_DOWN", "Slower"),
)

# Map-camera bindings sit together below the mouse clicks.
MAP_PANNING_KEYBIND_ACTIONS = (
    ("PAN_LEFT", "Pan Left"),
    ("PAN_RIGHT", "Pan Right"),
    ("PAN_UP", "Pan Up"),
    ("PAN_DOWN", "Pan Down"),
)

# Keys that open the menu row's screens, as a click on its button does.
MENU_KEYBIND_ACTIONS = (
    ("DECISIONS", "Decisions"),
    ("RESEARCH", "Research"),
    ("CONSTRUCTION", "Construction"),
    ("PRODUCTION", "Production"),
    ("DEPLOYMENT", "Deployment"),
)

# Keyboard mouse clicks head the left column.
MOUSE_CLICK_KEYBIND_ACTIONS = (
    ("MOUSE_LEFT_CLICK", "Left Click"),
    ("MOUSE_MIDDLE_CLICK", "Middle Click"),
    ("MOUSE_RIGHT_CLICK", "Right Click"),
)

ALL_KEYBIND_ACTIONS = (MOUSE_CLICK_KEYBIND_ACTIONS + MAP_PANNING_KEYBIND_ACTIONS
                       + MENU_KEYBIND_ACTIONS + KEYBIND_ACTIONS)

# Columns, left to right, each a list of (heading, actions) sections, top to bottom.
KEYBIND_COLUMNS = (
    (("Mouse Clicks", MOUSE_CLICK_KEYBIND_ACTIONS), ("Map Panning", MAP_PANNING_KEYBIND_ACTIONS)),
    (("Menus", MENU_KEYBIND_ACTIONS),),
    (("Other Keybinds", KEYBIND_ACTIONS),),
)


def _binding_sections():
    """(x, y of the first row, heading, actions) for every section."""
    step = KEYBINDS_COLUMN_WIDTH + KEYBINDS_COLUMN_GAP_X
    group_width = len(KEYBIND_COLUMNS) * step - KEYBINDS_COLUMN_GAP_X
    left = (c.SCREEN_WIDTH - group_width) // 2
    for index, sections in enumerate(KEYBIND_COLUMNS):
        y = KEYBINDS_ROW_START_Y
        for heading, actions in sections:
            yield left + index * step, y, heading, actions
            y += len(actions) * KEYBINDS_ROW_GAP_Y + KEYBINDS_SECTION_GAP_Y


def keybind_conflicts(keybinds):
    """Return every shared key and its user-facing actions, without rejecting it."""
    by_key = {}
    defaults = default_keybinds()
    for action, label in ALL_KEYBIND_ACTIONS:
        key = keybinds.get(action, defaults[action])
        if key is not None:
            by_key.setdefault(key, []).append(label)
    return [(key, labels) for key, labels in by_key.items() if len(labels) > 1]

class Keybinds(Screen):
    """Settings sub-screen: every rebindable key, moved out of Settings itself
    so that screen doesn't have to grow a row per action."""

    preview = False
    back_state = "SETTINGS"
    title = "Keybinds"

    def __init__(self, controller, *, preview=False):
        super().__init__()
        self.controller = controller
        self.preview = preview
        self.listening_for = None
        self.refresh_ui()

    def start_listening(self, action):
        self.listening_for = action
        self.refresh_ui()

    def refresh_ui(self):
        self.elements = [make_back_button(self.exit_screen)]

        for x, y, _heading, actions in _binding_sections():
            self._add_binding_column(actions, x, y)

        self.elements.append(
            Button("centered", KEYBINDS_RESET_Y, "medium", "red", "Reset Keybinds", self.reset_defaults)
        )

    def _add_binding_column(self, actions, x, y):
        """Build one section's keybind rows from the canonical action list."""
        for action, label in actions:
            self._add_binding_button(action, label, x, y)
            y += KEYBINDS_ROW_GAP_Y

    def _add_binding_button(self, action, label, x, y):
        """Build a button that either shows or captures one binding."""
        if self.listening_for == action:
            text = "Press any key..."
        else:
            key = self.controller.keybinds[action]
            key_name = pygame.key.name(key).upper() if key is not None else "UNASSIGNED"
            text = f"{label} Key: {key_name}"
        text_width = KEYBINDS_BUTTON_SIZE[0] - 2 * KEYBINDS_LABEL_MARGIN
        text = "\n".join(text_utils.wrap_text(text, fonts.get("button"), text_width))
        self.elements.append(
            Button(x, y, KEYBINDS_BUTTON_SIZE, "grey", text,
                   lambda a=action: self.start_listening(a))
        )
        self.elements.append(
            Button(x + KEYBINDS_BUTTON_SIZE[0] + KEYBINDS_REMOVE_GAP_X,
                   y + KEYBINDS_REMOVE_Y_NUDGE, KEYBINDS_REMOVE_SIZE, "red", "x",
                   lambda a=action: self.remove_binding(a), font_preset="tiny")
        )

    def remove_binding(self, action):
        """Persist an explicitly unassigned key without affecting other bindings."""
        self.controller.keybinds[action] = None
        self.listening_for = None
        if not self.preview:
            save_settings(self.controller)
        self.refresh_ui()

    def reset_defaults(self):
        self.controller.keybinds = default_keybinds()
        if not self.preview:
            save_settings(self.controller)
        self.refresh_ui()

    def additional_events(self, event):
        if self.listening_for and event.type == pygame.KEYDOWN:
            self.controller.keybinds[self.listening_for] = event.key
            if not self.preview:
                save_settings(self.controller)
            self.listening_for = None
            self.refresh_ui()

    def handle_back_key(self):
        # Ignore Escape while a key is being rebound; it belongs to the capture.
        if not self.listening_for:
            self.go_back()

    def additional_draw(self, surface):
        """Label the sections and expose non-blocking duplicate-key warnings."""
        font = fonts.get("small")
        for x, y, heading, _actions in _binding_sections():
            label = font.render(heading, True, c.UI_TEXT_DIM)
            surface.blit(label, label.get_rect(
                center=(x + KEYBINDS_BUTTON_SIZE[0] // 2, y - KEYBINDS_HEADING_OFFSET_Y)))

        conflicts = keybind_conflicts(self.controller.keybinds)
        if not conflicts:
            return
        warning_font = fonts.get("tiny")
        heading = font.render("Keybind warning", True, (255, 195, 85))
        surface.blit(heading, (KEYBINDS_WARNING_SIDE_MARGIN, KEYBINDS_WARNING_TOP_Y))
        y = KEYBINDS_WARNING_TOP_Y + heading.get_height() + 3
        max_width = c.SCREEN_WIDTH - (2 * KEYBINDS_WARNING_SIDE_MARGIN)
        for key, labels in conflicts:
            message = (f"{pygame.key.name(key).upper()} is assigned to "
                       f"{', '.join(labels)}. Both actions may trigger together.")
            for line in text_utils.wrap_text(message, warning_font, max_width):
                text = warning_font.render(line, True, (255, 220, 155))
                surface.blit(text, (KEYBINDS_WARNING_SIDE_MARGIN, y))
                y += text.get_height() + 2
