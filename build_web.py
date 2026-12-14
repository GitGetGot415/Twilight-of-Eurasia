"""Build the web release ZIP with pygbag: upload it to a website such as itch.io.

Usage: python build_web.py [--serve]
Needs the build tools: pip install pygbag imageio-ffmpeg
--serve also shows the built game at http://localhost:8000 (stop it with Ctrl+C).
"""

from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

from data.game_version import release_version


PROJECT = Path(__file__).resolve().parent
GAME_NAME = "Twilight of Eurasia"
CODE = ("data", "map_logic", "screens", "ui")
SERVE_PORT = 8000


def stage(folder):
    """Copy what the game needs into the folder pygbag builds."""
    folder.mkdir()
    shutil.copy2(PROJECT / "main.py", folder / "main.py")
    for package in CODE:
        shutil.copytree(PROJECT / package, folder / package,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "settings.local.json"))
    shutil.copytree(PROJECT / "assets", folder / "assets", ignore=shutil.ignore_patterns("music"))
    shutil.copytree(PROJECT / "scenarios", folder / "scenarios")
    shutil.copy2(PROJECT / "LICENSE", folder / "LICENSE")


def convert_sounds(folder):
    """Replace each MP3 with an OGG file: the browser's mixer cannot play MP3.
    ui/music_playback.load_pygame_sound loads the OGG in its place."""
    import imageio_ffmpeg
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    for mp3 in (folder / "assets").rglob("*.mp3"):
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", mp3, "-c:a", "libvorbis", "-q:a", "4",
                        mp3.with_suffix(".ogg")], check=True)
        mp3.unlink()


def serve(release_zip):
    """Show the built game in a browser, from the release ZIP."""
    with TemporaryDirectory(prefix="web-serve-") as folder:
        with zipfile.ZipFile(release_zip) as archive:
            archive.extractall(folder)
        handler = partial(SimpleHTTPRequestHandler, directory=folder)
        print(f"Open http://localhost:{SERVE_PORT} (stop with Ctrl+C).", flush=True)
        with ThreadingHTTPServer(("localhost", SERVE_PORT), handler) as server:
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


def main():
    dist = PROJECT / "dist" / "web"
    dist.mkdir(parents=True, exist_ok=True)
    # A website needs index.html at the top of the ZIP, so only the ZIP has the version.
    release_zip = dist / f"{GAME_NAME.upper()} {release_version().upper()} WEB.zip"

    with TemporaryDirectory(prefix="web-build-", dir=dist) as folder:
        game = Path(folder) / "game"
        stage(game)
        convert_sounds(game)
        subprocess.run([
            sys.executable, "-m", "pygbag", "--build", "--archive",
            "--app_name", GAME_NAME,
            # The sounds are OGG and WAV, which the browser plays.
            "--disable-sound-format-error",
            # Without this, pygbag waits for an audio unlock that never comes.
            "--ume_block", "0",
            "--icon", str(game / "assets" / "icon" / "icon.png"),
            str(game),
        ], cwd=PROJECT, check=True)
        (game / "build" / "web.zip").replace(release_zip)

    print(f"Built {release_zip}")
    if "--serve" in sys.argv[1:]:
        serve(release_zip)


if __name__ == "__main__":
    main()
