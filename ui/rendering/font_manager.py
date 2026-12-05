import pygame
import data.constants as c


class FontManager:
    def __init__(self):
        self.font_path = c.FONT_PATH_DEFAULT
        self.cache = {}

        # Standard text presets.
        self.presets = {
            "tiny": {"size": 14, "bold": False},
            "small": {"size": 16, "bold": False},
            "normal": {"size": 18, "bold": False},
            "button": {"size": 24, "bold": False},
            "button_small": {"size": 18, "bold": False},
            "research_year": {"size": 28, "bold": False},
            "heading2": {"size": 28, "bold": False},
            "heading1": {"size": 32, "bold": False},
            "title": {"size": 40, "bold": False},
            "country_name_display": {"size": 100, "bold": False},
            "date_bar": {"size": 20, "bold": False},
            "resource_hud": {"size": 18, "bold": False},
        }

    def init_fonts(self, font_path=None):
        """
        Call this once in main.py after pygame.init().
        Pass a path like "assets/fonts/myfont.ttf" to use a custom font.
        """
        self.font_path = font_path or c.FONT_PATH_DEFAULT
        self.cache.clear()

    def _open(self, path, size, bold):
        """Loads a font file, or the system font without a path."""
        if path:
            try:
                font = pygame.font.Font(path, size)
                if bold:
                    font.set_bold(True)
                return font
            except Exception as e:
                print(f"Failed to load custom font ({e}). Falling back to SysFont.")
        return pygame.font.SysFont("Arial", size, bold=bold)

    def get(self, preset_name):
        """Retrieves a cached font based on the preset name."""
        if preset_name not in self.presets:
            print(f"Warning: Font preset '{preset_name}' not found. Defaulting to 'normal'.")
            preset_name = "normal"

        if preset_name not in self.cache:
            settings = self.presets[preset_name]
            size = settings["size"]
            bold = settings.get("bold", False)
            self.cache[preset_name] = self._open(self.font_path, size, bold)

        return self.cache[preset_name]

    def get_size(self, size, bold=False):
        """Retrieves a cached font at an explicit point size."""
        size = int(size)
        cache_key = ("explicit", size, bool(bold))
        if cache_key not in self.cache:
            self.cache[cache_key] = self._open(self.font_path, size, bold)
        return self.cache[cache_key]


# Create a global instance that other files can import
fonts = FontManager()
