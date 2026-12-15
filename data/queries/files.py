"""File operations, saved-content summaries, and country appearance helpers."""

import data.constants as c
import os
from pathlib import Path
import re
import shutil
import zipfile
from data.queries.countries import get_country_display_name
from data.queries.saves import normalized_scenario_metadata
from data import game_version, map_files
from data.game_state import format_date


_INVALID_FOLDER_CHARACTERS = '<>:"/\\|?*'
_RESERVED_FOLDER_NAMES = r"CON|PRN|AUX|NUL|(?:COM|LPT)[1-9]"


def read_saved_content_summary(directory):
    """Read browser details without loading map geometry or images."""
    result = {"details": [], "error": "", "author": "", "description": ""}
    if not os.path.isfile(os.path.join(directory, "map_data.json")):
        result["error"] = "map_data.json is missing. Import a complete map or save."
    meta_path = os.path.join(directory, "meta.json")
    if not os.path.exists(meta_path):
        return result
    try:
        meta = map_files.read_metadata(directory)
        if not isinstance(meta, dict):
            raise ValueError("meta.json must contain an object.")
        game_version.check_save_version(meta)
        metadata = normalized_scenario_metadata(meta.get("scenario_metadata", {}))
    except (OSError, ValueError) as error:
        result["error"] = f"Cannot open this item: {error}"
        return result

    details = result["details"]
    result.update({key: metadata[key] for key in ("author", "description")})
    date = meta.get("date", {})
    if isinstance(date, dict):
        # Dates are display-only here. The loader owns defaults and conversion.
        day, month, year = date.get("day"), date.get("month"), date.get("year")
        if all(isinstance(value, int) for value in (day, month, year)) and 0 <= month < 12:
            details.append(f"Game date: {format_date(year, month, day)}")
    country = meta.get("player_country")
    if country and country != "None":
        if country == "Spectator":
            details.append("Player: Spectator")
        elif isinstance(country, str):
            details.append(f"Player: {get_country_display_name(country, meta.get('nation_data', {}))}")
    if metadata["author"]:
        details.append(f"Author: {metadata['author']}")
    if metadata["description"]:
        details.extend(("", metadata["description"]))
    return result


def validated_scenario_name(name, label="Scenario Name"):
    """Accept a single portable folder name, or empty text for automatic naming."""
    if not isinstance(name, str):
        raise ValueError(f"{label} must be text.")
    name = name.strip()
    if not name:
        return ""
    if (name in (".", "..") or name.endswith(".")
            or any(char in _INVALID_FOLDER_CHARACTERS or ord(char) < 32 for char in name)):
        raise ValueError(f'{label} cannot contain <>:"/\\|?*, control characters, or end with a period.')
    base = name.split(".", 1)[0].upper()
    if re.fullmatch(_RESERVED_FOLDER_NAMES, base):
        raise ValueError(f"{label} is reserved by the operating system. Choose another name.")
    return name


def portable_save_name(name):
    """Remove invalid characters from a save file or folder name."""
    corrected = "".join(
        char for char in name if char not in _INVALID_FOLDER_CHARACTERS and ord(char) >= 32
    ).lstrip().rstrip(" .") or "Save"
    base = corrected.split(".", 1)[0].rstrip(" ").upper()
    if re.fullmatch(_RESERVED_FOLDER_NAMES + r"|CONIN\$|CONOUT\$|(?:COM|LPT)[¹²³]", base):
        corrected = "_" + corrected
    return corrected


def _album_directory(album):
    """Resolve a direct album folder inside the music library."""
    root = Path(c.MUSIC_DIR).resolve()
    folder = root / album
    if folder.parent != root or folder.resolve() != folder or not folder.is_dir():
        raise ValueError(f"{album} is not an album folder.")
    return folder


def create_album(name):
    """Makes an empty album folder under c.MUSIC_DIR and returns its folder name.

    Raises ValueError with a player-readable message when the name cannot be used.
    """
    name = validated_scenario_name(name, label="Album Name")
    if not name:
        raise ValueError("Enter a name for the album.")
    existing = {folder.casefold() for folder in os.listdir(c.MUSIC_DIR)} if os.path.isdir(c.MUSIC_DIR) else set()
    if name.casefold() in existing:
        raise ValueError(f"An album named {name} already exists.")
    album_dir = os.path.join(c.MUSIC_DIR, name)
    try:
        os.makedirs(album_dir)
    except OSError as error:
        raise ValueError(f"Could not create the album: {error}") from error
    return name


def validated_music_file(source_path):
    """Validate an imported song with the same formats used by the music player."""
    extension = os.path.splitext(source_path)[1].lower()
    if extension not in c.MUSIC_AUDIO_EXTENSIONS:
        raise ValueError("The game plays MP3, WAV, and OGG files.")
    return extension


def add_song_to_album(source_path, album):
    """Copies a playable song into an album and returns the new file name."""
    album_dir = _album_directory(album)
    extension = validated_music_file(source_path)
    stem = os.path.splitext(os.path.basename(source_path))[0]
    file_name = stem + extension
    copy_number = 1
    while os.path.lexists(album_dir / file_name):
        copy_number += 1
        file_name = f"{stem} ({copy_number}){extension}"
    try:
        shutil.copy2(source_path, album_dir / file_name)
    except OSError as error:
        raise ValueError(f"Could not add the song: {error}") from error
    return file_name


def delete_song(track_path):
    """Deletes one song file from its album folder."""
    track = Path(track_path)
    album_dir = _album_directory(track.parent.name)
    if track.parent.resolve() != album_dir or not track.is_file():
        raise ValueError(f"{track.name} cannot be deleted here.")
    try:
        track.unlink()
    except OSError as error:
        raise ValueError(f"Could not delete the song: {error}") from error


def delete_album(album):
    """Deletes an album folder from the music library."""
    album_dir = _album_directory(album)
    try:
        shutil.rmtree(album_dir)
    except OSError as error:
        raise ValueError(f"Could not delete the album: {error}") from error


def extract_and_flatten_zip(zip_path, extract_target_dir):
    """
    Extracts a zip file and flattens it if the archiver created a redundant root directory.
    This fixes the issue where importing a zip creates folder/folder/data.json.
    """
    # Ensure the target directory exists before unpacking
    os.makedirs(extract_target_dir, exist_ok=True)

    with zipfile.ZipFile(zip_path, 'r') as zip_ref:
        zip_ref.extractall(extract_target_dir)

    # Remove macOS junk folder which often breaks the single directory check
    macosx_path = os.path.join(extract_target_dir, "__MACOSX")
    if os.path.exists(macosx_path):
        shutil.rmtree(macosx_path)

    # Filter out OS junk files (like .DS_Store on Mac) to see if there's only one REAL item
    valid_items = [item for item in os.listdir(extract_target_dir) if not item.startswith('.')]

    # If the only valid item extracted is a single directory, it's been nested. Let's flatten it.
    if len(valid_items) == 1:
        single_folder_path = os.path.join(extract_target_dir, valid_items[0])
        
        if os.path.isdir(single_folder_path):
            # Move all internal contents up one level into the target directory
            for item in os.listdir(single_folder_path):
                shutil.move(os.path.join(single_folder_path, item), extract_target_dir)
            
            # Clean up the now-empty redundant folder
            try:
                os.rmdir(single_folder_path)
            except OSError:
                shutil.rmtree(single_folder_path)
    else:
        # Fallback: If there are multiple items but map_data.json is hiding inside a subdirectory
        if not os.path.exists(os.path.join(extract_target_dir, "map_data.json")):
            for item in valid_items:
                potential_path = os.path.join(extract_target_dir, item)
                if os.path.isdir(potential_path) and os.path.exists(os.path.join(potential_path, "map_data.json")):
                    # Found the true map folder, flatten it!
                    for sub_item in os.listdir(potential_path):
                        shutil.move(os.path.join(potential_path, sub_item), extract_target_dir)
                    
                    try:
                        os.rmdir(potential_path)
                    except OSError:
                        shutil.rmtree(potential_path) # Fallback if hidden files got left behind
                    break


