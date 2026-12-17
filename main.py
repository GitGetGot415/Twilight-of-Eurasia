# /// script
# dependencies = [
#   "numpy",
# ]
# ///
# The block above tells the web build (pygbag, build_web.py) to load numpy
# before the game starts. Desktop Python ignores it.

import random

import gc
import os
import sys

KEY_REPEAT_DELAY = 400
KEY_REPEAT_INTERVAL = 40
# Frames per second at most while a day runs on its background thread: fewer
# frames leave it more of the interpreter, so the day finishes sooner.
DAY_RUNNING_FPS = 30
TARGET_FPS = 60
# How often (seconds) a thread hands the interpreter lock over. Often while the
# hours run, so the map draws smoothly; Python's default while a day's thread
# runs, so the day finishes sooner.
SWITCH_INTERVAL = 0.0005
DAY_SWITCH_INTERVAL = 0.005


def _relaunch_with_project_venv():
    """Run source launches with this checkout's dependency-complete venv.

    macOS commonly opens a ``.py`` file with the framework ``python3`` rather
    than VS Code's selected project interpreter, which may lack the game's
    dependencies.  Re-exec before importing project modules so opening or
    running main.py directly behaves the same as ``venv/bin/python main.py``.
    Frozen desktop builds have no source-tree venv and are left alone.
    """
    if getattr(sys, "frozen", False) or os.environ.get("TWILIGHT_VENV_REEXEC"):
        return

    project_root = os.path.dirname(os.path.abspath(__file__))
    venv_python = os.path.join(
        project_root,
        "venv",
        "Scripts" if os.name == "nt" else "bin",
        "python.exe" if os.name == "nt" else "python",
    )
    if not os.path.isfile(venv_python):
        return
    if os.path.normcase(os.path.abspath(sys.executable)) == os.path.normcase(venv_python):
        return

    environment = os.environ.copy()
    environment["TWILIGHT_VENV_REEXEC"] = "1"
    os.execve(venv_python, [venv_python, os.path.abspath(__file__), *sys.argv[1:]], environment)


if __name__ == "__main__":
    _relaunch_with_project_venv()

def _import_project_modules():
    """Import every project module after the working directory is the game folder.

    Controller's methods look these names up in this module's globals only when
    they're called, after this has run.
    """
    global platform, pygame
    global dispatch_global_keys, synthesize_keybind_mouse_events, keyboard_input_is_captured, fonts, ui_elements, ui_bars, c, queries
    global LiveMapScreen
    global music_playback, sound_effects
    global LoadGame, Map, Menu, Settings, Credits, MusicPlayer, Keybinds, MouseSettings
    global OrdersScreen, settings_io, symbol_loader, modal_stack, screen_runner
    global ResearchScreen, FocusTreeScreen, PoliticsScreen, DiplomacyScreen, ConstructionScreen, ProductionScreen, DeploymentScreen, DecisionsScreen
    global CountrySelectScreen
    global FactionTerritoriesScreen, PuppetsScreen, PuppetReleaseScreen
    global ConsoleWindow, console_commands
    global diplomatic_popups
    global IS_WEB

    # A frozen build keeps its assets next to the executable, or in a macOS app's Resources folder.
    if getattr(sys, 'frozen', False):
        game_dir = os.path.dirname(sys.executable)
        if sys.platform == 'darwin':
            game_dir = os.path.join(game_dir, '..', 'Resources')
        os.chdir(game_dir)

    import platform
    import pygame

    # Tell Python 3.8+ to trust the current folder for DLLs
    if os.name == 'nt':
        os.add_dll_directory(os.path.dirname(os.path.abspath(__file__)))

    from ui.navigation.screen import (LiveMapScreen, dispatch_global_keys, synthesize_keybind_mouse_events,
                           keyboard_input_is_captured)
    from ui.rendering.font_manager import fonts
    from ui.widgets import ui_elements
    from ui import sound_effects
    from ui import music_playback
    from ui.bars import ui_bars
    import data.constants as c
    from data import queries
    from screens.menus.load_game import LoadGame
    from screens.game.map import Map
    from screens.menus.menu import Menu
    from screens.menus.settings import Settings
    from screens.menus.credits import Credits
    from screens.menus.music_player import MusicPlayer
    from screens.menus.keybinds import Keybinds
    from screens.menus.mouse_settings import MouseSettings
    from screens.game.orders import OrdersScreen
    from data import settings_io
    from ui.rendering import symbol_loader
    from ui.navigation import modal_stack, screen_runner
    from screens.game.research import ResearchScreen
    from screens.game.focus_tree import FocusTreeScreen
    from screens.game.politics import PoliticsScreen
    from screens.game.diplomacy import DiplomacyScreen
    from screens.game.construction import ConstructionScreen
    from screens.game.decisions import DecisionsScreen
    from screens.setup.country_select import CountrySelectScreen
    from screens.game.production import ProductionScreen
    from screens.game.deployment import DeploymentScreen
    from screens.game.faction_territories import FactionTerritoriesScreen
    from screens.game.puppets import PuppetsScreen
    from screens.game.puppet_release import PuppetReleaseScreen
    from screens.game import console_commands
    from ui.panels.console import ConsoleWindow
    from ui.panels import diplomatic_popups
    from data.platform import IS_WEB

    pygame.display.set_caption(c.GAME_TITLE)


class Controller:
    soloud = None
    # The playback object for the current track: see ui/music_playback.py.
    music = None
    # Whether the map showed a superevent last frame: one appearing switches the song.
    _superevent_shown = False
    # Music starts after the first frame is drawn.
    _startup_music_pending = True
    # In a browser, whether the first click or key press has started the mixer.
    _web_audio_started = False
    last_toggle_time = None
    is_fullscreen = False

    def __init__(self):
        sound_effects.load_sound_volumes()
        pygame.init()
        if IS_WEB:
            # A browser starts sound only after the player clicks or types:
            # the mixer starts then (frame), not here.
            pygame.mixer.quit()
        pygame.key.set_repeat(KEY_REPEAT_DELAY, KEY_REPEAT_INTERVAL)

        self.clock = pygame.time.Clock()
        self.fps_font = pygame.font.Font(c.FONT_PATH_DEFAULT, 24)

        # --- OS COMPATIBILITY CHECK ---
        system = platform.system()
        arch = platform.machine().lower()

        # Determine if the current machine can safely run our provided binaries
        soloud_compatible = False
        if system == "Windows" and arch in ["x86_64", "amd64"]:
            soloud_compatible = True # Windows can use the x64 .dll
        elif system == "Darwin" and arch in ["x86_64", "amd64"]:
            soloud_compatible = True # Intel Macs can use the x64 .dylib
        elif system == "Linux" and arch in ["x86_64", "amd64"]:
            soloud_compatible = True # Linux usually uses the x64 .so

        # If the user requested SoLoud, but their hardware isn't compatible (like an M1 Mac),
        # gracefully override their setting and force Pygame Mixer.
        if c.USE_SOLOUD and not soloud_compatible:
            print(f"Notice: SoLoud is not compatible with {system} ({arch}). Auto-switching to Pygame Mixer.")
            c.USE_SOLOUD = False

        # --- HYBRID AUDIO ENGINE INITIALIZATION ---
        if c.USE_SOLOUD:
            try:
                from soloud import Soloud, Wav, WavStream
                self.soloud = Soloud()
                self.soloud.init()
                self.music_stream = WavStream()
                sound_effects.soloud_engine = self.soloud

                try:
                    sound_effects.click_sound = Wav()
                    sound_effects.click_sound.load(c.SOUND_CLICK_PATH)
                    sound_effects.slider_sound = Wav()
                    sound_effects.slider_sound.load(c.SOUND_SLIDER_PATH)
                    sound_effects.load_music_ui_sounds(Wav, soloud=True)
                except Exception:
                    print("Warning: Sound files not found in assets folder")

            except Exception as e:
                print(f"Failed to load SoLoud DLL: {e}. Auto-switching to Pygame Mixer.")
                c.USE_SOLOUD = False # Fallback triggered!

        # If SoLoud is disabled, or if it failed the try/except block above, boot Pygame.
        if not c.USE_SOLOUD and not IS_WEB:
            pygame.mixer.init()
            sound_effects.load_pygame_ui_sounds()

        # Initialize fonts
        font_path = c.FONT_PATH_DEFAULT
        fonts.init_fonts(font_path)
        self.console = ConsoleWindow()

        self.screen = ui_bars.set_display_mode((c.SCREEN_WIDTH, c.SCREEN_HEIGHT))

        # 0. Load symbols
        try:
            icon = pygame.image.load('assets/icon/icon.png')
            pygame.display.set_icon(icon)
        except FileNotFoundError:
            print("Icon not found")

        symbol_loader.load_symbols()

        ui_elements.UI_ICONS = {
            # Map controls fit these native-size sources to their button bounds.
            "naval": symbol_loader.get_symbol("Naval", 2),
            "land": symbol_loader.get_symbol("Land", 2),
            "unit": symbol_loader.get_symbol("Infantry", 2),
            "industry": symbol_loader.get_symbol("Civillian Factory", 2),
            "production": symbol_loader.get_symbol("Military Factory", 2),
            "dockyard": symbol_loader.get_symbol("Dockyard", 2),
            "deployment": symbol_loader.get_symbol("General Recruitment", 1),
            "terrain": symbol_loader.get_symbol("Mountains", 1.5),
            "political": symbol_loader.get_symbol("Flag", 1.5),
            "relations": symbol_loader.get_symbol("Heart", 2),
            "research": symbol_loader.get_symbol("Research", 2.5),
            "core": symbol_loader.get_symbol("Star", 2),
            "state": symbol_loader.get_symbol("Map Editor", 1),
            "focus": symbol_loader.get_symbol("Target", 1.5),
            "decisions": symbol_loader.get_symbol("Mail", 2),
            "warning": symbol_loader.get_symbol("Warning", 1),
            "faction": symbol_loader.get_symbol("Faction", 2),
            "names": symbol_loader.get_symbol("Text", 0.5),
        }

        self.apply_settings(*settings_io.load_settings())

        # Apply volume to global sounds on boot.
        sound_effects.global_sfx_volume = self.sfx_volume
        sound_effects.global_sfx_pitch = self.sfx_pitch

        self.all_albums = {}
        self.playlist = []
        self.now_playing = "None"
        self._failed_music_tracks = set()
        # Each album's volumes.json sets these per track, in the same format as assets/sounds/volumes.json.
        self.track_start_times = {}
        self.track_volumes = {}
        # Screens can lower music for a moment. Never saved.
        self.music_volume_scale = 1.0

        # Playback starts after the first frame is drawn, in run().
        self.load_music_data()

        self.states = {
            "MENU": Menu(),
            "LOAD_GAME": LoadGame(),
            "SETTINGS": Settings(self),
            "KEYBINDS": Keybinds(self),
            "MOUSE_SETTINGS": MouseSettings(self),
            "CREDITS": Credits(),
            "MUSIC_PLAYER": MusicPlayer(self),
            "MAP": None,
            "PRODUCTION": ProductionScreen(),
            "DEPLOYMENT": DeploymentScreen(),
            "ORDERS": OrdersScreen(),
            "RESEARCH": ResearchScreen(),
            "FOCUS_TREE": FocusTreeScreen(),
            "POLITICS": PoliticsScreen(),
            "DIPLOMACY": DiplomacyScreen(),
            "DECISIONS": DecisionsScreen(),
            "CONSTRUCTION": ConstructionScreen(),
            "COUNTRY_SELECT": CountrySelectScreen(),
            "PUPPETS": PuppetsScreen(),
            "PUPPET_RELEASE": PuppetReleaseScreen(),
            "FACTION_TERRITORIES": FactionTerritoriesScreen(),
        }
        self.active_state = self.states["MENU"]

    def apply_settings(self, keybinds, settings):
        self.keybinds = keybinds
        for name, value in settings.items():
            setattr(self, name, value)
        c.apply_runtime_settings(settings)

    def reset_settings(self):
        music = self.music
        if music is not None:
            source_position = music.source_position()
            if source_position is None:
                source_position = music_playback.source_seconds_from_timeline(
                    getattr(self, "_frozen_time", 0.0), music.speed, self.music_pitch_timeline)

        self.apply_settings(settings_io.default_keybinds(), settings_io.settings_defaults())
        ui_bars.checkerboard_scroll_offset()
        sound_effects.set_sfx_volume(self.sfx_volume)
        sound_effects.set_sfx_pitch(self.sfx_pitch)
        self.sync_music_preferences()
        if music is not None:
            music.set_volume(self.track_volume(self.now_playing))
            music.set_speed(0.5 + self.music_pitch)
            self._frozen_time = music_playback.timeline_seconds_from_source(
                source_position, music.speed, self.music_pitch_timeline)
        if self.is_fullscreen:
            self.set_fullscreen(False)

        settings_io.save_settings(self)
        for name in ("KEYBINDS", "MOUSE_SETTINGS", "MUSIC_PLAYER"):
            self.states[name].refresh_ui()

    def release_map(self):
        """Free the active campaign when leaving it or replacing it.

        A map's surfaces take hundreds of megabytes. The map's reference cycles
        keep that memory until the cyclic garbage collector runs, and screens
        layered on the map keep their own reference. Without this, the old map
        and the new map's first frame are in memory together.
        """
        old_map = self.states["MAP"]
        if old_map is None:
            return
        self.states["MAP"] = None
        for screen in self.states.values():
            if screen is not None and screen.map_screen is old_map:
                screen.map_screen = None
        del old_map
        gc.collect()

    def flip_state(self):
        """Switch to the screen that the active screen asked for."""
        previous_state = self.active_state
        next_state_name = previous_state.next_state
        if next_state_name == "MAP":
            steps = previous_state.prepare_map_steps(self)
            if steps is not None:
                previous_state.done = False
                # Map loaders open only from menus and lobbies, never over a live map.
                self.release_map()

                def loaded(success):
                    if success:
                        next_state = self.states["MAP"]
                        next_state.on_enter(self, previous_state)
                        self.active_state = next_state

                screen_runner.run_loading(steps, "Loading Map...", on_done=loaded)
                return
        if next_state_name == "MAP" and not previous_state.prepare_map(self):
            return
        next_state = self.states[next_state_name]
        returning_from_music = previous_state is self.states["MUSIC_PLAYER"] and isinstance(next_state, LiveMapScreen)
        if not returning_from_music:
            next_state.on_enter(self, previous_state)
        previous_state.done = False
        self.active_state = next_state
        if next_state_name == "MENU":
            del previous_state
            self.release_map()

    def load_music_data(self):
        """Read albums, cover paths, track metadata, and playlist preferences."""
        synced_albums = {}
        album_cover_paths = {}
        self.track_start_times = {}
        self.track_volumes = {}

        os.makedirs(c.MUSIC_DIR, exist_ok=True)
        for album in os.listdir(c.MUSIC_DIR):
            album_dir = os.path.join(c.MUSIC_DIR, album)
            if not os.path.isdir(album_dir):
                continue
            tracks = synced_albums[album] = []
            covers = album_cover_paths[album] = []
            try:
                volumes, offsets = sound_effects.read_volumes_file(os.path.join(album_dir, "volumes.json"))
            except ValueError as error:
                # One album's invalid file must not stop the other albums from loading.
                print(error)
                volumes, offsets = {}, {}
            volume_keys_by_stem = {os.path.splitext(name)[0]: name for name in volumes}

            with os.scandir(album_dir) as entries:
                for entry in entries:
                    if not entry.is_file():
                        continue
                    stem, extension = os.path.splitext(entry.name)
                    if extension.lower() in queries.IMAGE_EXTENSIONS:
                        covers.append(entry.path)
                    elif extension.lower() in c.MUSIC_AUDIO_EXTENSIONS:
                        track_path = entry.path.replace("\\", "/")
                        tracks.append(track_path)
                        key = entry.name if entry.name in volumes else volume_keys_by_stem.get(stem)
                        if key is not None:
                            self.track_volumes[track_path] = volumes[key]
                            self.track_start_times[track_path] = offsets[key]

        self.all_albums = synced_albums
        self.album_cover_paths = album_cover_paths
        self.sync_music_preferences()

    def sync_music_preferences(self):
        # Clean up any active albums that were deleted from the disk
        self.active_albums = [a for a in self.active_albums if a in self.all_albums]
        self.build_playlist()

        # Shuffle exclusions (settings: shuffle_disabled_tracks) are independent
        # of album membership. Keep entries for a temporarily absent custom track
        # so it stays excluded if the player puts that album back later. They
        # only affect automatic random play; manual selection remains available
        # for every playlist track.

        # Drop the pinned boot-up track if its file has since been deleted or
        # renamed. Independent of active_albums, since it's meant to play at
        # boot regardless of which albums are toggled on.
        if not any(self.starting_song in tracks for tracks in self.all_albums.values()):
            self.starting_song = ""

    def is_shuffle_disabled(self, track_path):
        return track_path.replace("\\", "/") in self.shuffle_disabled_tracks

    def toggle_shuffle_disabled_track(self, track_path):
        """Exclude/include one track in automatic random selection."""
        track_path = track_path.replace("\\", "/")
        if track_path in self.shuffle_disabled_tracks:
            self.shuffle_disabled_tracks.remove(track_path)
        else:
            self.shuffle_disabled_tracks.append(track_path)
        self.shuffle_disabled_tracks.sort()
        settings_io.save_settings(self)

    def play_startup_song(self):
        """Plays the pinned starting song if one is set, else falls back to random."""
        if self.starting_song:
            self.play_specific_song(self.starting_song)
        else:
            self.play_random_song()

    def build_playlist(self):
        self.playlist = []
        for album in self.active_albums:
            if album in self.all_albums:
                self.playlist.extend(self.all_albums[album])

    def play_random_song(self):
        available_tracks = [
            track for track in self.playlist
            if (track not in self._failed_music_tracks
                and not self.is_shuffle_disabled(track))
        ]
        if not available_tracks:
            self.now_playing = "None"
            if self.music is not None:
                self.music.stop()
                self.music = None
            return


        # Check if we have more than one song and if the current song is in the playlist
        if len(available_tracks) > 1 and self.now_playing in available_tracks:
            # Create a temporary list of all songs EXCEPT the one that just played
            other_tracks = [track for track in available_tracks if track != self.now_playing]
            track = random.choice(other_tracks)
        else:
            # Fallback for playlists with only 1 song, or if nothing is playing yet
            track = random.choice(available_tracks)

        self.play_specific_song(track)

    def track_volume(self, track_path):
        """The music volume setting times the track's volumes.json multiplier and the screen's volume scale."""
        return self.music_volume * self.track_volumes.get(track_path, 1.0) * self.music_volume_scale

    def play_specific_song(self, track_path):
        try:
            # The album's volumes.json offset, or the start of the track.
            start_time = self.track_start_times.get(track_path, 0.0)
            volume = self.track_volume(track_path)

            speed = 0.5 + self.music_pitch
            # A track that fails to start leaves the stopped playback here. It
            # reports that it finished, so run() moves on to another song.
            if self.music is not None:
                self.music.stop()
            if c.USE_SOLOUD:
                self.music = music_playback.SoLoudPlayback(
                    self.soloud, self.music_stream, track_path,
                    start_time, volume, speed)
            else:
                self.music = music_playback.PygamePlayback(
                    track_path, start_time, volume)

            self.now_playing = track_path
        except Exception as e:
            print(f"Error playing track {track_path}: {e}")
            self._failed_music_tracks.add(track_path)
            self.music = None
            self.play_random_song()

    def _shutdown_audio(self):
        # Desktop audio backends can block while synchronously stopping
        # their audio thread, so skip teardown that can deadlock and exit directly.
        os._exit(0)

    def toggle_fullscreen(self):
        current_time = pygame.time.get_ticks()
        # Debounce: prevent toggling if less than 500ms has elapsed since the last toggle finished
        if self.last_toggle_time is not None and current_time - self.last_toggle_time < 500:
            return

        self.set_fullscreen(not self.is_fullscreen)

    def set_fullscreen(self, enabled):
        if enabled:
            try:
                self.screen = ui_bars.set_display_mode((c.SCREEN_WIDTH, c.SCREEN_HEIGHT), pygame.FULLSCREEN)
            except pygame.error:
                info = pygame.display.Info()
                self.screen = ui_bars.set_display_mode((info.current_w, info.current_h), pygame.NOFRAME)
        else:
            self.screen = ui_bars.set_display_mode((c.SCREEN_WIDTH, c.SCREEN_HEIGHT))
        self.is_fullscreen = enabled

        # Update toggle time AFTER transition, so cooldown starts when screen is ready
        self.last_toggle_time = pygame.time.get_ticks()
        # Clear any accumulated KEYDOWN events (like F11 being held) that queued up while display was resetting
        pygame.event.clear(pygame.KEYDOWN)

    @staticmethod
    def _camera_view(map_screen):
        if map_screen is None:
            return None
        camera = map_screen.camera
        return camera.zoom, camera.pos.x, camera.pos.y

    def _day_frame_unchanged(self, map_screen, events, camera):
        """While a day runs on its thread the clock stands still, so a frame on
        the map with no input and no camera motion would show the same picture.
        It is not drawn, and the day's thread gets that time instead."""
        return (map_screen is not None and map_screen.session.day_running and not events
                and (self.active_state is map_screen or isinstance(self.active_state, LiveMapScreen))
                and self._camera_view(map_screen) == camera)

    def run(self):
        """The desktop loop: frames until the game closes."""
        while self.frame():
            pass

    def frame(self):
        """One frame of the game. Returns False once the game closes."""
        # --- THE MAGIC CPU FIX ---
        map_screen = self.states["MAP"]
        day_running = map_screen is not None and map_screen.session.day_running
        sys.setswitchinterval(DAY_SWITCH_INTERVAL if day_running else SWITCH_INTERVAL)
        self.clock.tick(DAY_RUNNING_FPS if day_running else TARGET_FPS)

        # A superevent appearing on the map switches to another song, from its start.
        shown = map_screen is not None and diplomatic_popups.superevent_open(map_screen)
        if shown and not self._superevent_shown:
            self.play_random_song()
            if self.active_state == self.states.get("MUSIC_PLAYER"):
                self.states["MUSIC_PLAYER"].refresh_ui()
        self._superevent_shown = shown

        # --- SONG END CHECK ---
        music = self.music
        if music is not None:
            music.update()
            if music.error is not None:
                failed_track = self.now_playing
                music.stop()
                self.music = None
                self._failed_music_tracks.add(failed_track)
                print(f"Music playback failed: {music.error}")
                self.play_random_song()
                if self.active_state == self.states.get("MUSIC_PLAYER"):
                    self.states["MUSIC_PLAYER"].refresh_ui()
            elif music.finished:
                self.play_random_song()
                if self.active_state == self.states.get("MUSIC_PLAYER"):
                    self.states["MUSIC_PLAYER"].refresh_ui()

        events = received = pygame.event.get()

        if IS_WEB and not self._web_audio_started and any(
                event.type in (pygame.MOUSEBUTTONDOWN, pygame.KEYDOWN, pygame.FINGERDOWN) for event in events):
            self._web_audio_started = True
            pygame.mixer.init()
            sound_effects.load_pygame_ui_sounds()

        for event in events:
            if event.type == pygame.QUIT:
                self._shutdown_audio()
                return False

        # MODAL STACK: dialogs/prompts/sub-screens (ui/navigation/modal_stack.py) take over
        # events/update/draw from active_state while any are open, instead of
        # running their own nested blocking loop (see modal_stack.py's docstring
        # for why).
        top_modal = modal_stack.active()

        # FULLSCREEN toggles the display itself, not an action routed to
        # whichever screen currently owns events, so unlike
        # BACK/ORDERS/PRODUCTION/CLEAR_ORDERS
        # below it has to work even while a modal (dialog, sub-screen) is on
        # top -- gated on *that* screen's listening_for, same as modal_stack.push
        # resolves the real screen out of a _ScreenModal wrapper.
        listening_screen = self.active_state if top_modal is None else getattr(top_modal, "screen", top_modal)
        # The console sits over everything, so it takes its events first.
        events = self.console.handle_events(events, typing_elsewhere=keyboard_input_is_captured(listening_screen))
        if self.console.pending and (map_screen is None
                                     or not (map_screen.session.world_busy or map_screen.session.is_saving)):
            self.console.run_pending(
                lambda text: console_commands.execute(self.active_state, map_screen, text))
        # While the pointer is over the console, the screens beneath see it
        # off-screen, so nothing behind the console shows hover.
        with self.console.mouse_hidden():
            events = synthesize_keybind_mouse_events(
                events, self.keybinds,
                allow_keydown=not keyboard_input_is_captured(listening_screen),
                reserved_keys=getattr(listening_screen, "reserved_keys", ()))
            for event in events:
                if (event.type == pygame.KEYDOWN and not getattr(listening_screen, "listening_for", None)
                        and event.key not in getattr(listening_screen, "reserved_keys", ())
                        and event.key == self.keybinds.get("FULLSCREEN", pygame.K_F11)):
                    sound_effects.play_ui_sound("click")
                    self.toggle_fullscreen()

            if top_modal is None:
                # GLOBAL KEYBOARD HANDLING
                for event in events:
                    if (event.type == pygame.KEYDOWN and not getattr(self.active_state, "listening_for", None)
                            and not getattr(self.active_state, "dispatches_global_keys", False)):
                        dispatch_global_keys(self.active_state, event)

                self.active_state.handle_events(events)
            else:
                top_modal.handle_events(events)

            # Re-check: handle_events above may have just pushed or popped a modal
            # (e.g. a button click opened a confirm dialog). Whatever is on top now
            # is what gets updated/drawn this frame, matching how the old blocking
            # dialogs took over instantly, within the same call, with no extra frame
            # of the screen underneath rendering first.
            top_modal = modal_stack.active()

            # Same idea for an ordinary state switch: a button clicked just above
            # (change_state/exit_screen/go_to) may have already marked active_state
            # done. Flip now, in the same frame, so the screen being left never
            # draws once more with post-click state (a newly selected province, a
            # changed view mode) before the screen it is switching to appears.
            if top_modal is None and self.active_state.done:
                self.flip_state()
                top_modal = modal_stack.active()

            unchanged = False
            if top_modal is not None:
                top_modal.update()
                top_modal.draw(self.screen)
            else:
                camera = self._camera_view(map_screen)
                self.active_state.update()
                unchanged = self._day_frame_unchanged(map_screen, received, camera)
                if not unchanged:
                    self.active_state.draw(self.screen)

                if self.active_state.done:
                    self.flip_state()
                    unchanged = False

        if unchanged:
            return True

        if self.show_fps:
            fps_surface = self.fps_font.render(f"FPS: {int(self.clock.get_fps())}", True, (255, 255, 255))
            self.screen.blit(fps_surface, fps_surface.get_rect(topright=(c.SCREEN_WIDTH - 10, 10)))

        self.console.draw(self.screen)
        pygame.display.flip()
        if self._startup_music_pending:
            self._startup_music_pending = False
            if self.now_playing == "None":
                self.play_startup_song()
        return True


def _run_game():
    """Start the game and run it on the desktop."""
    _start_game().run()


async def _run_web_game():
    """Start the game and run it in a browser (build_web.py). pygbag needs the
    loop to give control back to the browser after every frame."""
    import asyncio
    import traceback
    try:
        # The saves and settings stored in the browser, before anything reads them.
        from data.platform import restore_persisted
        await restore_persisted()
        game = _start_game()
        while game.frame():
            await asyncio.sleep(0)
    except Exception:
        # The browser shows this in its console (F12).
        traceback.print_exc()


def _start_game():
    # The real-time clock runs each day on a background thread
    # (map_logic/system32/clock.py). The main loop sets how often the
    # interpreter lock is handed over (SWITCH_INTERVAL).
    _import_project_modules()
    from screens.game import map_launch

    game = Controller()
    requested_scenario = None
    if sys.argv[1:2] == ["--play"]:
        if len(sys.argv) != 3:
            raise SystemExit("Usage: python main.py --play SCENARIO_FOLDER")
        requested_scenario = sys.argv[2]

    def open_menu(prepared):
        menu = game.states["MENU"]
        menu.prepared_scenario = prepared
        gc.collect()
        if requested_scenario is not None:
            menu.start_scenario(requested_scenario)

    screen_runner.run_loading(map_launch.prepare_scenario_steps(c.SCENARIO_PATH), on_done=open_menu)
    return game


def _write_crash_log(crash_log_path=None):
    """Writes a crash report and tells the player where it is.

    Reports normally go to ``~/Twilight_of_Eurasia_crash.log``.  ``crash_log_path`` is an
    internal test hook that lets callers choose a writable location without
    changing the player's crash-report location.

    Deliberately self-contained (own imports, no reliance on project
    modules) since this runs from the top-level except block, which can be
    reached before _import_project_modules() has set anything up -- e.g. if
    a project import itself raised.
    """
    import datetime
    import platform as _platform
    import re
    import traceback

    # Frozen builds compile to bytecode on the dev's own machine, and Python
    # bakes that absolute source path into each code object (co_filename) --
    # it travels with the exe and shows up in every player's traceback
    # regardless of where they installed the game. Collapse it to a generic
    # stand-in so a report a player sends back doesn't expose the dev's local
    # folder layout.
    build_path_re = re.compile(
        r'(?P<prefix>[A-Za-z]:\\Users\\|/Users/|/home/)[^\\/]+'
        r'(?:[\\/][^\\/\r\n]+)*?(?P<sep>[\\/])Twilight-of-Eurasia(?P<sep2>[\\/])'
    )

    def _scrub_build_paths(text):
        return build_path_re.sub(
            lambda m: f"{m.group('prefix')}...{m.group('sep')}Twilight-of-Eurasia{m.group('sep2')}",
            text,
        )

    if crash_log_path is None:
        crash_log_path = os.path.expanduser("~/Twilight_of_Eurasia_crash.log")

    header_lines = [
        "Twilight of Eurasia crash report",
        f"Time: {datetime.datetime.now().isoformat(timespec='seconds')}",
        f"OS: {_platform.platform()}",
        f"Python: {sys.version}",
    ]
    try:
        from data import game_version
        header_lines.append(f"Version: {game_version.read_build_version()[0]}")
    except Exception:
        pass
    try:
        header_lines.append(f"Pygame: {sys.modules['pygame'].version.ver}")
    except Exception:
        pass

    tb_text = _scrub_build_paths(traceback.format_exc())
    with open(crash_log_path, "w", encoding="utf-8") as f:
        f.write("\n".join(header_lines) + "\n\n")
        f.write(tb_text)

    # Tk is not part of the running game UI.  On current macOS releases,
    # creating its first NSApplication after SDL has started can itself abort
    # the process, replacing the useful Python error with a huge OS report.
    # The file above is the reliable report on macOS.
    if sys.platform == "darwin":
        return

    # Best-effort: an environment without a display (or without tkinter)
    # just misses the popup, not the crash log itself.
    try:
        import tkinter
        from tkinter import messagebox
        root = tkinter.Tk()
        root.withdraw()
        messagebox.showerror(
            "Twilight of Eurasia crashed",
            "Sorry, the game ran into an error and had to close.\n\n"
            f"A crash report was saved to:\n{crash_log_path}\n\n"
            "Please send this file to the developer so they can figure out what went wrong."
        )
        root.destroy()
    except Exception:
        pass


if __name__ == "__main__" and sys.platform == "emscripten":
    import asyncio
    asyncio.run(_run_web_game())
elif __name__ == "__main__":
    try:
        _run_game()
    except Exception:
        _write_crash_log()
        raise
