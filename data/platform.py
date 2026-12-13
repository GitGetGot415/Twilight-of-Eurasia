"""Small desktop helpers: loading-step iterators, the Downloads folder, background
work, and whether the game runs in a browser (the pygbag web build, build_web.py)."""

from pathlib import Path

import sys
import threading

# pygbag runs the game in a browser, where sys.platform is "emscripten".
IS_WEB = sys.platform == "emscripten"


class LoadingSteps:
    """Keep a loading iterator's work total with the iterator, including nested loads."""

    def __init__(self, steps, total):
        self.steps = iter(steps)
        self.total = total

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.steps)


def downloads_dir():
    """Where an exported file goes, and where an import dialog opens."""
    return str(Path.home() / "Downloads")


def run_background(fn, *args, **kwargs):
    """Run `fn` on a daemon thread so the render loop keeps drawing. A browser
    has no threads: there `fn` runs now, and the screen waits for it."""
    if IS_WEB:
        fn(*args, **kwargs)
        return
    threading.Thread(target=fn, args=args, kwargs=kwargs, daemon=True).start()
