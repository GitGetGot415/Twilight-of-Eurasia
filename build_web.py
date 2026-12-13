"""Build the test web version with pygbag and serve it at http://localhost:8000.

Usage: python build_web.py   (needs: pip install pygbag)

The test build has no sound and no music. Stop the server with Ctrl+C.
"""

from pathlib import Path
import shutil
import subprocess
import sys


PROJECT = Path(__file__).resolve().parent
GAME_NAME = "Twilight of Eurasia"
STAGE = PROJECT / "dist" / "web"
CODE = ("data", "map_logic", "screens", "ui")
SOUND_FILES = ("*.mp3", "*.wav", "*.ogg")


def stage():
    """Copy what the game needs into dist/web, the folder pygbag builds."""
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    shutil.copy2(PROJECT / "main.py", STAGE / "main.py")
    for package in CODE:
        shutil.copytree(PROJECT / package, STAGE / package,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "settings.local.json"))
    shutil.copytree(PROJECT / "assets", STAGE / "assets",
                    ignore=shutil.ignore_patterns("music", *SOUND_FILES))
    shutil.copytree(PROJECT / "scenarios", STAGE / "scenarios")
    shutil.copy2(PROJECT / "LICENSE", STAGE / "LICENSE")


def main():
    stage()
    print(f"Staged {STAGE}. Open http://localhost:8000 once pygbag is serving.", flush=True)
    subprocess.run([
        sys.executable, "-m", "pygbag",
        "--app_name", GAME_NAME,
        # Without this, pygbag waits for an audio unlock that never comes.
        "--ume_block", "0",
        "--icon", str(STAGE / "assets" / "icon" / "icon.png"),
        str(STAGE),
    ], cwd=PROJECT, check=True)


if __name__ == "__main__":
    main()
