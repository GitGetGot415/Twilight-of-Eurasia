"""Build the macOS release ZIP for this Mac's architecture."""

from importlib.metadata import PackageNotFoundError, version
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import venv

from data.game_version import release_version


PROJECT = Path(__file__).resolve().parent
GAME_NAME = "Twilight of Eurasia"


def build_python(build):
    try:
        version("numpy")
        version("pygame-ce")
        if int(version("pyinstaller").split(".", 1)[0]) >= 6:
            return sys.executable
    except PackageNotFoundError:
        pass

    print("Installing macOS build tools in a temporary environment.", flush=True)
    environment = build / "venv"
    venv.create(environment, with_pip=True)
    python = environment / "bin" / "python"
    subprocess.run([python, "-m", "pip", "install", "numpy", "pygame-ce", "pyinstaller>=6"], check=True)
    return python


def main():
    if sys.platform != "darwin":
        raise SystemExit("Build on macOS.")

    dist = PROJECT / "dist" / "macos"
    dist.mkdir(parents=True, exist_ok=True)
    release_zip = dist / f"{GAME_NAME} {release_version()} macOS {platform.machine()}.zip"

    with TemporaryDirectory(prefix="macos-build-", dir=dist) as folder:
        build = Path(folder)
        bundle = build / "bundle"
        subprocess.run([
            build_python(build), "-m", "PyInstaller",
            "--name", GAME_NAME, "--onedir", "--windowed",
            "--noupx",
            "--hidden-import", "numpy._core._exceptions",
            "--distpath", str(bundle), "--workpath", str(build / "work"), "--specpath", folder,
            str(PROJECT / "main.py"),
        ], cwd=PROJECT, env=dict(os.environ, PYINSTALLER_CONFIG_DIR=str(build / "cache")), check=True)

        app = bundle / f"{GAME_NAME}.app"
        resources = app / "Contents" / "Resources"
        shutil.copytree(PROJECT / "assets", resources / "assets", ignore=shutil.ignore_patterns("music"))
        shutil.copytree(PROJECT / "scenarios", resources / "scenarios")
        shutil.copytree(PROJECT / "data" / "json", resources / "data" / "json",
                        ignore=shutil.ignore_patterns("settings.local.json"))
        shutil.copy2(PROJECT / "mac64-libsoloud.dylib", resources / "mac64-libsoloud.dylib")
        shutil.copy2(PROJECT / "LICENSE", resources / "LICENSE")

        # Files added after PyInstaller signed the app break its seal: sign it again, ad hoc.
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", app], check=True)
        release_zip.unlink(missing_ok=True)
        subprocess.run(["ditto", "-c", "-k", "--keepParent", app, release_zip], check=True)

    print(f"Built {release_zip}")


if __name__ == "__main__":
    main()
