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


def list_box(master, height, *, multiple=False):
    """A list box with a vertical scrollbar. Returns (frame, box)."""
    frame = ttk.Frame(master)
    box = tk.Listbox(frame, height=height, exportselection=False, activestyle="none",
                     selectmode="extended" if multiple else "browse")
    bar = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=bar.set)
    box.pack(side="left", fill="both", expand=True)
    bar.pack(side="right", fill="y")
    return frame, box


def text_box(master, height, width=30):
    """A word-wrapped text box with a vertical scrollbar, its own Ctrl+Z / Ctrl+Y
    undo and redo, and a bottom edge that drags to show more or fewer lines.
    Returns (frame, box)."""
    frame = ttk.Frame(master)
    frame.columnconfigure(0, weight=1)
    box = tk.Text(frame, height=height, width=width, wrap="word", undo=True, maxundo=-1)
    bar = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=bar.set)
    box.grid(row=0, column=0, sticky="nsew")
    bar.grid(row=0, column=1, sticky="ns")
    grip = ttk.Frame(frame, height=8, cursor="sb_v_double_arrow")
    grip.grid(row=1, column=0, columnspan=2, sticky="ew")
    line = ttk.Separator(grip, orient="horizontal", cursor="sb_v_double_arrow")
    line.place(relx=0, rely=0.5, relwidth=1)

    def step(method):
        # "break" keeps the box's own bindings and the editor's map undo from also running.
        try:
            method()
        except tk.TclError:
            pass  # Nothing to undo or redo.
        return "break"

    for sequence, method in (("<Control-z>", box.edit_undo), ("<Control-y>", box.edit_redo),
                             ("<Control-Z>", box.edit_redo)):
        box.bind(sequence, lambda _e, method=method: step(method))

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
    """Replace a text box's text; Ctrl+Z will not bring back the old text."""
    box.delete("1.0", "end")
    box.insert("1.0", text)
    box.edit_reset()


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
