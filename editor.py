"""Twilight of Eurasia map editor (Tkinter). The game's rule tables import
pygame, but no pygame window opens.

Usage: python editor.py [MAP_FOLDER]
Opens the default scenario when no folder is given.
"""

import os
import sys

if __name__ == "__main__":
    folder = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else None
    # The game's data paths are relative to the project folder.
    os.chdir(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.getcwd())
    os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
    from map_editor.app import main
    main(folder)
