"""Widgets the editor's tabs and windows share: list boxes, text boxes, button rows, and ChoiceBox.

ChoiceBox is a dropdown that can also be typed in. Typing fills in the first
choice that starts with the text. Enter, Tab or leaving the box takes the best match: the same text, else the first choice
that starts with it, else the first that contains it. Text that matches no
choice goes back to the last one, as does Escape. Opening the list after
typing shows only the choices that contain the text.

Only a listed choice (or a value set from code) ever reaches the box's
variable, get() or <<ComboboxSelected>>.

A free box (free=True) also takes text that is no choice, such as the name of
a new state. It suggests choices the same way, but keeps the text as shown;
Delete drops a suggested ending.
"""

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk


def list_box(master, height, *, multiple=False, toggle=False):
    """A list box with a vertical scrollbar. Returns (frame, box). `multiple` selects several
    with Ctrl or Shift; with `toggle` each click picks or unpicks one."""
    frame = ttk.Frame(master)
    box = tk.Listbox(frame, height=height, exportselection=False, activestyle="none",
                     selectmode="multiple" if toggle else "extended" if multiple else "browse")
    bar = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=bar.set)
    box.pack(side="left", fill="both", expand=True)
    bar.pack(side="right", fill="y")
    return frame, box


def text_box(master, height, width=30):
    """A word-wrapped text box with a vertical scrollbar and a bottom edge that
    drags to show more or fewer lines. Returns (frame, box)."""
    frame = ttk.Frame(master)
    frame.columnconfigure(0, weight=1)
    box = tk.Text(frame, height=height, width=width, wrap="word")
    bar = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=bar.set)
    box.grid(row=0, column=0, sticky="nsew")
    bar.grid(row=0, column=1, sticky="ns")
    grip = ttk.Frame(frame, height=8, cursor="sb_v_double_arrow")
    grip.grid(row=1, column=0, columnspan=2, sticky="ew")
    line = ttk.Separator(grip, orient="horizontal", cursor="sb_v_double_arrow")
    line.place(relx=0, rely=0.5, relwidth=1)
    drag = {}

    def press(event):
        drag.update(y=event.y_root, lines=int(box.cget("height")),
                    line_height=tkfont.Font(font=box.cget("font")).metrics("linespace"))

    def motion(event):
        if drag:
            lines = drag["lines"] + round((event.y_root - drag["y"]) / drag["line_height"])
            box.configure(height=max(2, lines))

    for widget in (grip, line):
        widget.bind("<ButtonPress-1>", press)
        widget.bind("<B1-Motion>", motion)
    return frame, box


def set_text(box, text):
    """Replace a text box's text."""
    box.delete("1.0", "end")
    box.insert("1.0", text)


# --- Undo and redo in every text field ---------------------------------------

# A field's own undo bindings run before its class bindings and the editor's map undo.
UNDO_TAG = "TextUndo"
# Per field: "states" (texts), "index" (the current one), "typing" (in a run of letters),
# "push" (the next change starts a new step).
_history = {}


def _text(field):
    return field.get("1.0", "end-1c") if isinstance(field, tk.Text) else field.get()


def _show_text(field, text):
    if isinstance(field, tk.Text):
        field.delete("1.0", "end")
        field.insert("1.0", text)
    else:
        field.delete(0, "end")
        field.insert(0, text)
        field.icursor("end")


def _current(field):
    """The field's history, started over when code changed its text since the last step."""
    text = _text(field)
    history = _history.get(str(field))
    if history is None or history["states"][history["index"]] != text:
        history = _history[str(field)] = {"states": [text], "index": 0, "typing": False, "push": True}
    return history


def _before_key(event):
    history = _current(event.widget)
    typed = bool(event.char) and event.char.isprintable() and not event.state & 0x4  # Control
    letter = typed and not event.char.isspace()
    # A word and the space before it are one step; anything else starts a new one.
    history["push"] = not (letter and history["typing"])
    history["typing"] = typed
    event.widget.after_idle(_after_key, event.widget)


def _after_key(field):
    history = _history.get(str(field))
    if history is None or not field.winfo_exists():
        return
    text = _text(field)
    states, index = history["states"], history["index"]
    if text == states[index]:
        return
    if history["push"] or index == 0:
        del states[index + 1:]
        states.append(text)
        history["index"] = len(states) - 1
        history["push"] = False
    else:
        del states[index + 1:]
        states[index] = text


def _step(event, offset):
    history = _current(event.widget)
    index = history["index"] + offset
    if 0 <= index < len(history["states"]):
        history["index"] = index
        history["typing"] = False
        _show_text(event.widget, history["states"][index])
    return "break"


def _focus_in(event):
    field = event.widget
    if isinstance(field, (ttk.Entry, tk.Text)) and UNDO_TAG not in field.bindtags():
        tags = list(field.bindtags())
        tags.insert(tags.index(field.winfo_class()), UNDO_TAG)
        field.bindtags(tuple(tags))


def install_undo(root):
    """Ctrl+Z undoes and Ctrl+Y or Ctrl+Shift+Z redoes typing in every entry, spinbox,
    choice box and text box, instead of the editor's map undo."""
    root.bind_class(UNDO_TAG, "<KeyPress>", _before_key)
    root.bind_class(UNDO_TAG, "<Control-z>", lambda e: _step(e, -1))
    root.bind_class(UNDO_TAG, "<Control-y>", lambda e: _step(e, 1))
    root.bind_class(UNDO_TAG, "<Control-Z>", lambda e: _step(e, 1))
    root.bind_class(UNDO_TAG, "<Destroy>", lambda e: _history.pop(str(e.widget), None))
    root.bind_all("<FocusIn>", _focus_in, add="+")


def fill(box, lines):
    box.delete(0, "end")
    for line in lines:
        box.insert("end", line)


def selected(box):
    """The index of a list box's first selected row, or None."""
    selection = box.curselection()
    return selection[0] if selection else None


def buttons(master, *specs):
    """A row of (text, command) buttons."""
    frame = ttk.Frame(master)
    for text, command in specs:
        ttk.Button(frame, text=text, command=command).pack(side="left", padx=(0, 4))
    return frame


# ChoiceBox's own bindings run before the ones code adds to each box.
BIND_TAG = "ChoiceBox"


class ChoiceBox(ttk.Combobox):
    def __init__(self, master, *, values=(), textvariable=None, free=False, **options):
        options.pop("state", None)
        self._free = free
        self._typed = tk.StringVar(master)
        super().__init__(master, textvariable=self._typed, values=list(values),
                         postcommand=self._narrow, **options)
        self._choices = list(values)
        self._variable = textvariable
        self._value = ""
        self._list_open = False
        if textvariable is not None:
            textvariable.trace_add("write", lambda *_: self._show(textvariable.get()))
            self._show(textvariable.get())
        self.bindtags((BIND_TAG,) + self.bindtags())
        if not self.bind_class(BIND_TAG):
            for sequence, method in (("<KeyPress>", "_key"), ("<Return>", "commit"),
                                     ("<KP_Enter>", "commit"), ("<FocusOut>", "_focus_out"),
                                     ("<FocusIn>", "_focus_in"), ("<Escape>", "_revert"),
                                     ("<<ComboboxSelected>>", "_picked")):
                self.bind_class(BIND_TAG, sequence,
                                lambda e, method=method: getattr(e.widget, method)(e)
                                if isinstance(e.widget, ChoiceBox) else None)

    # --- What code sees ---------------------------------------------------

    def configure(self, cnf=None, **options):
        options.update(cnf or {})
        if "values" in options:
            self._choices = list(options["values"])
        if options.get("state") == "readonly":
            options["state"] = "normal"
        return super().configure(**options)

    config = configure

    def __setitem__(self, key, value):
        self.configure({key: value})

    def get(self):
        """The choice the text stands for, even before it is committed."""
        match = self._match(self._typed.get())
        return self._value if match is None else match

    def set(self, value):
        self._choose(value)

    # --- Typing -------------------------------------------------------------

    def _match(self, text):
        typed, text = text.strip(), text.strip().lower()
        if self._free:
            return next((choice for choice in self._choices if str(choice).lower() == text), typed)
        if not text:
            return "" if "" in self._choices else None
        for test in (str.__eq__, str.startswith, str.__contains__):
            for choice in self._choices:
                if test(str(choice).lower(), text):
                    return choice
        return None

    def _key(self, event):
        # The box takes the character after this binding runs.
        if event.char and event.char.isprintable():
            self.after_idle(self._complete)

    def _complete(self):
        """Fill in the rest of the first choice that starts with what was typed."""
        text = self._typed.get()
        if self.index("insert") != len(text):
            return
        lower = text.lower()
        choice = next((str(c) for c in self._choices if str(c).lower().startswith(lower)), None)
        if choice and len(choice) > len(text):
            self._typed.set(choice)
            self.icursor(len(text))
            self.selection_range(len(text), "end")

    def commit(self, _event=None):
        match = self._match(self._typed.get())
        changed = match is not None and match != self._value
        self._choose(self._value if match is None else match)
        if changed:
            try:
                self.event_generate("<<ComboboxSelected>>")
            except tk.TclError:
                pass  # The box closed with its window.

    def _revert(self, _event=None):
        self._typed.set(self._value)
        self.icursor("end")

    def _narrow(self):
        """The list shows every choice, or only those that contain typed text."""
        self._list_open = True
        text = self._typed.get()
        if self.selection_present():
            # A suggested ending is not part of what was typed.
            text = text[:self.index("sel.first")]
        text = text.strip().lower()
        if text and self._typed.get() != self._value:
            shown = [c for c in self._choices if text in str(c).lower()] or self._choices
        else:
            shown = self._choices
        super().configure(values=shown)

    def _focus_out(self, _event):
        # Opening the list takes the focus; that is not leaving the box.
        if not self._list_open:
            self.commit()

    def _focus_in(self, _event):
        self._list_open = False

    def _picked(self, _event):
        self._list_open = False
        self._choose(self._typed.get())

    def _choose(self, value):
        self._value = value
        self._typed.set(value)
        if self._variable is not None and self._variable.get() != value:
            self._variable.set(value)

    def _show(self, value):
        """The variable changed from outside."""
        self._value = value
        self._typed.set(value)
