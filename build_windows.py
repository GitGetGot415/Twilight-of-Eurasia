"""Build the portable Windows x64 release ZIP."""

from importlib.metadata import PackageNotFoundError, version
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
from tempfile import TemporaryDirectory
import venv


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

    print("Installing Windows build tools in a temporary environment.", flush=True)
    environment = build / "venv"
    venv.create(environment, with_pip=True)
    python = environment / "Scripts" / "python.exe"
    subprocess.run([python, "-m", "pip", "install", "numpy", "pygame-ce", "pyinstaller>=6"], check=True)
    return python


def main():
    if sysconfig.get_platform() != "win-amd64":
        raise SystemExit("Build with x64 Python on Windows.")

    dist = PROJECT / "dist"
    dist.mkdir(exist_ok=True)
    release_zip = dist / f"{GAME_NAME} Windows x64.zip"

    with TemporaryDirectory(prefix="windows-build-", dir=dist) as folder:
        build = Path(folder)
        bundle = build / "bundle"
        subprocess.run([
            build_python(build), "-m", "PyInstaller",
            "--name", GAME_NAME, "--onedir", "--windowed", "--contents-directory", ".",
            "--noupx", "--icon", "NONE",
            "--hidden-import", "numpy._core._exceptions",
            "--distpath", str(bundle), "--workpath", str(build / "work"), "--specpath", folder,
            "--add-binary", f"{PROJECT / 'win64-libsoloud.dll'}:.", str(PROJECT / "main.py"),
        ], cwd=PROJECT, env=dict(os.environ, PYINSTALLER_CONFIG_DIR=str(build / "cache")), check=True)

        game = bundle / GAME_NAME
        shutil.copytree(PROJECT / "assets", game / "assets", ignore=shutil.ignore_patterns("music"))
        shutil.copytree(PROJECT / "scenarios", game / "scenarios")
        shutil.copytree(PROJECT / "data" / "json", game / "data" / "json",
                        ignore=shutil.ignore_patterns("settings.local.json"))
        for filename in ("version.txt", "LICENSE"):
            shutil.copy2(PROJECT / filename, game / filename)

        archive = shutil.make_archive(str(build / "release"), "zip", root_dir=bundle, base_dir=GAME_NAME)
        Path(archive).replace(release_zip)

    print(f"Built {release_zip}")


if __name__ == "__main__":
    main()
