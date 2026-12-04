"""Non-blocking runner for pygame screens and dialogs.

run_screen() covers screens layered on the live map and dialogs opened from the menus.

run_screen() takes an on_done(screen) callback instead of returning the finished
screen, and pushes the screen onto ui/navigation/modal_stack.py, where main.py's
loop pumps its frames. See ui/navigation/modal_stack.py's docstring for why this
path does not block.
"""

from threading import Event

import pygame
from ui.navigation.screen import dispatch_global_keys
from ui.navigation import modal_stack
from ui.panels import turn_progress
from data.platform import run_background


class _LoadingModal:
    """Run staged loading with the normal event loop owning the display.

    Work runs on one worker while the UI draws only a frozen background.
    Completion and error callbacks always run on the UI thread.
    """

    # Fullscreen changes must not replace the display during surface construction.
    listening_for = True
    text_input_active = True

    def __init__(self, steps, status, on_done, on_error):
        self.steps = iter(steps)
        self.total = steps.total
        self.completed = 0
        self.stage_started = False
        self.status = status
        self.on_done = on_done
        self.on_error = on_error
        self.background = pygame.display.get_surface().copy()
        self.drawn = False
        self.started = False
        self.finished = Event()
        self.result = None
        self.error = None

    def handle_events(self, events):
        pass

    def _advance(self):
        try:
            self.status = next(self.steps)
            if self.stage_started:
                self.completed += 1
            self.stage_started = True
        except StopIteration as done:
            if self.stage_started:
                self.completed += 1
            self.result = done.value
            self.finished.set()
        except Exception as error:
            # This job boundary reports failed loads instead of stranding the modal.
            self.error = error
            self.finished.set()

    def _run(self):
        while not self.finished.is_set():
            self._advance()

    def update(self):
        if not self.drawn:
            return
        if self.finished.is_set():
            modal_stack.pop()
            if self.error is not None:
                self.on_error(self.error)
            elif self.on_done:
                self.on_done(self.result)
            return
        if not self.started:
            self.started = True
            run_background(self._run)

    def draw(self, surface):
        surface.blit(self.background, (0, 0))
        turn_progress.draw_simple_refresh_bar(surface, self.status, self.completed, self.total)
        self.drawn = True


def run_loading(steps, status="Loading...", on_done=None, on_error=None):
    """Show completed/total progress for a LoadingSteps iterator."""
    if on_error is None:
        # dialogs imports screen_runner through its shared screen components.
        from ui import dialogs
        on_error = lambda error: dialogs.show_error("Load Failed", str(error))
    modal_stack.push(_LoadingModal(steps, status, on_done, on_error))


class _ScreenModal:
    """Pushed onto the modal stack in place of a blocking loop -- see
    ui/navigation/modal_stack.py for why nothing here is allowed to block.

    `clear_hover_for` is the map screen to wipe hovered_province on when the
    sub-screen closes: a screen layered over the live map leaves the province
    under the cursor highlighted otherwise. `pass_screen` is False for the
    callers whose on_done takes no argument.
    """

    def __init__(self, screen, on_done, clear_hover_for=None, pass_screen=True):
        self.screen = screen
        self.on_done = on_done
        self.clear_hover_for = clear_hover_for
        self.pass_screen = pass_screen
        screen.done = False

    def handle_events(self, events):
        if not getattr(self.screen, "dispatches_global_keys", False):
            for event in events:
                # Mirrors the main loop so screens get rebindable actions for free.
                dispatch_global_keys(self.screen, event)
        self.screen.handle_events(events)

    def update(self):
        self.screen.update()
        if self.screen.done:
            modal_stack.pop()
            if self.clear_hover_for is not None:
                self.clear_hover_for.hovered_province = None
            if self.on_done:
                self.on_done(self.screen) if self.pass_screen else self.on_done()

    def draw(self, surface):
        self.screen.draw(surface)


def run_screen(screen_or_factory, on_done=None, clear_hover_for=None, pass_screen=True):
    """Runs a screen until it marks itself done, then calls on_done(screen).

    A zero-argument factory works in place of a screen; it is called right away.
    main.py's loop is already running, so this hands off to the modal stack
    instead of blocking.
    """
    screen = screen_or_factory() if callable(screen_or_factory) else screen_or_factory
    modal_stack.push(_ScreenModal(screen, on_done, clear_hover_for, pass_screen))


def _run_pygame_sub_screen(map_screen, screen_obj, on_done=None):
    """Pushes screen_obj onto the modal stack until it marks itself done, then
    calls on_done() if given. Never blocks -- see ui/navigation/modal_stack.py.

    Kept as the name ~25 call sites already use (21 of them via an in-function
    import). It is the map-layered flavour of run_screen: the hosting map gets
    its hover cleared on close, and on_done takes no argument.
    """
    run_screen(screen_obj, on_done, clear_hover_for=map_screen, pass_screen=False)
