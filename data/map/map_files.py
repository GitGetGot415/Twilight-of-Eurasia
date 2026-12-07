"""Read and write the JSON files in a map folder."""

import json
from pathlib import Path

from data.map.save_text import dump_save_text


def read_json(path):
    with open(path, encoding="utf-8") as stream:
        return json.load(stream)


def read_metadata(folder):
    return read_json(Path(folder) / "meta.json")


def read_provinces(folder):
    path = Path(folder) / "map_data.json"
    try:
        return read_json(path)
    except FileNotFoundError:
        raise FileNotFoundError(f"CRITICAL: map_data.json is missing from {folder}") from None


def read_map_files(folder):
    return read_metadata(folder), read_provinces(folder)


def write_json(folder, name, value):
    with (Path(folder) / name).open("w", encoding="utf-8") as stream:
        stream.write(dump_save_text(value))
