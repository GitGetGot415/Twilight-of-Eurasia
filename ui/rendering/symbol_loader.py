import pygame
import os
from fnmatch import fnmatchcase
import numpy as np
import data.constants as c

from data import queries

CLASSIC_UNIT_ART_DIR = c.CLASSIC_UNIT_ART_DIR
COMBAT_BUBBLES_DIR = f"{c.ASSETS_ROOT_DIR}/combat_bubbles"
# Factory building art, kept out of the flat
# UI images folder since building names/levels multiply fast. Loaded into
# the same SYMBOLS name->Surface map as ASSETS_DIR -- see symbol_loader.load_symbols.
BUILDINGS_DIR = c.BUILDINGS_DIR
# Zoom multipliers for map symbols. Unlisted symbols use 1.0.
SYMBOL_SCALES = {"Motorized Infantry": 0.4}
# Research-screen icon multipliers, by image filename or wildcard pattern.
RESEARCH_ICON_SCALES = {"Infantry*.png": 1.6, "Infantry Fighting Vehicle.png": 1}


SYMBOLS = {}
COLORED_SYMBOLS = {}

#: What each requested name resolved to: its key in SYMBOLS, or None for "no
#: such icon anywhere".
#: The map asks for one symbol per unit box per frame.
RESOLVED_NAMES = {}

#: (image identity, color, alpha, size) -> the scaled surface. Shared with every
#: caller asking for the same picture, so what comes back is read-only: pass
#: `alpha` to get_symbol rather than calling set_alpha on the result, or the next
#: caller inherits it. Everything else here already copies before it mutates.
SCALED_SYMBOLS = {}

# Player-drawn army emblems use a tiny JSON pixel grid rather than a file on
# disk. Cache their rendered forms by grid, army RGB, and destination size just
# like the regular symbol path, because map rendering may request them every frame.
CUSTOM_ARMY_SYMBOLS = {}

#: Zoom is continuous, so every notch of it mints a new size. Emptied wholesale
#: rather than evicted one at a time -- these are small surfaces and the cache
#: refills from whatever is on screen inside a frame.
SCALED_CACHE_LIMIT = 4000


def clear_caches():
    """Drops everything derived from SYMBOLS. Called when SYMBOLS changes."""
    RESOLVED_NAMES.clear()
    SCALED_SYMBOLS.clear()
    COLORED_SYMBOLS.clear()
    CUSTOM_ARMY_SYMBOLS.clear()


def load_symbols():
    """Load flat icons, classic art, bubbles, army emblems, and building art."""
    for path in (c.ASSETS_DIR, CLASSIC_UNIT_ART_DIR, COMBAT_BUBBLES_DIR):
        _load_flat_symbols(path)
    _load_army_symbols(c.ARMY_SYMBOLS_DIR)
    _load_flat_symbols(BUILDINGS_DIR)

    # Both caches below are keyed on names resolved against the loaded set.
    clear_caches()


def _load_flat_symbols(path):
    """Load the PNG symbols in one flat asset folder into ``SYMBOLS``."""
    if not os.path.exists(path):
        return

    for file in os.listdir(path):
        if file.endswith(".png"):
            name = os.path.splitext(file)[0]
            # Load and keep transparency
            img = pygame.image.load(os.path.join(path, file)).convert_alpha()
            SYMBOLS[name] = img


def _load_army_symbols(path):
    """Load army emblems without allowing their filenames to shadow game art."""
    if not os.path.exists(path):
        return
    for file in os.listdir(path):
        if file.lower().endswith(".png"):
            name = os.path.splitext(file)[0]
            SYMBOLS[f"{c.ARMY_SYMBOL_KEY_PREFIX}{name}"] = (
                pygame.image.load(os.path.join(path, file)).convert_alpha())


def get_research_scale(name):
    """Return the resolved image's research multiplier from RESEARCH_ICON_SCALES.

    Apply this multiplier after node settings. Keys are image filenames or
    wildcard patterns. Unlisted images use 1.0.
    """
    resolved = _resolve_name(name)
    if resolved is None:
        return 1.0
    filename = resolved + ".png"
    if filename in RESEARCH_ICON_SCALES:
        return RESEARCH_ICON_SCALES[filename]
    for pattern, scale in RESEARCH_ICON_SCALES.items():
        if fnmatchcase(filename, pattern):
            return scale
    return 1.0


# --- NumPy Colorizer ---
def colorize_red_image(img, new_color):
    """Treats the Red channel as brightness, but ONLY for red-tinted pixels.
       Leaves white, grey, and black pixels completely untouched."""
    
    # 1. Extract RGB and Alpha channels. Convert to float32 for precise math.
    rgb = pygame.surfarray.pixels3d(img).astype(np.float32)
    alpha = pygame.surfarray.pixels_alpha(img)

    # 2. Isolate the "Redness" (How much Red dominates Green and Blue)
    max_gb = np.maximum(rgb[:, :, 1], rgb[:, :, 2])
    
    # Calculate saturation of the red channel. 
    # 1e-5 prevents division by zero on pure black pixels.
    redness = np.clip((rgb[:, :, 0] - max_gb) / (rgb[:, :, 0] + 1e-5), 0, 1)
    
    # Expand 'redness' to 3 dimensions so we can multiply it with our RGB arrays
    redness_3d = redness[:, :, np.newaxis]

    # 3. Calculate the Colorized Version for the red parts
    brightness = rgb[:, :, 0:1] / 255.0  # Keep it 3D for broadcasting
    target_rgb = np.array(new_color, dtype=np.float32)
    colorized_pixels = brightness * target_rgb

    # 4. Blend original and colorized based on the redness mask
    # Grayscale pixels (redness = 0) keep their original color.
    # Red pixels (redness = 1) get fully replaced by the target color.
    final_rgb = (rgb * (1.0 - redness_3d)) + (colorized_pixels * redness_3d)

    # 5. Build the new surface
    new_img = pygame.Surface(img.get_size(), pygame.SRCALPHA)
    pygame.surfarray.blit_array(new_img, final_rgb.astype(np.uint8))

    # 6. Copy the original alpha channel back over
    alpha_dest = pygame.surfarray.pixels_alpha(new_img)
    np.copyto(alpha_dest, alpha)

    return new_img

def _resolve_name(name):
    """Which SYMBOLS key `name` should draw, or None if nothing matches."""
    if name not in RESOLVED_NAMES:
        RESOLVED_NAMES[name] = _resolve_in(name, SYMBOLS)
    return RESOLVED_NAMES[name]


_CLASSIC_SYMBOL_PATHS = None


def _resolve_in(name, table):
    """Which key of `table` (a SYMBOLS-shaped dict) `name` should draw, or None.

    A unit draws its research level's icon, or else its family's picture. A convoy
    draws the convoy, not the unit it carries: "Convoy (Infantry Type 1990)".
    """
    if name.startswith("Convoy ("):
        name = "Convoy"
    library = queries.get_unit_library()
    if name in library:
        icon = queries.get_unit_icon_name(name, library)
        name = icon if icon in table else queries.get_base_unit_name(name, library)
    return name if name in table else None


def classic_symbol_path(name):
    """Return the PNG path in CLASSIC_UNIT_ART_DIR for `name`, without loading Pygame surfaces."""
    global _CLASSIC_SYMBOL_PATHS
    if _CLASSIC_SYMBOL_PATHS is None:
        paths = {}
        if os.path.isdir(CLASSIC_UNIT_ART_DIR):
            for entry in sorted(os.listdir(CLASSIC_UNIT_ART_DIR)):
                if entry.lower().endswith(".png"):
                    paths[os.path.splitext(entry)[0]] = os.path.join(CLASSIC_UNIT_ART_DIR, entry)
        _CLASSIC_SYMBOL_PATHS = paths
    if not name or not _CLASSIC_SYMBOL_PATHS:
        return None
    resolved = _resolve_in(name, _CLASSIC_SYMBOL_PATHS)
    return _CLASSIC_SYMBOL_PATHS.get(resolved)


def _resolved_base_img(name):
    """The unscaled Surface `get_symbol`/`get_native_size` would draw for this
    name, plus its SYMBOLS key, or (None, None) if nothing resolves."""
    resolved = _resolve_name(name)
    if resolved is None:
        return None, None
    return SYMBOLS[resolved], resolved


def get_native_size(name):
    """The unscaled pixel size of whatever `get_symbol` would draw for this
    name, or None if nothing resolves. Lets a caller work out a zoom that fits
    a fixed on-screen box without scaling the image first just to measure it."""
    base_img, _ = _resolved_base_img(name)
    return base_img.get_size() if base_img else None


def get_symbol(name, zoom, color=None, alpha=255, *, fit_size=None):
    """Returns the scaled icon, or None if no loaded symbol matches the name.

    `fit_size` fits the native image into a pixel box, preserving proportions
    and enlarging small images. It replaces zoom and map-specific scale tuning
    for fixed-size UI icons, without scaling an intermediate image first.

    The surface is shared with every other caller asking for the same picture at
    the same size, so treat what comes back as read-only. That is what `alpha` is
    for: setting it afterwards would leave the next caller of that name and size
    holding a see-through icon.
    """
    base_img, base_name = _resolved_base_img(name)
    if base_img is None:
        return None

    if fit_size is None:
        # Custom per-symbol scale overrides, on top of the global 0.5.
        size = _scaled_size(base_img, zoom, SYMBOL_SCALES.get(base_name, 1.0))
    else:
        width, height = base_img.get_size()
        ratio = min(fit_size[0] / width, fit_size[1] / height)
        size = (max(1, round(width * ratio)), max(1, round(height * ratio)))

    # Keyed on the picture itself (identity-hashed, since Surfaces never
    # define __eq__), so names that resolve to the same art share an entry.
    img_key = id(base_img)

    key = (img_key, color, alpha, size)
    scaled = SCALED_SYMBOLS.get(key)
    if scaled is not None:
        return scaled

    # Colorize and cache if a color is requested. Kept separate from the scaled
    # cache: colorizing is the expensive half and is worth keeping across zooms.
    if color:
        color_key = (img_key, color)
        if color_key not in COLORED_SYMBOLS:
            COLORED_SYMBOLS[color_key] = colorize_red_image(base_img, color)
        target_img = COLORED_SYMBOLS[color_key]
    else:
        target_img = base_img

    scaled = pygame.transform.scale(target_img, size)
    if alpha < 255:
        scaled.set_alpha(alpha)

    if len(SCALED_SYMBOLS) >= SCALED_CACHE_LIMIT:
        SCALED_SYMBOLS.clear()
    SCALED_SYMBOLS[key] = scaled
    return scaled


def get_custom_army_symbol(rows, size, color=c.DEFAULT_ARMY_SYMBOL_COLOR):
    """Render a player-drawn army emblem, tinting red pixels with its army RGB."""
    if not isinstance(rows, list) or not isinstance(size, int) or size < 1:
        return None
    color = tuple(color)
    key = (tuple(rows), color, size)
    cached = CUSTOM_ARMY_SYMBOLS.get(key)
    if cached is not None:
        return cached

    grid_size = c.ARMY_CUSTOM_SYMBOL_SIZE
    if len(rows) != grid_size or any(not isinstance(row, str) or len(row) != grid_size
                                     for row in rows):
        return None
    image = pygame.Surface((grid_size, grid_size), pygame.SRCALPHA)
    colors = {c.ARMY_CUSTOM_SYMBOL_RED: color,
              c.ARMY_CUSTOM_SYMBOL_BLACK: (0, 0, 0)}
    for y, row in enumerate(rows):
        for x, pixel in enumerate(row):
            pixel_color = colors.get(pixel)
            if pixel_color is not None:
                image.set_at((x, y), pixel_color)
    rendered = pygame.transform.scale(image, (size, size))
    if len(CUSTOM_ARMY_SYMBOLS) >= SCALED_CACHE_LIMIT:
        CUSTOM_ARMY_SYMBOLS.clear()
    CUSTOM_ARMY_SYMBOLS[key] = rendered
    return rendered


def orient_army_symbol(emblem, rotation=0, flipped=False):
    """Mirror an army emblem across its Y axis, then rotate it for display."""
    if not emblem:
        return emblem
    if flipped:
        emblem = pygame.transform.flip(emblem, True, False)
    if rotation:
        emblem = pygame.transform.rotate(emblem, rotation)
    return emblem


def _scaled_size(img, zoom, custom_scale=1.0):
    """The pixel size this symbol is drawn at, keeping its proportions."""
    orig_w, orig_h = img.get_size()

    # Multiply the global 0.5 scale by our custom scale multiplier
    scale_factor = zoom * 0.5 * custom_scale

    return (max(4, int(orig_w * scale_factor)),
            max(4, int(orig_h * scale_factor)))
