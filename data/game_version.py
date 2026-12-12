"""Read the installed build and check its published version on GitHub."""

import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen


GAME_DIR = (Path(sys.executable).parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[1])
BUILD_VERSION_PATH = GAME_DIR / "data/json/game_version.json"
PUBLISHED_VERSION_PATH = GAME_DIR / "version.txt"


def read_build_version():
    try:
        build = json.loads(BUILD_VERSION_PATH.read_text(encoding="utf-8"))
        return build["version"].strip(), build["repository"].strip()
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return "", ""


def read_published_version():
    try:
        return PUBLISHED_VERSION_PATH.read_text(encoding="utf-8").strip()
    except (OSError, ValueError):
        return ""


def _write_text(path, text):
    temporary = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temporary_path = Path(temporary.name)
    try:
        with temporary:
            temporary.write(text)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def save_build_version(version, repository):
    build = {"version": version, "repository": repository}
    _write_text(BUILD_VERSION_PATH, json.dumps(build, indent=4) + "\n")


def save_published_version(version):
    _write_text(PUBLISHED_VERSION_PATH, version + "\n")


def version_number(version):
    match = re.fullmatch(r"v([0-9]+)", version)
    number = int(match[1]) if match else 0
    if not number:
        raise ValueError("Use a version like v1 or v2.")
    return number


def validate_repository(repository):
    if (not re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+", repository)
            or repository.split("/")[1] in (".", "..")):
        raise ValueError("Enter a GitHub repository as owner/name.")


def _fetch_text(url, headers):
    with urlopen(Request(url, headers=headers), timeout=3) as response:
        content = response.read(257)
    if len(content) > 256:
        raise ValueError("The published version is too long.")
    return content.decode("utf-8").strip()


def fetch_published_version(repository):
    validate_repository(repository)
    headers = {"User-Agent": "Twilight-of-Eurasia", "Cache-Control": "no-cache"}
    try:
        return _fetch_text(
            f"https://api.github.com/repos/{repository}/contents/version.txt",
            dict(headers, Accept="application/vnd.github.raw+json"),
        )
    except HTTPError as error:
        if error.code not in (403, 429):
            raise
        error.close()
    return _fetch_text(
        f"https://raw.githubusercontent.com/{repository}/main/version.txt?t={int(time.time())}",
        headers,
    )
