"""Build the portable Windows x64 release ZIP."""

from pathlib import Path
import sysconfig
from tempfile import TemporaryDirectory
import zipfile

from build_common import GAME_TITLE, PROJECT, RELEASE, copy_game_files, copy_json_data, release_zip, run_pyinstaller


def main():
    if sysconfig.get_platform() != "win-amd64":
        raise SystemExit("Build with x64 Python on Windows.")

    target = release_zip("windows")
    with TemporaryDirectory(prefix="windows-build-", dir=target.parent) as folder:
        build = Path(folder)
        bundle = run_pyinstaller(build, "--contents-directory", ".", "--icon", "NONE",
                                 "--add-binary", f"{PROJECT / 'win64-libsoloud.dll'}:.")
        game = bundle / GAME_TITLE
        copy_game_files(game)
        copy_json_data(game)

        # Written file by file, as the folder can't be renamed while Windows still scans the new .exe.
        # The game folder in the ZIP has the version in its name.
        archive = build / "release.zip"
        with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as release_archive:
            for path in sorted(game.rglob("*")):
                release_archive.write(path, Path(RELEASE) / path.relative_to(game))
        archive.replace(target)

    print(f"Built {target}")


if __name__ == "__main__":
    main()
