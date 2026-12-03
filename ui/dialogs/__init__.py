"""Pygame-rendered replacements for tkinter's messagebox.askyesno / simpledialog.askinteger.

Every function here is callback-based: instead of returning a value, it takes
an on_result callback and invokes it once the user answers. The dialog is
pushed onto the modal stack and answered on a later frame -- it never blocks
the caller, so main.py's loop keeps running (see ui/navigation/modal_stack.py
for the full rationale).

Every dialog is a ModalScreen run through ui/navigation/screen_runner.run_screen,
like the larger tool windows. Call sites look like
`ask_yes_no(title, msg, on_result=...)`.

Split by dialog kind: base.py (DialogScreen, the shared dialog shape, and
open_dialog), yes_no.py, text_input.py (ask_integer/ask_string),
message_box.py (show_info/success/warning/error), person_info.py. Call sites
do `from ui import dialogs; dialogs.ask_yes_no(...)` or import a
name directly (`from ui.dialogs import show_person_info`), so every
public name is re-exported here at package level.
"""
from ui.dialogs.yes_no import ask_yes_no
from ui.dialogs.text_input import ask_integer, ask_multiline_string, ask_string
from ui.dialogs.message_box import (
    _KIND_ACCENTS,
    show_message,
    show_info,
    show_success,
    show_warning,
    show_error,
)
from ui.dialogs.person_info import show_person_info
