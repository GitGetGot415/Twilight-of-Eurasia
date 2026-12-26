"""What the Windows, macOS and web release builds share."""

from importlib.metadata import PackageNotFoundError, version
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

from data.assets import copy_release_assets
from data.constants import GAME_TITLE
from data.game_version import release_version


PROJECT = Path(__file__).resolve().parent
#: The version is in the file name, as in "TWILIGHT OF EURASIA V2 WINDOWS.zip".
RELEASE = f"{GAME_TITLE} {release_version()}"


def release_zip(platform):
    """Where a platform's release ZIP goes. Its folder also holds the temporary build files."""
    dist = PROJECT / "dist" / platform
    dist.mkdir(parents=True, exist_ok=True)
    return dist / f"{RELEASE.upper()} {platform.upper()}.zip"


def _build_python(build):
    """A Python with the build tools: this one, or a temporary environment."""
    try:
        version("numpy")
        version("pygame-ce")
        if int(version("pyinstaller").split(".", 1)[0]) >= 6:
            return sys.executable
    except PackageNotFoundError:
        pass

    print("Installing build tools in a temporary environment.", flush=True)
    environment = build / "venv"
    venv.create(environment, with_pip=True)
    python = environment / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    subprocess.run([python, "-m", "pip", "install", "numpy", "pygame-ce", "pyinstaller>=6"], check=True)
    return python


def run_pyinstaller(build, *options):
    """Build the program in the temporary folder. Returns the folder that holds it."""
    bundle = build / "bundle"
    subprocess.run([
        _build_python(build), "-m", "PyInstaller",
        "--name", GAME_TITLE, "--onedir", "--windowed", "--noupx",
        "--hidden-import", "numpy._core._exceptions",
        "--distpath", str(bundle), "--workpath", str(build / "work"), "--specpath", str(build),
        *options, str(PROJECT / "main.py"),
    ], cwd=PROJECT, env=dict(os.environ, PYINSTALLER_CONFIG_DIR=str(build / "cache")), check=True)
    return bundle


def copy_game_files(folder):
    """Copy the assets, the scenarios and the license."""
    copy_release_assets(PROJECT, folder / "assets")
    shutil.copytree(PROJECT / "scenarios", folder / "scenarios")
    shutil.copy2(PROJECT / "LICENSE", folder / "LICENSE")


def copy_json_data(folder):
    """Copy the data files that PyInstaller does not find."""
    shutil.copytree(PROJECT / "data" / "json", folder / "data" / "json",
                    ignore=shutil.ignore_patterns("settings.local.json"))
