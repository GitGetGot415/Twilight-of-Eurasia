"""Pygame-rendered replacements for tkinter's dialogs, and the dialog helpers.

base.py holds the small dialogs (ask_yes_no, ask_string, show_info/success/error,
show_person_info); they are re-exported here, so call sites do
`from ui import dialogs; dialogs.ask_yes_no(...)` or
`from ui.dialogs import show_person_info`.
"""
from ui.dialogs.base import (
    ask_string,
    ask_yes_no,
    show_error,
    show_info,
    show_person_info,
    show_success,
)
