"""Build the macOS release ZIP for this Mac's architecture."""

from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from build_common import GAME_TITLE, PROJECT, copy_game_files, copy_json_data, release_zip, run_pyinstaller


def main():
    if sys.platform != "darwin":
        raise SystemExit("Build on macOS.")

    target = release_zip("macos")
    with TemporaryDirectory(prefix="macos-build-", dir=target.parent) as folder:
        app = run_pyinstaller(Path(folder)) / f"{GAME_TITLE}.app"
        resources = app / "Contents" / "Resources"
        copy_game_files(resources)
        copy_json_data(resources)
        shutil.copy2(PROJECT / "mac64-libsoloud.dylib", resources / "mac64-libsoloud.dylib")

        # Files added after PyInstaller signed the app break its seal: sign it again, ad hoc.
        subprocess.run(["codesign", "--force", "--deep", "--sign", "-", app], check=True)
        target.unlink(missing_ok=True)
        subprocess.run(["ditto", "-c", "-k", "--keepParent", app, target], check=True)

    print(f"Built {target}")


if __name__ == "__main__":
    main()
