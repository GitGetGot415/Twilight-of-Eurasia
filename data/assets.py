"""Asset locations shared by the game, editor, and build scripts."""

from pathlib import Path
import shutil


ASSETS_DIR = "assets"
LOCAL_ASSETS_DIR = f"{ASSETS_DIR}/local"
GLOBAL_ASSETS_DIR = f"{ASSETS_DIR}/Global-Assets"
GLOBAL_ASSET_PATHS = (
    "flags", "portraits", "terrains", "symbols", "mouse", "sounds", "file_system", "credits",
    "copyright/flags_copyright_status.md", "copyright/portraits_copyright_status.md",
)
MUSIC_REFERENCE_DIR = f"{ASSETS_DIR}/music"


def asset_source_root(directory):
    """Return the source folder, or the flat asset folder in a release."""
    return directory if Path(directory).is_dir() else ASSETS_DIR


def copy_release_assets(project, destination):
    """Copy shared assets and apply local files over them in the release."""
    shutil.copytree(project / GLOBAL_ASSETS_DIR, destination)
    shutil.copytree(project / LOCAL_ASSETS_DIR, destination, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("music"))


def music_track_reference(path, music_dir):
    """Use the same reference in music settings for source and release builds."""
    path = path.replace("\\", "/")
    if path.startswith(music_dir + "/"):
        return MUSIC_REFERENCE_DIR + path[len(music_dir):]
    return path


def music_track_path(reference, music_dir):
    """Find the track that a music setting refers to."""
    if reference.startswith(MUSIC_REFERENCE_DIR + "/"):
        return music_dir + reference[len(MUSIC_REFERENCE_DIR):]
    return reference
