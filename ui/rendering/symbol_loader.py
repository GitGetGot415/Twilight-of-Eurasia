import pygame
import os
import re
from fnmatch import fnmatchcase
import numpy as np
import data.constants as c

from data import queries, research_display
from data.queries import get_base_item_name

CLASSIC_UNIT_ART_DIR = "assets/classic"
COMBAT_BUBBLES_DIR = "assets/combat_bubbles"
# Factory building art, kept out of the flat
# assets/images set since building names/levels multiply fast. Loaded into
# the same SYMBOLS name->Surface map as ASSETS_DIR -- see symbol_loader.load_symbols.
BUILDINGS_DIR = "assets/buildings"


SYMBOLS = {}
COLORED_SYMBOLS = {}

#: What each requested name resolved to: its key in SYMBOLS, or None for "no
#: such icon anywhere".
#:
#: The resolution in _resolve_against tries five fallbacks in turn and two of
#: them walk every loaded symbol building a regex per key. The map asks for
#: one symbol per unit box per frame, so at 178 loaded symbols that was
#: 200,000 re.escape calls a second and 40% of a zoomed-out frame -- the whole
#: of the lag when a player zoomed out with units showing.
RESOLVED_NAMES = {}

#: (image identity, color, alpha, size, grayscale) -> the scaled surface. Shared with every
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

    # Factory building art lives in its own folder (see
    # BUILDINGS_DIR) but still resolves through the same flat name->Surface
    # map as everything above, since _resolve_against only ever looks names
    # up in SYMBOLS -- it has no idea which folder a symbol came from.
    if os.path.exists(BUILDINGS_DIR):
        for file in os.listdir(BUILDINGS_DIR):
            if file.endswith(".png"):
                name = os.path.splitext(file)[0]
                img = pygame.image.load(os.path.join(BUILDINGS_DIR, file)).convert_alpha()
                SYMBOLS[name] = img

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


ROMAN_TO_INT = {roman.casefold(): number for number, roman in c.ROMAN_NUMERALS.items()}


def _normalize_family(name):
    """Converts a unit family name to the filename convention."""
    return re.sub(r"\s+", "_", name.strip()).casefold()


def get_research_scale(name):
    """Return the resolved image's research multiplier from research_display's icon_scales.

    Apply this multiplier after node settings. Keys are image filenames or
    wildcard patterns. Unlisted images use 1.0.
    """
    resolved = _resolve_name(name)
    if resolved is None:
        return 1.0
    filename = resolved + ".png"
    icon_scales = research_display.get_config().get("icon_scales", {})
    if filename in icon_scales:
        return icon_scales[filename]
    for pattern, scale in icon_scales.items():
        if fnmatchcase(filename, pattern):
            return scale
    return 1.0


# --- NEW: NumPy Colorizer ---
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

def _resolve_against(name, table):
    """Which key of `table` (a SYMBOLS-shaped dict) `name` should draw, or
    None if nothing in it applies."""
    # 1. Resolve base name
    base_name = name

    # Convoys/Trucks wrap the carried unit's name in parens (e.g.
    # "Convoy (Infantry Type 1940)"); the wrapper itself is what should be
    # drawn on the map/orders panel, so strip the carried unit off first.
    carrier_match = re.match(r'^(Convoy|Truck) \(.+\)$', name)
    if carrier_match:
        base_name = carrier_match.group(1)

    # --- NEW: RANGE-BASED IMAGE LOOKUP (Lvl X-Y) ---
    if base_name not in table:
        lvl_match = re.search(r'^(.*?)\s+Lvl\s+(\d+)$', name, re.IGNORECASE)
        if lvl_match:
            base_type = lvl_match.group(1)
            target_lvl = int(lvl_match.group(2))

            # Check for range keys (e.g., "Factory Lvl 1-3"). Keep scanning
            # rather than stopping at the first hit so a later-listed
            # matching key overrides an earlier, overlapping one.
            for sym_key in table.keys():
                range_match = re.match(rf'^{re.escape(base_type)}\s+Lvl\s+(\d+)-(\d+)$', sym_key, re.IGNORECASE)
                if range_match:
                    start_lvl, end_lvl = int(range_match.group(1)), int(range_match.group(2))
                    if start_lvl <= target_lvl <= end_lvl:
                        base_name = sym_key

    if base_name not in table:
        # Check if there is a 4-digit year in the name (e.g., "Infantry Type 1860")
        year_match = re.search(r'\b(\d{4})\b', name)
        if year_match:
            year = int(year_match.group(1))

            # Dynamically strip "Type" and the year to extract the generic class ("Infantry")
            base_type = re.sub(r'\s*(?:Type)?\s*\d{4}.*', '', name, flags=re.IGNORECASE).strip()

            range_found = False
            # Look for an image formatted as "BaseType YYYY-YYYY" (e.g. "Infantry 1850-1900").
            # Ranges can overlap; keep scanning rather than stopping at the first
            # hit so a later-listed matching key overrides an earlier one.
            for sym_key in table.keys():
                pattern = rf'^{re.escape(base_type)}\s+(\d{{4}})-(\d{{4}})$'
                range_match = re.match(pattern, sym_key, re.IGNORECASE)

                if range_match:
                    start_year, end_year = int(range_match.group(1)), int(range_match.group(2))
                    # Check if our requested year falls within the bounds of this image file
                    if start_year <= year <= end_year:
                        base_name = sym_key
                        range_found = True

            # If no specific era image matched, fallback to generic base type (e.g., "Infantry")
            if not range_found and base_type in table:
                base_name = base_type

    # Original fallback for Roman Numerals (Tanks & Navy)
    if base_name not in table:
        base_name = re.sub(r'\s+[IVXLCDM]+$', '', name, flags=re.IGNORECASE).strip()

    # Fallback for Lvl # (Research, Buildings, etc.)
    if base_name not in table:
        base_name = re.sub(r'\s+Lvl\s+\d+$', '', name, flags=re.IGNORECASE).strip()

    if base_name not in table:
        return None

    return base_name


def _resolve_classic_era(name, table=None):
    """Select classic era artwork from the unit's equipment year."""
    if table is None:
        table = SYMBOLS
    family, year = _unit_art_request(name)
    if year is None or year < 1000:
        return None
    resolved = None
    for key in table:
        match = re.fullmatch(r"(.+?) (\d{4})(?:-(\d{4})|(\+))", key)
        if match and _normalize_family(match.group(1)) == family:
            start = int(match.group(2))
            end = int(match.group(3)) if match.group(3) else float("inf")
            if start <= year <= end:
                resolved = key
    return resolved


def _unit_art_request(name):
    """Returns ``(normalized_family, level)`` for a game unit name.

    Calendar-year families use their four-digit suffix as the level; all
    other tiered families use Roman numerals. Bare families have a None level
    and therefore only match a bare ``family.png`` baseline.
    """
    library = queries.get_unit_library()
    if name in library:
        metadata = queries.get_unit_metadata(name, library)
        family = metadata.get("settings_family", metadata["family"])
        if metadata.get("tier_kind") == "roman":
            return _normalize_family(family), ROMAN_TO_INT[metadata["tier_label"].casefold()]
        return _normalize_family(family), metadata["tier_order"] or None
    # Synthetic art keys and metadata-free assets retain the filename adapter.
    year_match = re.fullmatch(r"(.+?) Type (\d{4})", name, re.IGNORECASE)
    if year_match:
        return _normalize_family(year_match.group(1)), int(year_match.group(2))

    roman_match = re.fullmatch(r"(.+?) ([IVXLCDM]+)", name, re.IGNORECASE)
    if roman_match:
        level = ROMAN_TO_INT.get(roman_match.group(2).casefold())
        if level is not None:
            return _normalize_family(roman_match.group(1)), level

    # Permit the direct synthetic key used by discovered infantry files too.
    direct_year_match = re.fullmatch(r"(.+?) (\d{4})", name, re.IGNORECASE)
    if direct_year_match:
        return _normalize_family(direct_year_match.group(1)), int(direct_year_match.group(2))

    return _normalize_family(name), None


def _resolve_name(name):
    """Which SYMBOLS key `name` should draw, or None if nothing matches.

    The same answer every time for a given set of loaded symbols, which is
    the only reason it is safe to memoise -- see RESOLVED_NAMES for why it is
    worth memoising.
    """
    if name not in RESOLVED_NAMES:
        RESOLVED_NAMES[name] = _classic_resolve(name, SYMBOLS)
    return RESOLVED_NAMES[name]


_CLASSIC_SYMBOL_PATHS = None


def _classic_resolve(name, table):
    """Resolve `name` against classic art `table`, honoring tech level_icons."""
    unit_library = queries.get_unit_library()
    classic_name = queries.get_unit_icon_name(name, unit_library) if name in unit_library else name
    resolved = _resolve_classic_era(classic_name, table)
    if resolved is None:
        resolved = _resolve_against(classic_name, table)
    if resolved is None and name in unit_library:
        family = get_base_item_name(name, unit_library)
        resolved = family if family in table else None
    return resolved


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
    resolved = _classic_resolve(name, _CLASSIC_SYMBOL_PATHS)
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


def get_symbol(name, zoom, color=None, alpha=255, *, fit_size=None, grayscale=False):
    """Returns the scaled icon, or None if no loaded symbol matches the name.

    `fit_size` fits the native image into a pixel box, preserving proportions
    and enlarging small images. It replaces zoom and map-specific scale tuning
    for fixed-size UI icons, without scaling an intermediate image first.

    `grayscale` returns a cached gray version without changing the source image.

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
        size = _scaled_size(base_img, zoom, research_display.symbol_scale(base_name))
    else:
        width, height = base_img.get_size()
        ratio = min(fit_size[0] / width, fit_size[1] / height)
        size = (max(1, round(width * ratio)), max(1, round(height * ratio)))

    # Keyed on the picture itself (identity-hashed, since Surfaces never
    # define __eq__), so names that resolve to the same art share an entry.
    img_key = id(base_img)

    key = (img_key, color, alpha, size, grayscale)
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
    if grayscale:
        gray = pygame.transform.grayscale(scaled)
        # On Apple Silicon, pygame-ce 2.5.7 grayscale writes the gray value
        # into the alpha of every second pixel. Keep the source alpha.
        pygame.surfarray.pixels_alpha(gray)[...] = pygame.surfarray.array_alpha(scaled)
        scaled = gray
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
