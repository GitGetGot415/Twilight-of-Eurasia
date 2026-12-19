from data import assets
from data.starting_defaults import get_starting_value

# Used for logical ownership assignment
WATER_MAPPING = {
    "ocean": "Ocean", 
    "coastal_sea": "Ocean", 
    "inland_sea": "Ocean", 
    "lakes": "Lakes"
}

# Used to check if terrain is water in several movement/combat files
WATER_TERRAINS = ["ocean", "coastal_sea", "inland_sea", "lakes"]

# Display colors for each terrain type on the Terrain map mode and in the map editor.
TERRAIN_COLORS = {
    "plains": (144, 238, 144),
    "forest": (0, 191, 0),
    "hills": (255, 255, 0),
    "mountain": (139, 69, 19),
    "desert": (255, 165, 0),
    "jungle": (0, 128, 0),
    "swamp": (255, 20, 147),
    "ocean": (0, 0, 255),
    "coastal_sea": (0, 133, 255),
    "inland_sea": (0, 194, 255),
    "lakes": (128, 255, 255),
}

# Owner groupings for logic and UI checks
UNPLAYABLE_NATIONS = ["None", "Unclaimed", "Ocean", "Lakes", "Spectator"]

# Width and Height
SCREEN_WIDTH = 1280
SCREEN_HEIGHT = 720

# Economy Data
# Manpower comes from population, set on each state's city (map editor). Each
# province holds an even share of its state's population and adds
# MANPOWER_DAILY_SHARE of that share to its owner each day; a province its owner
# has no core on adds NON_CORE_MANPOWER_SHARE of it.
MANPOWER_DAILY_SHARE = 0.00001
NON_CORE_MANPOWER_SHARE = 0.1
# A country's manpower pool when the game starts, or when it is released or
# releases others: this share of the population it holds.
STARTING_MANPOWER_SHARE = 0.01

BASE_POLITICAL_POWER_PER_DAY = 2.0
FOCUS_POLITICAL_POWER_COST_PER_DAY = 1.0
NATIONAL_MODIFIER_STATS = {
    "pp_gain": "Daily Political Power",
    "construction_speed": "Construction Speed",
    "military_factory_output": "Military Factory Output",
    "dockyard_output": "Dockyard Output",
    "research_speed": "Research Speed",
    "manpower_factor": "Manpower Gain",
    "combat_attack": "Division Attack",
    "training_speed": "Training Speed",
    "movement_speed": "Division Speed",
    "unit_disband_blocked": "Cannot Disband Units",
    "unit_training_blocked": "Cannot Train Units",
    "puppet_creation_blocked": "Cannot Create Puppets",
}

# The resources a country stores. Integrated puppets pay a share of each to
# their master (the Puppets screen sliders).
ECON_RESOURCE_KEYS = ("manpower",)

# --- Industry (data/queries/industry.py) ---
CIVILIAN_FACTORY = "Civilian Factory"
MILITARY_FACTORY = "Military Factory"
# Dockyards build ships, and only ships; military factories build everything else.
# A dockyard stands only in a state whose city is on the coast.
DOCKYARD = "Dockyard"
INFRASTRUCTURE = "Infrastructure"
CORE_PROJECT = "Core"
# Forming a faction (actions.create_faction): a construction project with no site,
# always first in the queue.
FACTION_PROJECT = "Faction"
FACTORY_BUILDINGS = (CIVILIAN_FACTORY, MILITARY_FACTORY, DOCKYARD)
CONSTRUCTION_BUILDINGS = (*FACTORY_BUILDINGS, INFRASTRUCTURE)
CONSTRUCTION_PROJECTS = (*CONSTRUCTION_BUILDINGS, CORE_PROJECT)
# How many factories a state can hold, per province of the state its owner holds.
FACTORY_SLOTS_PER_PROVINCE = 2
# Construction points one civilian factory adds per day, and how many
# civilian factories can work on one project.
CONSTRUCTION_PER_FACTORY = 5
MAX_FACTORIES_PER_PROJECT = 15
# Production points one military factory, or one dockyard, adds per day at full efficiency.
MILITARY_FACTORY_OUTPUT = 20
DOCKYARD_OUTPUT = 20
# A production line's efficiency starts low and grows each day to its cap.
LINE_START_EFFICIENCY = 0.2
# A line switched to another version of its equipment drops to this efficiency, if above it.
LINE_SWITCH_EFFICIENCY = 0.6
LINE_EFFICIENCY_GAIN = 0.01
LINE_MAX_EFFICIENCY = 1.0
# Military factories or dockyards one production line can take.
LINE_MAX_FACTORIES = 15
# Production points a conversion line takes to rebuild a stored ship as a newer one.
SHIP_CONVERSION_COST = 1000
# Share of its maximum health a damaged unit regains per day, paid for from
# the stockpile and manpower in proportion.
REINFORCE_PER_DAY = 0.1


GAME_TITLE = "Twilight of Eurasia"
# The one scenario that New Game starts.
SCENARIO_PATH = "scenarios/Twilight of Eurasia"

# ==========================================
# AUDIO DEFAULTS
# ==========================================


USE_SOLOUD = True

MUSIC_PITCH_TIMELINE_STATIC = "STATIC"
MUSIC_PITCH_TIMELINE_DYNAMIC = "DYNAMIC"

# ==========================================
# UI BARS
# ==========================================

# --- UI Component Heights ---
# The map has only a top bar; everything else floats over the map.
TOP_UI_HEIGHT = 44
TOTAL_UI_HEIGHT = TOP_UI_HEIGHT

TOP_BAR_UI_CENTER_Y = 10

# ==========================================
# STARTING GAME RULES & TIMING
# ==========================================

START_YEAR = 1990

BASE_RESEARCH_POINTS_PER_DAY = 10
RESEARCH_SLOTS = 3 # Number of techs a nation can research simultaneously

# Faction partners that have already completed the exact tech level being
# researched share their findings. Each partner makes research points 10% more
# effective; five or more partners reach the 50% cap.
FACTION_NAME_MAX_LENGTH = 60
FACTION_RESEARCH_BONUS_PER_MEMBER = 0.10
FACTION_RESEARCH_BONUS_CAP = 0.50

# Research tracks whose equipment tiers are identified by year.
DATED_UNIT_RESEARCH_TRACKS = (
    "infantry_type", "armored_car", "light_tank", "main_battle_tank", "destroyer", "submarine",
)

# ==========================================
# TRUCES
# ==========================================

# The range the map editor allows for the truce_days scenario rule.
MIN_TRUCE_DAYS = 0
MAX_TRUCE_DAYS = 360

# ==========================================
# PUPPET SETTINGS
# ==========================================

PUPPET_TYPE_AUTONOMOUS = "Autonomous"
PUPPET_TYPE_INTEGRATED = "Integrated"
MAX_PUPPET_SIPHON = 0.50

# ==========================================
# GLOBAL COLORS & PALETTES
# ==========================================

CHECKERBOARD_COLOR = tuple(get_starting_value("settings", "checkerboard_color"))
CHECKERBOARD_GLOW_COLOR = tuple(get_starting_value("settings", "checkerboard_glow_color"))
FOCUS_TREE_BOARD_COLOR = tuple(get_starting_value("settings", "focus_tree_board_color"))

UI_COLORS = {
    "red": ((200, 0, 0), (255, 50, 50)),
    "header_red": ((150, 35, 35), (195, 60, 60)),
    "orange": ((200, 90, 0), (255, 140, 50)),
    "pink": ((200, 100, 100), (255, 150, 150)),
    "green": ((0, 150, 0), (0, 200, 0)),
    "light_blue": ((100, 100, 200), (150, 150, 255)),
    "blue": ((0, 0, 200), (50, 50, 255)),
    "white": ((200, 200, 200), (255, 255, 255)),
    "grey": ((100, 100, 100), (150, 150, 150))
}

SIZES = {
    "tiny_square": (30, 30),
    # Research node buttons.
    "tech_square": (60, 60),
    "tech_square_medium": (100, 60),
    "tech_square_wide": (150, 60),
    "tech_square_very_wide": (200, 60),
    "tech_square_ultra_wide": (270, 60),
    "production": (130, 30),
    "orders": (100, 50),
    "small": (100, 40),
    "tiny": (80, 30),
    "song": (580, 30),
    "save_file": (745, 30),
    "menu": (180, 50),
    "medium": (200, 50),
    "scenario_setting_info": (32, 32),
    "list_row": (520, 34),
    # File browser sidebar shortcut.
    "browser_place": (210, 30),
}

COLOR_GOLD_HIGHLIGHT = (255, 215, 0)
COLOR_SUCCESS_GREEN = (100, 255, 100)
COLOR_DANGER_RED = (255, 100, 100)
COLOR_DIM_BORDER = (100, 100, 100)

COLOR_RESOURCE_POLITICAL_POWER = (240, 200, 90)
COLOR_RESOURCE_MANPOWER = (100, 200, 255)
COLOR_RESOURCE_CIVILIAN = (230, 200, 120)
COLOR_RESOURCE_MILITARY = (220, 130, 110)

COLOR_CHROMA_PINK = (255, 0, 255)

# ==========================================
# UI PALETTE / GEOMETRY
# ==========================================
# The shared vocabulary for chrome that every screen draws. Before these existed
# the same values were retyped as literals -- (200,200,200) alone appeared 79
# times -- so a palette tweak meant a repo-wide find-and-replace that always
# missed a few sites and left screens visibly out of step with each other.

# Body text, brightest to dimmest.
UI_TEXT_BRIGHT = (220, 220, 220)
UI_TEXT_LIGHT = (200, 200, 200)
UI_TEXT_DIM = (170, 170, 210)   # small column headers above list panes
UI_TEXT_MUTED = (150, 150, 150)

UI_ACCENT_BLUE = (100, 150, 255)

# Modal panels: the dim layer behind them, the box itself, and where the title
# sits relative to the box's top edge.
MODAL_OVERLAY_ALPHA = 200
MODAL_BG = (37, 42, 43)
MODAL_BORDER = (91, 97, 92)
MODAL_TITLE_Y_OFFSET = 14

# Panels layered over the live map (sidebar, order queue, diplomacy popup).
HUD_PANEL_BG = MODAL_BG
HUD_PANEL_BORDER = MODAL_BORDER
HUD_BUTTON_COLOR = (53, 61, 61)
HUD_HOVER_COLOR = (66, 74, 73)
HUD_INSET_COLOR = (29, 34, 35)
HUD_TEXT_COLOR = (228, 223, 210)
HUD_ACCENT_COLOR = (192, 163, 107)
HUD_DANGER_COLOR = (96, 48, 45)
HUD_GOLD_COLOR = (118, 92, 34)
HUD_GOLD_HOVER_COLOR = (142, 112, 46)
HUD_GOLD_PRESSED_COLOR = (88, 68, 24)

# Tool-window panel themes: (background, border, border width). Unpack one
# straight into a MapOverlayScreen subclass and it gets the whole look:
#
#     class StartingEconomyListScreen(MapOverlayScreen):
#         PANEL_BG, PANEL_BORDER, PANEL_BORDER_WIDTH = c.PANEL_THEME_CONFIRM
#
# Seventeen panels used to pass their own hand-picked RGB straight to
# ui_bars.draw_modal_box -- no two calls alike, several a couple of RGB points
# apart from each other, and two files repeating the same tuple twice. The
# border is what carries a panel's identity, so the backgrounds are all
# MODAL_BG apart from the deliberately red-tinted danger one.
PANEL_THEME_DANGER  = ((40, 30, 30), (255, 50, 50), 3)   # declaring war, leaving, wiping the map
PANEL_THEME_CONFIRM = (MODAL_BG, (76, 175, 80), 3)       # agreeing to something: peace, trade
PANEL_THEME_INFO    = (MODAL_BG, HUD_PANEL_BORDER, 2)   # showing state: puppets, diplomacy

# Pixels per wheel notch. Screen.scroll_speed mirrors this; panels that roll
# their own wheel handling should read it from here rather than redeclaring it.
SCROLL_STEP = 30

ELLIPSIS = "..."

# Single-line text entry boxes. Nine screens each had their own fill/border
# pair; these are the values they all draw with now (see
# ui_elements.draw_text_box). The focused box lights up and gains a white edge.
INPUT_BORDER = (150, 150, 150)
INPUT_BORDER_ACTIVE = (255, 255, 255)

# Back button placement. Full-screen menus anchor to the top-left corner;
# screens layered over the map sit beside the top UI bar instead.
BACK_BTN_TOPLEFT = (20, 20)

# Owner names that mean "nobody owns this". Deliberately NOT UNPLAYABLE_NATIONS:
# that list also carries "Spectator"
# and omits "", so substituting it would change which provinces count as empty.
OWNERLESS_OWNERS = ("Unclaimed", "None", "Ocean", "Lakes")
UNOWNED_LAND_OWNERS = ("Unclaimed", "None", "")

# Notification badge on buttons (ui_elements.draw_notification_badge).
BADGE_COLOR = (255, 50, 50)

# ==========================================
# CAMERA & MAP RENDERING
# ==========================================

MAX_CAMERA_ZOOM = 10.0

# Water brightness stuff
OCEAN_DARK_BLUE = (10, 20, 40)
OCEAN_LIGHT_BLUE = (40, 100, 180)

# ==========================================
# DEFAULT UNIT STATS (Fallbacks)
# ==========================================

DEFAULT_UNIT_HP = 100
DEFAULT_UNIT_ATK = 5
DEFAULT_UNIT_DEF = 0
DEFAULT_UNIT_SPD = 1
# Map pixels traveled per game day at speed 1.
MOVEMENT_PIXELS_PER_SPEED = 30

#: The roman numeral alphabet, largest first. Both directions of the conversion
#: read it, so they cannot disagree about which symbols exist: data/queries/unit_info.py's
#: roman_to_int used to know only I/V/X while _gen_roman could emit L and C, so
#: a tier numeral past XLIX parsed as a smaller number (or as zero) and the tier
#: suffix silently failed to strip off a unit's name.
ROMAN_SYMBOL_VALUES = (
    ("M", 1000), ("CM", 900), ("D", 500), ("CD", 400),
    ("C", 100), ("XC", 90), ("L", 50), ("XL", 40),
    ("X", 10), ("IX", 9), ("V", 5), ("IV", 4), ("I", 1),
)

#: Single-letter values, for parsing in the subtractive-notation direction.
ROMAN_LETTER_VALUES = {sym: val for sym, val in ROMAN_SYMBOL_VALUES if len(sym) == 1}


def _gen_roman(n):
    res = ""
    for sym, val in ROMAN_SYMBOL_VALUES:
        while n >= val:
            res += sym
            n -= val
    return res

ROMAN_NUMERALS = {i: _gen_roman(i) for i in range(1, 101)}


# ==========================================
# COMBAT WIDTH
# ==========================================
# How many units each side of a land battle puts in its front line; the rest
# wait in reserve. See map_logic/system32/combat_rules.py. The terrain of the
# defended province can override it (combat_rules.combat_width_for_terrain), and
# every province an attack comes from past the first adds
# COMBAT_WIDTH_PER_DIRECTION of it, up to MAX_COMBAT_WIDTH_MULTIPLIER times the
# width. Sea battles have no width.
COMBAT_WIDTH = 6
COMBAT_WIDTH_BY_TERRAIN = {
    "mountain": 4,
    "plains": 8,
}
COMBAT_WIDTH_PER_DIRECTION = 0.5
MAX_COMBAT_WIDTH_MULTIPLIER = 2.0

# ==========================================
# CONVOY LOGIC
# ==========================================

CONVOY_MAX_HP = 1000
CONVOY_ATK = 100
CONVOY_DEF = 0
CONVOY_SPEED = 1

# Orders that take days and are therefore a standing commitment, not a plan
# to be re-derived. The AI wipes its units' orders when it replans so it can
# rethink its movement; these are the ones it must NOT wipe, or the order is
# destroyed before the day processor ever sees it. A unit doing any of
# these cannot also move.

# ==========================================
# STAT ICONS
# ==========================================

ICON_ATTACK = "Attack"
ICON_DEFENSE = "Shield"
ICON_HEALTH = "Heart"

# ==========================================
# CORE TERRITORY
# ==========================================
# Damage a unit deals in a province its owner has a core on, or not.
CORE_TERRITORY_DAMAGE = 1.1
NON_CORE_TERRITORY_DAMAGE = 0.9


# ==========================================
# AI UNIT VALUATION (map_logic/ai/ai_unit_eval.py)
# ==========================================
# Weights for the stat-derived replacement for the lists above. They are applied
# to values normalised against the mean of whatever the nation can currently
# build, so they stay meaningful after any rebalance of the unit library.

# Waves deep a tile is worth reinforcing to: one front line, and one relief line
# to replace it as it breaks. Bodies past this cannot reach the front line before
# the battle resolves, and they absorb nothing while they wait in reserve --
# which is the single biggest difference from the model this replaced, where
# every extra body thinned the volley for the whole stack.
AI_RESERVE_DEPTH = 2.0


# ==========================================
# RELATION MODIFIERS & COLORS
# ==========================================

REL_MOD_AT_WAR = -100
REL_MOD_IN_FACTION = 80
REL_MOD_RECENT_WAR = -20
REL_MOD_RECENT_FACTION = -20
REL_MOD_COMMON_ENEMY = 20

# How a puppet and its master regard each other. Asymmetric on purpose: a
# master is fonder of the puppet it installed than the puppet is of the master.
REL_MOD_MASTER_OF = 50   # our view of a nation we puppeted
REL_MOD_PUPPET_OF = 20   # our view of the nation that puppeted us

#: Opinion lost per province the other country holds that has our core, and at most.
REL_MOD_PER_DISPUTE = -5
REL_MOD_MAX_DISPUTE_PENALTY = -50


# ==========================================
# FILE PATHS
# ==========================================

# Directories
ASSETS_ROOT_DIR = assets.asset_source_root(assets.LOCAL_ASSETS_DIR)
SHARED_ASSETS_ROOT_DIR = assets.asset_source_root(assets.GLOBAL_ASSETS_DIR)
ASSETS_DIR = f"{ASSETS_ROOT_DIR}/images"
CLASSIC_UNIT_ART_DIR = f"{ASSETS_ROOT_DIR}/classic"
BUILDINGS_DIR = f"{ASSETS_ROOT_DIR}/buildings"
ICON_PATH = f"{ASSETS_ROOT_DIR}/icon/icon.png"
# Small player-facing emblems used by persistent armies.  They are loaded
# under an army-specific key, so a generic filename such as ``Star.png``
# cannot replace normal unit or UI art.
ARMY_SYMBOLS_DIR = f"{SHARED_ASSETS_ROOT_DIR}/symbols"
ARMY_SYMBOL_KEY_PREFIX = "Army Symbol "
DEFAULT_ARMY_SYMBOL_COLOR = (210, 70, 70)
UNASSIGNED_ARMY_ID = "__unassigned__"
# A general's skills (nation_data[country]["generals"][id]): each a level from
# GENERAL_LEVELS, giving GENERAL_BONUS_PER_LEVEL per level above the first to
# the attack, defense, or movement speed of the units of the army they command.
GENERAL_STATS = ("attack", "defense", "speed")
GENERAL_LEVELS = (1, 9)
GENERAL_BONUS_PER_LEVEL = 0.05
# A recruited general's skills are each a random level from this range.
GENERAL_RECRUIT_LEVELS = (1, 3)
UNASSIGNED_ARMY_COLOR = (55, 55, 55)
# New armies choose one of these high-contrast colors.  Keeping the palette
# bounded makes both their emblems and the matching Orders roster bands easy
# to distinguish against the map and panel backgrounds.
ARMY_SYMBOL_COLOR_CHOICES = (
    DEFAULT_ARMY_SYMBOL_COLOR, (55, 145, 225), (70, 180, 105),
    (225, 160, 45), (155, 100, 220), (45, 185, 180),
    (225, 95, 155), (200, 120, 65),
)
ARMY_SYMBOL_ROTATIONS = (0, 90, 180, 270)
DEFAULT_ARMY_SYMBOL_ROTATION = ARMY_SYMBOL_ROTATIONS[0]
DEFAULT_ARMY_SYMBOL_FLIPPED = False
ARMY_CUSTOM_SYMBOL_SIZE = 20
ARMY_CUSTOM_SYMBOL_RED = "R"
ARMY_CUSTOM_SYMBOL_BLACK = "B"
ARMY_CUSTOM_SYMBOL_EMPTY = "."
BACKGROUNDS_DIR = f"{ASSETS_ROOT_DIR}/backgrounds"
FLAGS_DIR = f"{SHARED_ASSETS_ROOT_DIR}/flags"
PORTRAITS_DIR = f"{SHARED_ASSETS_ROOT_DIR}/portraits"
TERRAINS_DIR = f"{SHARED_ASSETS_ROOT_DIR}/terrains"
MOUSE_DIR = f"{SHARED_ASSETS_ROOT_DIR}/mouse"
SOUNDS_DIR = f"{SHARED_ASSETS_ROOT_DIR}/sounds"
FILE_SYSTEM_ICONS_DIR = f"{SHARED_ASSETS_ROOT_DIR}/file_system"
MUSIC_DIR = f"{ASSETS_ROOT_DIR}/music"
# Audio files the game plays from an album folder.
MUSIC_AUDIO_EXTENSIONS = (".mp3", ".wav", ".ogg")
# main.py overwrites this at startup with the saves_dir in the settings file.
SAVES_DIR = get_starting_value("settings", "saves_dir")

# Default Map Assets
DEFAULT_FLAG_PATH = f"{FLAGS_DIR}/default_flag.png"
DEFAULT_PORTRAIT_PATH = f"{PORTRAITS_DIR}/default_portrait.png"
# The portrait of a general without one of their own, in PORTRAITS_DIR.
GENERIC_PORTRAIT_FILE = "generic_portrait.png"

CHECKERBOARD_SCROLL_SPEED = get_starting_value("settings", "checkerboard_scroll_speed")  # pixels/sec
CHECKERBOARD_GRADIENT_STRENGTH = get_starting_value("settings", "checkerboard_gradient_strength")
MAX_CHECKERBOARD_SCROLL_SPEED = 100
MAX_CHECKERBOARD_GRADIENT_STRENGTH = 2.0

FLAG_SIZE = (60, 40)
PORTRAIT_SIZE = (60, 60)

# Fonts & Sounds
FONT_PATH_DEFAULT = f"{ASSETS_ROOT_DIR}/fonts/unifont.otf"

SOUND_CLICK_PATH = f"{SOUNDS_DIR}/Slider.wav"
SOUND_SLIDER_PATH = f"{SOUNDS_DIR}/Info.mp3"

# JSON Data
RESEARCH_TEMPLATE_PATH = "data/json/research_template.json"
BUILDING_DATA_PATH = "data/json/building_data.json"
MENU_LINKS_PATH = "data/json/menu_links.json"
GENERAL_NAMES_PATH = "data/json/general_names.json"
SETTINGS_CONFIG_PATH = "data/json/settings.local.json"

# ==========================================
# SAVING SETTINGS
# ==========================================

# Library files in data/json/ keep four-space indentation.
LIBRARY_JSON_INDENT = 4
# Save and map JSON (meta.json, map_data.json) indents nested dicts and
# non-flat lists by SAVE_INDENT spaces and keeps flat primitive lists on one
# line. See map_files.dump_save_text.
SAVE_INDENT = 2
ARCHIVE_EXTENSION = ".eurasia"
# A file's modification time as shown (time.strftime), and a new save's folder name.
FILE_TIME_FORMAT = "%d %b %Y, %H:%M"
SAVE_NAME_FORMAT = "%Y-%m-%d_%H-%M-%S"

# Mouse controls are a per-button action map. The defaults come from
# starting_defaults.json; names and labels here describe the available actions.
MOUSE_BUTTONS = ((1, "left", "Left"), (2, "middle", "Middle"),
                 (3, "right", "Right"))
MOUSE_CONTROL_ACTIONS = (
    ("select_units", "Select unit stacks", "Click a visible stack to select it."),
    ("box_select_units", "Box-select unit stacks", "Hold and drag to select multiple stacks."),
    ("pan_map", "Pan the map", "Hold and drag to pan in every map workspace."),
    ("issue_orders", "Give move orders", "Click a destination for selected units."),
)


def default_mouse_button_actions():
    """Return an independent copy suitable for a controller or save default."""
    return get_starting_value("settings", "mouse_button_actions")


# Mirrored at startup and whenever Mouse Settings changes; direct map-input
# paths deliberately use this cached mapping rather than reading a file/event.
MOUSE_BUTTON_ACTIONS = default_mouse_button_actions()

# ==========================================
# RUNTIME SETTINGS
# ==========================================
# Shared save paths, map input and background rendering read these settings
# without depending on the Controller.

def apply_runtime_settings(values):
    """Mirrors the settings above onto this module.

    `values` is any mapping keyed by setting name; keys it does not carry are
    left alone, so a screen that changed one setting can pass just that one.
    """
    global SAVES_DIR, MOUSE_BUTTON_ACTIONS
    global CHECKERBOARD_SCROLL_SPEED, CHECKERBOARD_GRADIENT_STRENGTH
    if "saves_dir" in values:
        SAVES_DIR = values["saves_dir"]
    if "mouse_button_actions" in values:
        MOUSE_BUTTON_ACTIONS = values["mouse_button_actions"]
    if "checkerboard_scroll_speed" in values:
        CHECKERBOARD_SCROLL_SPEED = values["checkerboard_scroll_speed"]
    if "checkerboard_gradient_strength" in values:
        CHECKERBOARD_GRADIENT_STRENGTH = values["checkerboard_gradient_strength"]
