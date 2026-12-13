"""Make a fake crash, to see what a player sees.

Usage: python simulate_crash.py

The fake error goes to main._write_crash_log(), which a real crash also calls:
the crash popup shows (not on macOS) and ~/Twilight_of_Eurasia_crash.log is
written. The script waits until the popup is closed, then prints the log.
"""

import os

import main


def _deploy_unit():
    """A stand-in for the game code that fails in a real crash."""
    raise ValueError("Simulated crash: no valid deployment province for unit 42")


if __name__ == "__main__":
    crash_log_path = os.path.expanduser("~/Twilight_of_Eurasia_crash.log")
    try:
        _deploy_unit()
    except ValueError:
        main._write_crash_log()
    with open(crash_log_path, encoding="utf-8") as log:
        print(log.read())
