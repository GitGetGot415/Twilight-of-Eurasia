"""Twilight of Eurasia map editor (Tkinter, no pygame).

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
    from map_editor.app import main
    main(folder)
