import pygame
import os
import sys
import math
from functools import lru_cache
import data.constants as c

from ui.rendering.font_manager import fonts
from ui.widgets import text_utils, ui_elements

# Scrolling checkerboard drawn behind any screen that has no bg_image_path
# (see Screen.draw_checkerboard_background). The on-disk file is a plain
# red template that defines the brightness ratios for the shared tint.
CHECKERBOARD_TEMPLATE_FILE = "Checkerboard.png"

# Cache the images using a tuple (filename, scale, directory) as the key
_ui_images_cache = {}

_checkerboard_scroll_clock = None


def checkerboard_scroll_offset():
    """Advance the shared checkerboard phase without jumping when speed changes."""
    global _checkerboard_scroll_clock
    ticks = pygame.time.get_ticks()
    speed = c.CHECKERBOARD_SCROLL_SPEED
    if _checkerboard_scroll_clock is None:
        offset = ticks * speed / 1000.0
    else:
        previous_ticks, offset, previous_speed = _checkerboard_scroll_clock
        offset += max(0, ticks - previous_ticks) * previous_speed / 1000.0
    _checkerboard_scroll_clock = (ticks, offset, speed)
    return offset


@lru_cache(maxsize=32)
def scaled_checkerboard_tile(tile, size):
    """Cache checkerboard tiles at the camera's zoom and tilt scale."""
    if size == tile.get_size():
        return tile
    return pygame.transform.scale(tile, size)


@lru_cache(maxsize=4)
def checkerboard_canvas(size):
    """Reuse a padded drawing surface for fractional checkerboard movement."""
    return pygame.Surface((size[0] + 2, size[1] + 2), depth=32)


@lru_cache(maxsize=4)
def _checkerboard_blend_buffers(size):
    width, height = size
    # Explicit RGB storage prevents inheritance of macOS display pixel alpha.
    # Full-opacity interpolation can clear that alpha and hide the next overlay.
    return pygame.Surface((width, height + 1), depth=32), pygame.Surface(size, depth=32)


def draw_checkerboard_region(surface, pattern, rect, source_position, opacity):
    """Blend adjacent pixel positions before applying the layer's opacity."""
    if rect.width <= 0 or rect.height <= 0:
        return
    source_x, source_y = source_position
    x, y = math.floor(source_x), math.floor(source_y)
    fraction_x, fraction_y = source_x - x, source_y - y
    horizontal, blended = _checkerboard_blend_buffers(rect.size)
    pattern.set_alpha(None)
    horizontal.set_alpha(None)
    blended.set_alpha(None)
    try:
        horizontal.blit(pattern, (0, 0), (x, y, rect.width, rect.height + 1))
        if fraction_x:
            pattern.set_alpha(round(255 * fraction_x))
            horizontal.blit(pattern, (0, 0), (x + 1, y, rect.width, rect.height + 1))
        blended.blit(horizontal, (0, 0), (0, 0, rect.width, rect.height))
        if fraction_y:
            horizontal.set_alpha(round(255 * fraction_y))
            blended.blit(horizontal, (0, 0), (0, 1, rect.width, rect.height))
        blended.set_alpha(opacity)
        surface.blit(blended, rect.topleft)
    finally:
        pattern.set_alpha(opacity)


@lru_cache(maxsize=4)
def _checkerboard_glow(size, color):
    glow = pygame.Surface(size)
    soft_color = tuple(channel // 4 for channel in color)
    ui_elements.draw_color_gradient(glow, glow.get_rect(), ((0, 0, 0), soft_color, color), stepped=False)
    return glow


def draw_checkerboard_glow(surface):
    """Brighten the bottom of the checkerboard while keeping its square contrast."""
    width, height = surface.get_size()
    glow_height = max(1, height // 2)
    glow = _checkerboard_glow((width, glow_height), c.CHECKERBOARD_GLOW_COLOR)
    surface.blit(glow, (0, height - glow_height), special_flags=pygame.BLEND_RGB_ADD)

# ==========================================
# UNIFIED UI HELPERS
# ==========================================

def draw_fullscreen_overlay(surface, alpha=180):
    """Draws a semi-transparent black overlay across the entire screen."""
    overlay = pygame.Surface((c.SCREEN_WIDTH, c.SCREEN_HEIGHT), pygame.SRCALPHA)
    overlay.fill((0, 0, 0, alpha))
    surface.blit(overlay, (0, 0))

def draw_modal_box(surface, rect, bg_color=(40, 40, 50), border_color=(100, 150, 255), border_width=2,
                   *, gradient_strength=1.0):
    """Draws a standardized modal background box with a border."""
    ui_elements.draw_pixel_panel(surface, rect, bg_color, border_color,
                                 border_width=border_width, gradient_strength=gradient_strength)

def draw_translucent_panel(surface, rect, rgba, border_color=None, border_width=2, radius=0):
    """A panel with an alpha fill -- the map-layered HUD boxes.

    draw_modal_box takes the same 4-tuple path, but six panels were building the
    SRCALPHA surface by hand because they also wanted a corner radius or no
    border at all. This is that variant, kept separate so neither call site has
    to pass arguments it doesn't use.
    """
    surface.blit(_translucent_panel_surface(rect.size, tuple(rgba), radius), rect.topleft)
    if border_color:
        pygame.draw.rect(surface, border_color, rect, border_width, border_radius=radius)


@lru_cache(maxsize=64)
def _translucent_panel_surface(size, rgba, radius):
    panel_surf = pygame.Surface(size, pygame.SRCALPHA)
    if radius:
        pygame.draw.rect(panel_surf, rgba, panel_surf.get_rect(), border_radius=radius)
    else:
        panel_surf.fill(rgba)
    return panel_surf


# Space kept on each side of a panel title. A longer title wraps onto more lines.
PANEL_TITLE_MARGIN = 16


def draw_panel_frame(surface, rect, title=None, bg=None, border=None, border_width=3,
                     title_dy=None, font_preset="heading2", gradient_strength=1.0):
    """The standard modal panel: filled box, border, and a centred title.

    Every modal screen repeated this same three-step sequence with its own
    slightly different colors and title offset. Defaults come from the shared
    palette so they all land on one look; the arguments stay for the screens
    that genuinely need something else.
    """
    draw_modal_box(surface, rect,
                   bg_color=c.MODAL_BG if bg is None else bg,
                   border_color=c.MODAL_BORDER if border is None else border,
                   border_width=border_width, gradient_strength=gradient_strength)
    if title:
        dy = c.MODAL_TITLE_Y_OFFSET if title_dy is None else title_dy
        font = fonts.get(font_preset)
        lines = text_utils.wrap_text(title, font, rect.width - 2 * PANEL_TITLE_MARGIN)
        rects = [draw_centered_title(surface, line, rect.y + dy + index * font.get_height(), font_preset,
                                     center_x=rect.centerx) for index, line in enumerate(lines)]
        return rects[0].unionall(rects[1:]) if rects else None
    return None


def draw_screen_panel(surface, screen, title):
    """Draws a screen's panel from its panel_rect and PANEL_* and TITLE_* settings.

    ModalScreen and MapOverlayScreen declare the same settings.
    """
    style = screen.PANEL_STYLE
    return draw_panel_frame(surface, screen.panel_rect, title,
                            bg=style["color"] if style else screen.PANEL_BG, border=screen.PANEL_BORDER,
                            border_width=screen.PANEL_BORDER_WIDTH,
                            title_dy=screen.TITLE_Y_OFFSET,
                            font_preset=screen.TITLE_PRESET,
                            gradient_strength=style["gradient_strength"] if style else 1.0)


def set_display_mode(size, flags=0):
    """Create an opaque display surface for the game."""
    if sys.platform == "darwin":
        # The default Metal window surface on macOS has an alpha channel.
        # Most blits set that alpha to zero. Later blits with set_alpha, and
        # copies of the display, then read that zero as transparent: faded
        # icons draw at full strength, and text and bubble corners turn black.
        # The OpenGL window surface has no alpha channel, as on Windows.
        os.environ.setdefault("SDL_FRAMEBUFFER_ACCELERATION", "opengl")
    surface = pygame.display.set_mode(size, flags)
    # If the window surface still has an alpha channel, do not blend onto it.
    # Zero destination alpha can turn text into white rectangles.
    surface.set_alpha(None)
    return surface


def draw_centered_title(surface, text, y_pos, font_preset="heading1", color=(255, 255, 255), shadow=False,
                        center_x=None):
    """Draws title text centered on the screen, or on center_x when given."""
    title_font = fonts.get(font_preset)
    title_surf = title_font.render(text, True, color)
    x_pos = (c.SCREEN_WIDTH // 2 if center_x is None else center_x) - title_surf.get_width() // 2
    if shadow:
        surface.blit(title_font.render(text, True, (0, 0, 0)), (x_pos + 1, y_pos + 1))
    rect = title_surf.get_rect(topleft=(x_pos, y_pos))
    surface.blit(title_surf, rect)
    return rect

# ==========================================
# CACHE & DRAWING
# ==========================================

def get_ui_image(filename, scale=1.0, directory=c.ASSETS_DIR):
    cache_key = (filename, scale, directory)
    
    if cache_key not in _ui_images_cache:
        try:
            # Load the original image (Change .convert() to .convert_alpha())
            img = pygame.image.load(os.path.join(directory, filename)).convert_alpha()
            
            # Apply scaling if the scale multiplier is not exactly 1.0
            if scale != 1.0:
                new_w = max(1, int(img.get_width() * scale))
                new_h = max(1, int(img.get_height() * scale))
                img = pygame.transform.scale(img, (new_w, new_h))
                
            _ui_images_cache[cache_key] = img
            
        except FileNotFoundError:
            print(f"Warning: {directory}/{filename} not found. Using fallback.")
            fallback = pygame.Surface((64, 64))
            fallback.fill((40, 40, 40))
            _ui_images_cache[cache_key] = fallback
            
    return _ui_images_cache[cache_key]


def get_checkerboard_tile():
    """Return the tile for the shared checkerboard color and shading."""
    return _checkerboard_tile(c.CHECKERBOARD_COLOR, c.CHECKERBOARD_GRADIENT_STRENGTH)


@lru_cache(maxsize=64)
def _checkerboard_tile(base_color, gradient_strength):
    template = get_ui_image(CHECKERBOARD_TEMPLATE_FILE, directory=c.BACKGROUNDS_DIR)
    square = template.get_width() // 2

    color_a = template.get_at((square // 2, square // 2))[:3]
    color_b = template.get_at((square + square // 2, square // 2))[:3]
    seam = template.get_at((square, square // 2))[:3]

    def brightness(color):
        return sum(color) / 3.0

    # Scale each color channel equally to retain the hue across both shades and the seams.
    base_brightness = brightness(color_a) or 1.0
    ratio_b = brightness(color_b) / base_brightness
    ratio_seam = brightness(seam) / base_brightness

    def scale(color, ratio):
        return tuple(min(255, max(0, int(ch * ratio))) for ch in color)

    shade_a = tuple(base_color)
    shade_b = scale(base_color, ratio_b)
    shade_seam = scale(base_color, ratio_seam)

    tile_size = square * 2
    tile = pygame.Surface((tile_size, tile_size))
    for row in range(2):
        for col in range(2):
            color = shade_a if (row + col) % 2 == 0 else shade_b
            ui_elements.draw_pixel_panel(
                tile, pygame.Rect(col * square, row * square, square, square),
                color, border_color=None, border_width=0, gradient_strength=gradient_strength,
            )
    pygame.draw.line(tile, shade_seam, (0, square), (tile_size, square))
    pygame.draw.line(tile, shade_seam, (square, 0), (square, tile_size))

    return tile

def draw_top_bar(surface, rect):
    ui_elements.draw_hud_frame(surface, rect)


def draw_ui_bars(map_screen, surface):
    # --- LAYER 4: UI BARS & HUD ---
    draw_top_bar(surface, map_screen.top_bar_rect)
    # The strip under the top bar behind the menu row. It stays with the top
    # bar over Orders and the docked panels.
    if not map_screen.session.selection_mode and map_screen.menu_row_rect is not None:
        ui_elements.draw_hud_frame(surface, map_screen.menu_row_rect)
    draw_map_mode_bars(map_screen, surface)
    if (not map_screen.session.selection_mode and not map_screen.hide_hud
            and map_screen.system_menu_rect is not None):
        from ui.panels import dock
        sys_rect = map_screen.system_menu_rect
        sys_clip = pygame.Rect(sys_rect.x, sys_rect.y, c.SCREEN_WIDTH - sys_rect.x, sys_rect.height)
        dock.draw_slid(surface, sys_rect, dock.frame_offset(map_screen, "system_menu"),
                       lambda target: ui_elements.draw_hud_frame(target, sys_rect), clip_rect=sys_clip)


def draw_map_mode_bars(map_screen, surface):
    """The background of the map-mode box."""
    if not map_screen.session.selection_mode and not map_screen.hide_hud:
        ui_elements.draw_hud_frame(surface, map_screen.map_mode_rect)
