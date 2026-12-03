"""Small desktop helpers: loading-step iterators, the Downloads folder, and background work."""

from pathlib import Path

import asyncio
import threading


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
    """Run `fn` on a daemon thread so the render loop keeps drawing.

    A coroutine function runs in the thread's own event loop.
    """
    if asyncio.iscoroutinefunction(fn):
        threading.Thread(target=lambda: asyncio.run(fn(*args, **kwargs)), daemon=True).start()
    else:
        threading.Thread(target=fn, args=args, kwargs=kwargs, daemon=True).start()
