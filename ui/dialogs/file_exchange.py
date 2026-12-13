"""Export and import helpers that ask the player for a file and report the result."""

import os
import zipfile
import pygame
from pathlib import Path
import data.constants as c
from data.platform import IS_WEB, download_file, downloads_dir, pick_upload_file, sync_persisted
from data.queries.files import extract_and_flatten_zip, read_saved_content_summary
from ui import dialogs
from ui.dialogs import pickers


def export_with_overwrite_confirmation(file_path, export):
    """Run an export after confirmation when its destination already exists."""
    if not os.path.lexists(file_path):
        return export()

    def after_choice(overwrite):
        if overwrite:
            export()

    kind = "folder" if os.path.isdir(file_path) else "file"
    dialogs.ask_yes_no(
        f"Overwrite existing {kind}?",
        f"{os.path.basename(file_path)} already exists in:\n{os.path.dirname(file_path) or '.'}\n\n"
        f"Overwrite this {kind}?",
        on_result=after_choice, yes_label="Overwrite", no_label="Cancel")
    return None


def choose_save_destination(default_path, on_ready, *, game_state=None,
                            title="Save As", directory=False, allow_copy=False):
    """Choose a destination before writing. on_ready receives (path, overwrite)."""
    def picked(path):
        if not path:
            return
        if directory and os.path.lexists(path) and not os.path.isdir(path):
            dialogs.show_error(title, "A file already uses this folder name.")
            return
        if directory and allow_copy and os.path.isdir(path):
            def chosen(answer):
                if answer is True:
                    on_ready(path, True)
                elif answer is False:
                    number = 1
                    while os.path.lexists(f"{path}-{number}"):
                        number += 1
                    on_ready(f"{path}-{number}", False)
            dialogs.ask_yes_no(
                "Scenario Already Exists", f'"{os.path.basename(path)}" already exists in:\n'
                f"{os.path.dirname(path)}\n\nOverwrite it, save a numbered copy, or cancel?",
                chosen, yes_label="Overwrite", no_label="Save Copy", back_label="Cancel")
            return
        exists = os.path.lexists(path)
        return export_with_overwrite_confirmation(path, lambda: on_ready(path, exists))

    extension = os.path.splitext(default_path)[1]
    return pickers.open_file_browser(
        game_state, title, os.path.dirname(default_path),
        mode="save_folder" if directory else "save_file",
        extensions=[extension] if extension and not directory else None,
        initial_name=os.path.basename(default_path), on_result=picked)


def export_file(file_name, produce, *, game_state=None):
    """Choose an export destination, starting in Downloads, then produce the file."""
    default_path = os.path.join(downloads_dir(), file_name)

    def export(dest_path, _overwrite):
        try:
            os.makedirs(os.path.dirname(os.path.abspath(dest_path)), exist_ok=True)
            produce(dest_path)
            dialogs.show_success("Export Success", f"Exported to {dest_path}")
            return dest_path
        except (OSError, ValueError, pygame.error, zipfile.BadZipFile, zipfile.LargeZipFile) as e:
            dialogs.show_error("Export Error", str(e))
            return None

    return choose_save_destination(default_path, export, game_state=game_state, title="Export File")


def export_dir_as_archive(source_dir, archive_name, *, game_state=None):
    """Packages a folder into an archive and sends it to the user.

    Counterpart to extract_and_flatten_zip, and the single implementation
    behind every "Export" button (saves, scenarios).
    """
    def write_archive(dest_path):
        destination = os.path.realpath(dest_path)
        with zipfile.ZipFile(dest_path, 'w', zipfile.ZIP_DEFLATED) as zipf:
            for root_dir, _dirs, files in os.walk(source_dir):
                for file in files:
                    full = os.path.join(root_dir, file)
                    if os.path.realpath(full) == destination:
                        continue
                    zipf.write(full, os.path.relpath(full, source_dir))

    if IS_WEB:
        # The browser downloads the archive to the player's own Downloads folder.
        temporary = os.path.join("/tmp", archive_name)
        write_archive(temporary)
        download_file(temporary, archive_name)
        os.remove(temporary)
        return temporary
    return export_file(archive_name, write_archive, game_state=game_state)


def open_saved_content_folder(game_state, title, start_dir, on_selected):
    """Browse outside the library using the library's existing load checks."""
    def picked(path):
        if not path:
            return
        error = read_saved_content_summary(path)["error"]
        if error:
            dialogs.show_error(title, error)
            return
        on_selected(path)

    pickers.open_file_browser(game_state, title, start_dir, mode="select_folder", on_result=picked)


def import_archive_to_dir(game_state, target_parent_dir, on_success=None):
    """Prompts for an archive and unpacks it into a folder named after the archive.

    Shared by the save and scenario import buttons; both used to open their own
    transient Tk root and duplicate the "_imported" collision suffix logic.
    """
    def _after_pick(file_path):
        if not file_path:
            return
        target_dir = os.path.join(target_parent_dir, Path(file_path).stem)
        if os.path.exists(target_dir):
            target_dir += "_imported"
        try:
            extract_and_flatten_zip(file_path, target_dir)
            sync_persisted(target_parent_dir)
            dialogs.show_success("Import Success", "Imported successfully.")
            if on_success:
                on_success()
        except Exception as e:
            dialogs.show_error("Import Error", str(e))

    if IS_WEB:
        # The browser's own file picker uploads a file from the player's computer.
        pick_upload_file([c.ARCHIVE_EXTENSION], _after_pick)
        return
    pickers.open_file_browser(game_state, f"Select {c.ARCHIVE_EXTENSION} File", downloads_dir(),
                              extensions=[c.ARCHIVE_EXTENSION], on_result=_after_pick)
