"""The release label shown on the main menu."""

from pathlib import Path
import sys
from tempfile import NamedTemporaryFile


VERSION_PATH = (Path("version.txt") if getattr(sys, "frozen", False)
                else Path(__file__).resolve().parents[1] / "version.txt")


def read_version():
    try:
        return VERSION_PATH.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def save_version(version):
    temporary = NamedTemporaryFile(mode="w", encoding="utf-8", dir=VERSION_PATH.parent, delete=False)
    temporary_path = Path(temporary.name)
    try:
        with temporary:
            temporary.write(f"{version}\n")
        temporary_path.replace(VERSION_PATH)
    finally:
        temporary_path.unlink(missing_ok=True)
