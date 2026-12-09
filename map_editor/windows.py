"""Editor windows: a country's research, focus tree, generals and scripted events,
and the scenario's game rules and global rules.

Each window edits a copy and writes it back with Apply as one undo step. The
rule tables (event conditions and actions, focus conditions and effects) come
from the game itself, so the editor offers exactly what the game runs. The
game modules are imported as a library; no pygame window opens.
"""

import copy
import os
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk
import uuid

import data.constants as c
from PIL import Image, ImageTk

from data import queries
from data import starting_defaults
from map_editor import widgets
from map_editor.widgets import ChoiceBox
from map_editor.world import DELETE, encode_image
from map_logic import focus_trees, scenario_options
from map_logic.ai import scripted_events
from map_logic.diplomacy import global_rules

TRIGGER_TYPES = ("AI Only", "Player Only", "Both")
# The Generals window's portrait choice for none of the files.
DEFAULT_PORTRAIT = "(default)"
# Requests an event can answer with "Received Action".
RECEIVED_ACTIONS = ("FACTION_INVITE", "JOIN_FACTION_REQ", "REQ_MILITARY_ACCESS", "WHITE_PEACE")
# Operators and the value hint for each kind of event condition.
CONDITION_FIELDS = {
    "country": (["=="], "Country"),
    "countries": (["=="], "Countries, comma separated"),
    "country_or_self": (["=="], "Country, or blank for this country"),
    "count": (scripted_events.NUMERIC_OPS, "Number"),
    "random": (scripted_events.RANDOM_OPS, "0.00 - 1.00"),
    "received_action": (list(RECEIVED_ACTIONS), "Sending country"),
    "none": (["=="], ""),
    "compare_countries": (["==", "!="], "Countries, comma separated"),
    "compare_tiles": (["==", "!="], "Province IDs, comma separated"),
}
VARIABLE_TYPES = ("int", "double", "string")
NUMBER_FIELDS = scenario_options.NUMBER_MINIMUMS
FOCUS_CELL = (170, 80)
FOCUS_NODE = (150, 50)
FOCUS_LISTS = (("conditions", "Conditions", scenario_options.CONDITIONS),
               ("start_effects", "Effects when started", scenario_options.REWARDS),
               ("effects", "Effects when completed", scenario_options.REWARDS))


def move_item(items, index, offset):
    """Return a copy of `items` with one entry moved, and its new index."""
    target = index + offset
    if index is None or not 0 <= target < len(items):
        return items, index
    items = list(items)
    items[index], items[target] = items[target], items[index]
    return items, target


def _province_text(ids):
    return ", ".join(str(i) for i in ids)


def _parse_ids(text):
    ids = []
    for part in text.split(","):
        part = part.strip()
        if part:
            ids.append(int(part))
    return ids


def describe_rule(rule, parameters):
    """One line for a stored rule, in the game's own wording."""
    values = {}
    for field in rule.fields:
        value = (parameters or {}).get(field)
        if field == "provinces":
            value = _province_text(value or [])
        elif field in ("must_control", "require_leader"):
            value = {"must_control": ("Must Control", "Any Owner"),
                     "require_leader": ("Leader Only", "Any Member")}[field][value is False]
        elif value is None and field in ("country", "source_country", "unit_type"):
            value = "Any"
        elif field == "request":
            value = scenario_options.DIPLOMATIC_ACTIONS.get(value, value)
        values[field] = value
    try:
        return rule.description.format(**values)
    except (KeyError, IndexError):
        return rule.label


class Window(tk.Toplevel):
    """A window tied to the editor; it closes when another map opens."""

    def __init__(self, app, title):
        super().__init__(app.root)
        self.app = app
        self.title(title)
        self.transient(app.root)
        app.windows.append(self)
        self.bind("<Destroy>", lambda e: e.widget is self and self in app.windows and app.windows.remove(self))

    def apply_changes(self, changes):
        self.app.edit(changes, reload_forms=True)


class Dialog(tk.Toplevel):
    """A form that returns its value from run(), or None when cancelled. It
    does not block the map, so provinces can be picked while it is open."""

    def __init__(self, parent, app, title):
        super().__init__(parent)
        self.app = app
        self.title(title)
        self.transient(parent)
        self.result = None
        self.body = ttk.Frame(self, padding=8)
        self.body.pack(fill="both", expand=True)
        self.body.columnconfigure(1, weight=1)
        bottom = ttk.Frame(self, padding=(8, 0, 8, 8))
        bottom.pack(fill="x")
        ttk.Button(bottom, text="OK", command=self._ok).pack(side="right")
        ttk.Button(bottom, text="Cancel", command=self.destroy).pack(side="right", padx=4)

    def run(self):
        self.wait_window(self)
        return self.result

    def _ok(self):
        try:
            self.result = self.read()
        except ValueError as error:
            messagebox.showerror(self.title(), str(error), parent=self)
            return
        self.destroy()

    def read(self):
        raise NotImplementedError


class RuleFields:
    """Widgets for the parameters of one game rule (scenario_options.Rule)."""

    def __init__(self, master, app, rule, parameters, first_row):
        self.app, self.rule = app, rule
        self.widgets = {}
        parameters = parameters or {}
        world = app.world
        countries = app.country_names()
        for row, field in enumerate(rule.fields, start=first_row):
            label = scenario_options.FIELD_LABELS.get(field, field)
            ttk.Label(master, text=label).grid(row=row, column=0, sticky="w", pady=2)
            value = parameters.get(field)
            any_allowed = scenario_options.allows_any(rule, field)
            if field in ("must_control", "require_leader"):
                var = tk.BooleanVar(value=value is not False)
                widget = ttk.Checkbutton(master, variable=var)
                widget.var = var
            elif field in NUMBER_FIELDS:
                widget = ttk.Spinbox(master, from_=NUMBER_FIELDS[field], to=10 ** 9, width=12)
                widget.set(value if value is not None else NUMBER_FIELDS[field])
            elif field == "provinces":
                widget = ProvinceIdsEntry(master, app, value or [])
            else:
                choices = {
                    "technology": sorted(world.tech_tree),
                    "operator": list(scenario_options.COMPARISON_OPERATORS),
                    "country": countries, "source_country": countries,
                    "unit_type": sorted(world.unit_library),
                    "building": world.building_names,
                    "resource": list(c.ECON_RESOURCE_KEYS),
                    "stat": list(c.NATIONAL_MODIFIER_STATS),
                    "variable": [v["name"] for v in world.meta.get("script_variables", [])],
                    "operation": list(scenario_options.VARIABLE_MATH_OPERATORS),
                    "request": list(scenario_options.DIPLOMATIC_ACTIONS),
                }.get(field)
                if choices is None:
                    widget = ttk.Entry(master)
                    widget.insert(0, "" if value is None else str(value))
                    if field == "date":
                        ttk.Label(master, text="YYYY-MM-DD", foreground="#666").grid(row=row, column=2, sticky="w")
                else:
                    if any_allowed:
                        choices = ["(Any)"] + choices
                    # The variable's name stays free text.
                    widget = (ttk.Combobox if field == "variable" else ChoiceBox)(master, values=choices)
                    widget.set("(Any)" if value is None and any_allowed else (value or (choices[0] if choices else "")))
            widget.grid(row=row, column=1, sticky="ew", pady=2)
            self.widgets[field] = widget

    def read(self):
        parameters = {}
        for field, widget in self.widgets.items():
            if field in ("must_control", "require_leader"):
                parameters[field] = widget.var.get()
            elif field in NUMBER_FIELDS:
                try:
                    parameters[field] = int(widget.get())
                except ValueError:
                    raise ValueError(f"{scenario_options.FIELD_LABELS[field]} must be a whole number.") from None
            elif field == "provinces":
                parameters[field] = widget.ids()
            else:
                value = widget.get()
                parameters[field] = None if value == "(Any)" else value
        scenario_options.validate_parameters(self.rule, parameters)
        return parameters


class ProvinceIdsEntry(ttk.Frame):
    """Comma-separated province IDs, with a button that adds the province
    selected on the map."""

    def __init__(self, master, app, ids):
        super().__init__(master)
        self.app = app
        self.entry = ttk.Entry(self)
        self.entry.insert(0, _province_text(ids))
        self.entry.pack(side="left", fill="x", expand=True)
        ttk.Button(self, text="Add selected", command=self._add_selected).pack(side="left", padx=(4, 0))

    def _add_selected(self):
        province = self.app.selected_province()
        if province is None:
            messagebox.showinfo("Provinces", "Select a province on the map first.", parent=self)
            return
        ids = self.ids_or_empty()
        if province["id"] not in ids:
            self.entry.delete(0, "end")
            self.entry.insert(0, _province_text(ids + [province["id"]]))

    def ids_or_empty(self):
        try:
            return _parse_ids(self.entry.get())
        except ValueError:
            return []

    def ids(self):
        try:
            return _parse_ids(self.entry.get())
        except ValueError:
            raise ValueError("Province IDs must be whole numbers separated by commas.") from None

    def get(self):
        return self.entry.get()


class RuleDialog(Dialog):
    """Pick a rule kind and fill in its parameters; returns {"kind": ..., **parameters}."""

    def __init__(self, parent, app, title, rules, entry):
        super().__init__(parent, app, title)
        self.rules = rules
        self.labels = {rule.label: kind for kind, rule in rules.items()}
        self.parameters = {key: value for key, value in (entry or {}).items() if key != "kind"}
        ttk.Label(self.body, text="Kind").grid(row=0, column=0, sticky="w", pady=2)
        self.kind = ChoiceBox(self.body, values=list(self.labels), width=34)
        kind = (entry or {}).get("kind", next(iter(rules)))
        self.kind.set(rules[kind].label if kind in rules else "")
        self.kind.grid(row=0, column=1, sticky="ew", pady=2)
        self.kind.bind("<<ComboboxSelected>>", lambda e: self._build(None))
        self.fields_frame = ttk.Frame(self.body)
        self.fields_frame.grid(row=1, column=0, columnspan=3, sticky="nsew")
        self.fields_frame.columnconfigure(1, weight=1)
        self._build(self.parameters)

    def _build(self, parameters):
        for child in self.fields_frame.winfo_children():
            child.destroy()
        kind = self.labels.get(self.kind.get())
        self.fields = RuleFields(self.fields_frame, self.app, self.rules[kind], parameters, 0) if kind else None

    def read(self):
        kind = self.labels.get(self.kind.get())
        if kind is None:
            raise ValueError("Choose a kind.")
        return {"kind": kind, **self.fields.read()}


# --- Research ------------------------------------------------------------------

class ResearchWindow(Window):
    def __init__(self, app, country):
        super().__init__(app, f"Research - {country}")
        self.country = country
        world = app.world
        research = world.nations[country].get("research", {})
        self.geometry(f"{round(560 * app.scale)}x{round(700 * app.scale)}")

        canvas = tk.Canvas(self, highlightthickness=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        inner = ttk.Frame(canvas, padding=8)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window(0, 0, window=inner, anchor="nw")
        canvas.bind_all("<MouseWheel>", lambda e: canvas.winfo_exists() and canvas.yview_scroll(
            -1 if e.delta > 0 else 1, "units"), add="+")
        bottom = widgets.buttons(self, ("Apply", self._apply), ("All to 0", lambda: self._set_all(0)),
                          ("All to max", lambda: self._set_all(None)), ("Close", self.destroy))
        bottom.pack(side="bottom", fill="x", padx=8, pady=8)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        self.spinboxes = {}
        row = 0
        by_category = {}
        for tech, entry in world.tech_tree.items():
            by_category.setdefault(entry.get("category", "OTHER"), []).append(tech)
        for category, techs in by_category.items():
            ttk.Label(inner, text=category.replace("_", " ").title(), font=("Segoe UI", 10, "bold")).grid(
                row=row, column=0, columnspan=3, sticky="w", pady=(8, 2))
            row += 1
            for tech in techs:
                entry = world.tech_tree[tech]
                maximum = int(entry.get("max_lvl", 1))
                ttk.Label(inner, text=tech.replace("_", " ").title()).grid(row=row, column=0, sticky="w")
                name = ttk.Label(inner, foreground="#555", width=34)
                spinbox = ttk.Spinbox(inner, from_=0, to=maximum, width=5,
                                      command=lambda t=tech, n=name: self._show_name(t, n))
                spinbox.set(research.get(tech, 0))
                spinbox.bind("<KeyRelease>", lambda e, t=tech, n=name: self._show_name(t, n))
                spinbox.grid(row=row, column=1, padx=6)
                name.grid(row=row, column=2, sticky="w")
                self.spinboxes[tech] = spinbox
                self._show_name(tech, name)
                row += 1

    def _show_name(self, tech, label):
        level = self.spinboxes[tech].get()
        names = self.app.world.tech_tree[tech].get("level_names", {})
        label.configure(text=names.get(level, "Not researched" if level == "0" else ""))

    def _set_all(self, value):
        for tech, spinbox in self.spinboxes.items():
            spinbox.set(self.app.world.tech_tree[tech].get("max_lvl", 1) if value is None else value)

    def _apply(self):
        record = self.app.world.nations.get(self.country)
        if record is None:
            return
        research = dict(record.get("research", {}))
        for tech, spinbox in self.spinboxes.items():
            try:
                research[tech] = int(spinbox.get())
            except ValueError:
                messagebox.showerror(self.title(), f"{tech}: the level must be a whole number.", parent=self)
                return
        self.apply_changes([(record, "research", research)])


# --- Focus trees -------------------------------------------------------------------

class FocusTreeWindow(Window):
    """Edit a country's own focus tree, or the default tree that countries
    without one use. Without a country it edits the default tree."""

    def __init__(self, app, country=None):
        super().__init__(app, f"Focus tree - {country}" if country else "Default focus tree")
        self.country = country
        self.geometry(f"{round(1300 * app.scale)}x{round(800 * app.scale)}")
        own = country is not None and app.world.nations[country].get("focus_tree")
        self.which = tk.StringVar(value="country" if own else "default")
        self.selected = None
        self._drag = None

        top = ttk.Frame(self, padding=(8, 8, 8, 0))
        top.pack(fill="x")
        if country is None:
            ttk.Label(top, text="Every country without a focus tree of its own uses this tree.").pack(side="left")
        else:
            ttk.Radiobutton(top, text=f"{country}'s own tree", value="country", variable=self.which,
                            command=self._load).pack(side="left")
            ttk.Radiobutton(top, text="Default tree (countries without their own)", value="default",
                            variable=self.which, command=self._load).pack(side="left", padx=12)
            ttk.Button(top, text="Copy default tree into this country", command=self._copy_default).pack(side="left")
            ttk.Button(top, text="Remove this country's tree", command=self._remove_own).pack(side="left", padx=4)

        bottom = widgets.buttons(self, ("Add focus", self._add_node), ("Delete focus", self._delete_node),
                          ("Apply", self._apply), ("Close", self.destroy))
        bottom.pack(side="bottom", fill="x", padx=8, pady=8)

        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=8, pady=8)
        canvas_frame = ttk.Frame(panes)
        self.canvas = tk.Canvas(canvas_frame, background="#2a2d36", highlightthickness=0)
        x_bar = ttk.Scrollbar(canvas_frame, orient="horizontal", command=self.canvas.xview)
        y_bar = ttk.Scrollbar(canvas_frame, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(xscrollcommand=x_bar.set, yscrollcommand=y_bar.set)
        x_bar.pack(side="bottom", fill="x")
        y_bar.pack(side="right", fill="y")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self._press)
        self.canvas.bind("<B1-Motion>", self._motion)
        self.canvas.bind("<ButtonRelease-1>", self._release)
        panes.add(canvas_frame, weight=1)

        form = ttk.Frame(panes, padding=6, width=round(380 * app.scale))
        form.columnconfigure(1, weight=1)
        panes.add(form, weight=0)
        self.name = ttk.Entry(form)
        self.days = ttk.Spinbox(form, from_=1, to=3650, width=8)
        self.priority = ttk.Spinbox(form, from_=-1000, to=1000, width=8)
        self.mode = ChoiceBox(form, values=list(focus_trees.PREREQUISITE_MODES), width=8)
        for row, (label, widget) in enumerate((("Name", self.name), ("Days", self.days),
                                               ("AI priority", self.priority), ("Prerequisites", self.mode))):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=2)
            widget.grid(row=row, column=1, sticky="ew" if widget is self.name else "w", pady=2)
        ttk.Label(form, text="Description").grid(row=4, column=0, sticky="nw")
        self.description = tk.Text(form, height=3, width=30, wrap="word")
        self.description.grid(row=4, column=1, sticky="ew", pady=2)
        ttk.Label(form, text="Requires").grid(row=5, column=0, sticky="nw")
        frame, self.prerequisites = widgets.list_box(form, 4, multiple=True)
        frame.grid(row=5, column=1, sticky="ew", pady=2)
        ttk.Label(form, text="Excludes").grid(row=6, column=0, sticky="nw")
        frame, self.exclusive = widgets.list_box(form, 4, multiple=True)
        frame.grid(row=6, column=1, sticky="ew", pady=2)
        self.rule_lists = {}
        row = 7
        for field, title, rules in FOCUS_LISTS:
            ttk.Label(form, text=title, font=("Segoe UI", 9, "bold")).grid(row=row, column=0, columnspan=2,
                                                                         sticky="w", pady=(6, 0))
            frame, box = widgets.list_box(form, 3)
            frame.grid(row=row + 1, column=0, columnspan=2, sticky="ew")
            widgets.buttons(form, ("Add", lambda f=field, r=rules: self._edit_rule(f, r, None)),
                     ("Edit", lambda f=field, r=rules: self._edit_rule(f, r, widgets.selected(self.rule_lists[f]))),
                     ("Remove", lambda f=field: self._remove_rule(f))).grid(row=row + 2, column=0, columnspan=2,
                                                                          sticky="w", pady=(2, 0))
            self.rule_lists[field] = box
            row += 3
        self._load()

    # Tree storage

    def _record(self):
        return self.app.world.nations.get(self.country)

    def _stored_tree(self):
        if self.which.get() == "country":
            return (self._record() or {}).get("focus_tree") or {}
        return self.app.world.meta.get("default_focus_tree") or {}

    def _load(self):
        self.tree = copy.deepcopy(self._stored_tree())
        self.selected = next(iter(self.tree), None)
        self._load_form()
        self._draw()

    def _copy_default(self):
        self.which.set("country")
        self.tree = copy.deepcopy(self.app.world.meta.get("default_focus_tree") or {})
        self.selected = next(iter(self.tree), None)
        self._load_form()
        self._draw()

    def _remove_own(self):
        record = self._record()
        if record is not None and messagebox.askyesno(self.title(), f"Remove {self.country}'s own focus tree? "
                                                      "It will use the default tree.", parent=self):
            self.apply_changes([(record, "focus_tree", DELETE)])
            self.which.set("default")
            self._load()

    def _apply(self):
        self._store_form()
        try:
            focus_trees.validate_tree(self.tree)
        except ValueError as error:
            messagebox.showerror(self.title(), str(error), parent=self)
            return
        tree = copy.deepcopy(self.tree)
        if self.which.get() == "country":
            self.apply_changes([(self._record(), "focus_tree", tree or DELETE)])
        else:
            self.apply_changes([(self.app.world.meta, "default_focus_tree", tree)])

    # Nodes

    def _add_node(self):
        self._store_form()
        taken = {tuple(node.get("position", [0, 0])) for node in self.tree.values()}
        x, y = self.tree[self.selected].get("position", [0, 0]) if self.selected in self.tree else (0, -1)
        y += 1
        while (x, y) in taken:
            x += 1
        node_id = uuid.uuid4().hex
        node = {"name": "New focus", "days": 30, "position": [x, y]}
        if self.selected in self.tree:
            node["prerequisites"] = [self.selected]
        self.tree[node_id] = node
        self.selected = node_id
        self._load_form()
        self._draw()

    def _delete_node(self):
        if self.selected not in self.tree:
            return
        del self.tree[self.selected]
        for node in self.tree.values():
            for field in ("prerequisites", "exclusive"):
                if self.selected in node.get(field, []):
                    node[field] = [target for target in node[field] if target != self.selected]
                    if not node[field]:
                        del node[field]
        self.selected = next(iter(self.tree), None)
        self._load_form()
        self._draw()

    def _others(self):
        return [node_id for node_id in self.tree if node_id != self.selected]

    def _load_form(self):
        node = self.tree.get(self.selected)
        for entry in (self.name,):
            entry.delete(0, "end")
        self.description.delete("1.0", "end")
        others = self._others()
        widgets.fill(self.prerequisites, [self.tree[i]["name"] for i in others])
        widgets.fill(self.exclusive, [self.tree[i]["name"] for i in others])
        if node is None:
            for box in self.rule_lists.values():
                widgets.fill(box, [])
            return
        self.name.insert(0, node.get("name", ""))
        self.description.insert("1.0", node.get("description", ""))
        self.days.set(node.get("days", 30))
        self.priority.set(node.get("priority", 0))
        self.mode.set(node.get("prerequisite_mode", "all"))
        for field, box in (("prerequisites", self.prerequisites), ("exclusive", self.exclusive)):
            for position, other in enumerate(others):
                if other in node.get(field, []):
                    box.selection_set(position)
        for field, _title, rules in FOCUS_LISTS:
            widgets.fill(self.rule_lists[field], [describe_rule(rules[entry["kind"]], entry) if entry.get("kind") in rules
                                           else str(entry) for entry in node.get(field, [])])

    def _store_form(self):
        node = self.tree.get(self.selected)
        if node is None:
            return
        node["name"] = self.name.get().strip() or node.get("name", "Focus")
        description = self.description.get("1.0", "end").strip()
        if description:
            node["description"] = description
        else:
            node.pop("description", None)
        for field, widget, default in (("days", self.days, 30), ("priority", self.priority, 0)):
            try:
                value = int(widget.get())
            except ValueError:
                value = default
            if field == "priority" and value == 0:
                node.pop("priority", None)
            else:
                node[field] = value
        if self.mode.get() == "any":
            node["prerequisite_mode"] = "any"
        else:
            node.pop("prerequisite_mode", None)
        others = self._others()
        for field, box in (("prerequisites", self.prerequisites), ("exclusive", self.exclusive)):
            chosen = [others[i] for i in box.curselection()]
            if chosen:
                node[field] = chosen
            else:
                node.pop(field, None)

    def _edit_rule(self, field, rules, index):
        node = self.tree.get(self.selected)
        if node is None:
            return
        self._store_form()
        entries = list(node.get(field, []))
        current = entries[index] if index is not None else None
        result = RuleDialog(self, self.app, "Focus rule", rules, current).run()
        if result is None:
            return
        if index is None:
            entries.append(result)
        else:
            entries[index] = result
        node[field] = entries
        self._load_form()

    def _remove_rule(self, field):
        node = self.tree.get(self.selected)
        index = widgets.selected(self.rule_lists[field])
        if node is None or index is None:
            return
        self._store_form()
        node[field] = [entry for i, entry in enumerate(node.get(field, [])) if i != index]
        if not node[field]:
            del node[field]
        self._load_form()

    # Canvas

    def _node_box(self, node):
        x, y = node.get("position", [0, 0])
        scale = self.app.scale
        left = (40 + x * FOCUS_CELL[0]) * scale
        top = (40 + y * FOCUS_CELL[1]) * scale
        return left, top, left + FOCUS_NODE[0] * scale, top + FOCUS_NODE[1] * scale

    def _draw(self):
        canvas = self.canvas
        canvas.delete("all")
        for node_id, node in self.tree.items():
            left, top, right, bottom = self._node_box(node)
            dash = (4, 3) if node.get("prerequisite_mode") == "any" else None
            for target in node.get("prerequisites", []):
                if target in self.tree:
                    t_left, _t_top, t_right, t_bottom = self._node_box(self.tree[target])
                    canvas.create_line((t_left + t_right) / 2, t_bottom, (left + right) / 2, top,
                                       fill="#c8c8c8", width=2, dash=dash)
            for target in node.get("exclusive", []):
                if target in self.tree:
                    t_left, t_top, t_right, t_bottom = self._node_box(self.tree[target])
                    canvas.create_line((t_left + t_right) / 2, (t_top + t_bottom) / 2,
                                       (left + right) / 2, (top + bottom) / 2, fill="#e05050", width=2)
        for node_id, node in self.tree.items():
            left, top, right, bottom = self._node_box(node)
            selected = node_id == self.selected
            canvas.create_rectangle(left, top, right, bottom, fill="#4b6584" if selected else "#3a3f4b",
                                    outline="white" if selected else "#8a8f9b", width=2, tags=("node", node_id))
            scale = self.app.scale
            canvas.create_text((left + right) / 2, (top + bottom) / 2 - 7 * scale, text=node.get("name", ""),
                               fill="white", width=(FOCUS_NODE[0] - 8) * scale, tags=("node", node_id))
            canvas.create_text((left + right) / 2, bottom - 9 * scale, text=f"{node.get('days', 30)}d",
                               fill="#b0b0b0", font=("Segoe UI", 8), tags=("node", node_id))
        region = canvas.bbox("all") or (0, 0, 0, 0)
        canvas.configure(scrollregion=(0, 0, region[2] + 60, region[3] + 60))

    def _node_at(self, event):
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        for item in reversed(self.canvas.find_overlapping(x, y, x, y)):
            tags = [tag for tag in self.canvas.gettags(item) if tag in self.tree]
            if tags:
                return tags[0]
        return None

    def _press(self, event):
        node_id = self._node_at(event)
        if node_id is None:
            return
        if node_id != self.selected:
            self._store_form()
            self.selected = node_id
            self._load_form()
            self._draw()
        self._drag = (node_id, self.canvas.canvasx(event.x), self.canvas.canvasy(event.y))

    def _motion(self, event):
        if self._drag:
            node_id, x, y = self._drag
            new_x, new_y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
            self.canvas.move(node_id, new_x - x, new_y - y)
            self._drag = (node_id, new_x, new_y)

    def _release(self, event):
        if not self._drag:
            return
        node_id = self._drag[0]
        self._drag = None
        scale = self.app.scale
        x = round((self.canvas.canvasx(event.x) / scale - 40 - FOCUS_NODE[0] / 2) / FOCUS_CELL[0])
        y = round((self.canvas.canvasy(event.y) / scale - 40 - FOCUS_NODE[1] / 2) / FOCUS_CELL[1])
        taken = {tuple(node.get("position", [0, 0])) for other, node in self.tree.items() if other != node_id}
        if (x, y) not in taken:
            self.tree[node_id]["position"] = [x, y]
        self._draw()


# --- Scripted events -------------------------------------------------------------------

def describe_condition(index, condition):
    definition = scripted_events.CONDITIONS.get(condition.get("type"))
    prefix = "IF" if index == 0 else condition.get("chain", "AND")
    if definition and definition.option:
        return f"{prefix} {describe_rule(definition.option, condition.get('rule_parameters'))}"
    variable = f" {condition['variable']}" if condition.get("variable") else ""
    value = condition.get("value", "")
    return f"{prefix} {condition.get('type')}{variable} {condition.get('operator', '==')} {value}".rstrip()


def describe_action(action):
    definition = scripted_events.ACTIONS.get(action.get("type"))
    if definition is None:
        return f"{action.get('type')} (not a game action)"
    if definition.option:
        return describe_rule(definition.option, action.get("rule_parameters"))
    parts = [action.get("type")]
    if action.get("target") not in (None, "", "None"):
        parts.append(f"-> {action['target']}")
    if definition.field == "variable":
        parts.append(f"{action.get('unit_type', 'Set')} {action.get('message', '')}")
    elif definition.field == "unit":
        parts.append(f"{action.get('unit_type', '')} in {action.get('message', '')}")
    elif definition.field in ("flag", "portrait"):
        parts.append("(image)")
    elif action.get("message"):
        parts.append(f": {action['message'][:60]}")
    return " ".join(parts)


class GeneralsWindow(Window):
    """A country's generals: ID, name, portrait, attack, defense and speed, and
    whether they start active. Scenario effects and the console add and remove
    them in game by ID; only active ones can command an army."""

    def __init__(self, app, country):
        super().__init__(app, f"Generals - {country}")
        self.country = country
        self.generals = copy.deepcopy(app.world.nations[country].get("generals") or {})
        self.selected = None

        widgets.buttons(self, ("Apply", self._apply), ("Close", self.destroy)).pack(
            side="bottom", fill="x", padx=8, pady=8)
        left = ttk.Frame(self, padding=8)
        left.pack(side="left", fill="y")
        frame, self.listbox = widgets.list_box(left, 14)
        self.listbox.configure(width=40)
        frame.pack(fill="both", expand=True)
        self.listbox.bind("<<ListboxSelect>>", lambda _e: self._select(widgets.selected(self.listbox)))
        widgets.buttons(left, ("New", self._new), ("Delete", self._delete)).pack(fill="x", pady=(4, 0))

        form = ttk.Frame(self, padding=8)
        form.pack(side="left", fill="both", expand=True)
        form.columnconfigure(1, weight=1)
        self.id_entry = ttk.Entry(form)
        self.name = ttk.Entry(form)
        low, high = c.GENERAL_LEVELS
        self.stats = {stat: ttk.Spinbox(form, from_=low, to=high, width=4) for stat in c.GENERAL_STATS}
        rows = [("ID", self.id_entry), ("Name", self.name), *((stat.title(), box) for stat, box in self.stats.items())]
        for row, (label, widget) in enumerate(rows):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=2)
            widget.grid(row=row, column=1, sticky="ew" if widget in (self.id_entry, self.name) else "w", pady=2)
        self.active = tk.BooleanVar()
        self.active_box = ttk.Checkbutton(form, text="Starts active", variable=self.active)
        self.active_box.grid(row=len(rows), column=0, columnspan=2, sticky="w", pady=2)
        # A portrait is one of the files in assets/portraits.
        default = os.path.basename(c.DEFAULT_PORTRAIT_PATH)
        self.portrait_files = sorted(name for name in os.listdir(c.PORTRAITS_DIR)
                                     if name.lower().endswith(queries.IMAGE_EXTENSIONS) and name != default)
        self.portrait_var = tk.StringVar()
        ttk.Label(form, text="Portrait").grid(row=len(rows) + 1, column=0, sticky="w", pady=2)
        self.portrait = ChoiceBox(form, values=[DEFAULT_PORTRAIT, *self.portrait_files],
                                  textvariable=self.portrait_var, width=28)
        self.portrait.grid(row=len(rows) + 1, column=1, sticky="ew", pady=2)
        self.preview = ttk.Label(form)
        self.preview.grid(row=len(rows) + 2, column=1, sticky="w", pady=(6, 0))
        self.portrait_var.trace_add("write", lambda *_: self._show_portrait())
        self._fill_list()
        self._select(0 if self.generals else None)

    def _fill_list(self):
        self.ids = list(self.generals)
        widgets.fill(self.listbox, [
            f"{general['name']}  {' / '.join(str(general[stat]) for stat in c.GENERAL_STATS)}"
            + ("" if general["active"] else "  (inactive)") for general in self.generals.values()])
        if self.selected in self.ids:
            self.listbox.selection_set(self.ids.index(self.selected))

    def _select(self, index):
        if not self._store_form():
            return
        self.selected = self.ids[index] if index is not None and index < len(self.ids) else None
        general = self.generals.get(self.selected)
        # The form edits the selected general; with none it is cleared and disabled.
        fields = (self.id_entry, self.name, *self.stats.values(), self.active_box, self.portrait)
        for field in fields:
            field.state(["!disabled"])
        self.id_entry.delete(0, "end")
        self.name.delete(0, "end")
        if general is not None:
            self.id_entry.insert(0, self.selected)
            self.name.insert(0, general["name"])
        for stat, box in self.stats.items():
            box.set(general[stat] if general else c.GENERAL_LEVELS[0])
        self.active.set(bool(general and general["active"]))
        self.portrait.set((general or {}).get("portrait") or DEFAULT_PORTRAIT)
        if general is None:
            for field in fields:
                field.state(["disabled"])
        self._fill_list()
        self._show_portrait()

    def _store_form(self):
        """Write the form into the selected general. False when it is not valid."""
        general = self.generals.get(self.selected)
        if general is None:
            return True
        general_id = self.id_entry.get().strip()
        name = self.name.get().strip()
        if not general_id or not name or (general_id != self.selected and general_id in self.generals):
            messagebox.showerror(self.title(), "Each general needs a name and an ID no other general uses.",
                                 parent=self)
            return False
        low, high = c.GENERAL_LEVELS
        try:
            levels = {stat: max(low, min(high, int(box.get()))) for stat, box in self.stats.items()}
        except ValueError:
            messagebox.showerror(self.title(), f"Skills are whole numbers from {low} to {high}.", parent=self)
            return False
        general.update(name=name, active=self.active.get(), **levels)
        if self.portrait.get() in self.portrait_files:
            general["portrait"] = self.portrait.get()
        else:
            general.pop("portrait", None)
        if general_id != self.selected:
            self.generals = {(general_id if key == self.selected else key): value
                             for key, value in self.generals.items()}
            self.selected = general_id
        return True

    def _new(self):
        if not self._store_form():
            return
        number = len(self.generals) + 1
        while f"general_{number}" in self.generals:
            number += 1
        self.generals[f"general_{number}"] = {"name": f"General {number}", "active": True,
                                              **dict.fromkeys(c.GENERAL_STATS, c.GENERAL_LEVELS[0])}
        self.selected = None
        self._fill_list()
        self._select(len(self.ids) - 1)

    def _delete(self):
        if self.selected is not None:
            del self.generals[self.selected]
            self.selected = None
            self._fill_list()
            self._select(0 if self.generals else None)

    def _show_portrait(self):
        if self.selected not in self.generals:
            self.preview.configure(image="")
            return
        file = self.portrait.get()
        path = os.path.join(c.PORTRAITS_DIR, file) if file in self.portrait_files else c.DEFAULT_PORTRAIT_PATH
        size = round(64 * self.app.scale)
        image = Image.open(path).convert("RGBA").resize((size, size), Image.NEAREST)
        self.preview.photo = ImageTk.PhotoImage(image)
        self.preview.configure(image=self.preview.photo)

    def _apply(self):
        if not self._store_form():
            return
        try:
            queries.validate_generals({self.country: {"generals": self.generals}})
        except ValueError as error:
            messagebox.showerror(self.title(), str(error), parent=self)
            return
        record = self.app.world.nations[self.country]
        self.apply_changes([(record, "generals", copy.deepcopy(self.generals) if self.generals else DELETE)])
        self._fill_list()


class EventsWindow(Window):
    def __init__(self, app, country):
        super().__init__(app, f"Scripted events - {country}")
        self.country = country
        world = app.world
        self.geometry(f"{round(1100 * app.scale)}x{round(760 * app.scale)}")
        self.events = copy.deepcopy(world.nations[country].get("scripted_events", []))
        self.variables = copy.deepcopy(world.meta.get("script_variables", []))
        self.current = None

        bottom = widgets.buttons(self, ("Apply", self._apply), ("Close", self.destroy))
        bottom.pack(side="bottom", fill="x", padx=8, pady=8)
        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=8, pady=8)

        left = ttk.Frame(panes)
        ttk.Label(left, text="Events", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        frame, self.event_list = widgets.list_box(left, 14)
        frame.pack(fill="both", expand=True)
        self.event_list.bind("<<ListboxSelect>>", lambda e: self._select_event())
        widgets.buttons(left, ("Add", self._add_event), ("Delete", self._delete_event),
                 ("Up", lambda: self._move_event(-1)), ("Down", lambda: self._move_event(1))).pack(anchor="w", pady=4)
        ttk.Label(left, text="Scenario variables (all countries)", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(10, 0))
        frame, self.variable_list = widgets.list_box(left, 6)
        frame.pack(fill="both", expand=True)
        widgets.buttons(left, ("Add", lambda: self._edit_variable(None)),
                 ("Edit", lambda: self._edit_variable(widgets.selected(self.variable_list))),
                 ("Delete", self._delete_variable)).pack(anchor="w", pady=4)
        panes.add(left, weight=1)

        right = ttk.Frame(panes, padding=(8, 0, 0, 0))
        self.fire_once = tk.BooleanVar(value=True)
        header = ttk.Frame(right)
        header.pack(fill="x")
        self.trigger = ChoiceBox(header, values=TRIGGER_TYPES, width=14)
        ttk.Checkbutton(header, text="Fire only once", variable=self.fire_once,
                        command=self._store_header).pack(side="left")
        ttk.Label(header, text="Runs for").pack(side="left", padx=(16, 4))
        self.trigger.pack(side="left")
        self.trigger.bind("<<ComboboxSelected>>", lambda e: self._store_header())
        self.lists = {}
        for field, title in (("conditions", "Conditions"), ("actions", "Actions")):
            ttk.Label(right, text=title, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 0))
            frame, box = widgets.list_box(right, 9)
            frame.pack(fill="both", expand=True)
            box.bind("<Double-Button-1>", lambda e, f=field: self._edit_row(f, widgets.selected(self.lists[f])))
            widgets.buttons(right, ("Add", lambda f=field: self._edit_row(f, None)),
                     ("Edit", lambda f=field: self._edit_row(f, widgets.selected(self.lists[f]))),
                     ("Remove", lambda f=field: self._remove_row(f)),
                     ("Up", lambda f=field: self._move_row(f, -1)),
                     ("Down", lambda f=field: self._move_row(f, 1))).pack(anchor="w", pady=4)
            self.lists[field] = box
        panes.add(right, weight=2)
        self._refresh()

    def _refresh(self, keep=None):
        widgets.fill(self.event_list, [self._event_summary(i, event) for i, event in enumerate(self.events)])
        widgets.fill(self.variable_list, [f"{v['name']} ({v['type']}) = {v['value']}" for v in self.variables])
        if keep is not None and keep < len(self.events):
            self.event_list.selection_set(keep)
        self._select_event()

    @staticmethod
    def _event_summary(index, event):
        actions = ", ".join(action.get("type", "?") for action in event.get("actions", [])) or "no actions"
        return f"{index + 1}. {actions}  [{event.get('trigger_type', 'AI Only')}]"

    def _select_event(self):
        self.current = widgets.selected(self.event_list)
        event = self.events[self.current] if self.current is not None else None
        self.fire_once.set(event.get("fire_once", True) if event else True)
        self.trigger.set(event.get("trigger_type", "AI Only") if event else "")
        widgets.fill(self.lists["conditions"], [describe_condition(i, condition)
                                         for i, condition in enumerate(event.get("conditions", []))] if event else [])
        widgets.fill(self.lists["actions"], [describe_action(action) for action in event.get("actions", [])] if event else [])

    def _store_header(self):
        if self.current is not None:
            event = self.events[self.current]
            event["fire_once"] = self.fire_once.get()
            event["trigger_type"] = self.trigger.get() or "AI Only"

    def _add_event(self):
        self.events.append({"conditions": [{"chain": "AND", "type": "True", "operator": "==", "value": ""}],
                            "actions": [], "fire_once": True, "trigger_type": "AI Only"})
        self._refresh(keep=len(self.events) - 1)

    def _delete_event(self):
        if self.current is not None:
            del self.events[self.current]
            self._refresh()

    def _move_event(self, offset):
        self.events, index = move_item(self.events, self.current, offset)
        self._refresh(keep=index)

    def _edit_row(self, field, index):
        if self.current is None:
            return
        rows = self.events[self.current].setdefault(field, [])
        current = rows[index] if index is not None else None
        if field == "conditions":
            result = ConditionDialog(self, self.app, current, self.variables, first=index in (None, 0) and not rows).run()
        else:
            result = ActionDialog(self, self.app, current, self.variables).run()
        if result is None:
            return
        if index is None:
            rows.append(result)
        else:
            rows[index] = result
        self._refresh(keep=self.current)

    def _remove_row(self, field):
        index = widgets.selected(self.lists[field])
        if self.current is not None and index is not None:
            del self.events[self.current][field][index]
            self._refresh(keep=self.current)

    def _move_row(self, field, offset):
        if self.current is None:
            return
        event = self.events[self.current]
        event[field], index = move_item(event.get(field, []), widgets.selected(self.lists[field]), offset)
        self._refresh(keep=self.current)
        if index is not None:
            self.lists[field].selection_set(index)

    def _edit_variable(self, index):
        current = self.variables[index] if index is not None else None
        result = VariableDialog(self, self.app, current).run()
        if result is None:
            return
        names = [v["name"] for i, v in enumerate(self.variables) if i != index]
        if result["name"] in names:
            messagebox.showerror(self.title(), f"There is already a variable named {result['name']}.", parent=self)
            return
        if index is None:
            self.variables.append(result)
        else:
            self.variables[index] = result
        self._refresh(keep=self.current)

    def _delete_variable(self):
        index = widgets.selected(self.variable_list)
        if index is not None:
            del self.variables[index]
            self._refresh(keep=self.current)

    def _apply(self):
        self._store_header()
        record = self.app.world.nations.get(self.country)
        if record is None:
            return
        events = copy.deepcopy(self.events)
        self.apply_changes([(record, "scripted_events", events or DELETE),
                            (self.app.world.meta, "script_variables", copy.deepcopy(self.variables))])


class VariableDialog(Dialog):
    def __init__(self, parent, app, variable):
        super().__init__(parent, app, "Scenario variable")
        variable = variable or {"name": "", "type": "int", "value": "0"}
        self.name = ttk.Entry(self.body, width=30)
        self.name.insert(0, variable["name"])
        self.kind = ChoiceBox(self.body, values=VARIABLE_TYPES, width=10)
        self.kind.set(variable["type"])
        self.value = ttk.Entry(self.body)
        self.value.insert(0, variable["value"])
        for row, (label, widget) in enumerate((("Name", self.name), ("Type", self.kind), ("Starting value", self.value))):
            ttk.Label(self.body, text=label).grid(row=row, column=0, sticky="w", pady=2)
            widget.grid(row=row, column=1, sticky="ew", pady=2)

    def read(self):
        name, kind, value = self.name.get().strip(), self.kind.get(), self.value.get().strip()
        if not name:
            raise ValueError("A variable needs a name.")
        if kind in ("int", "double"):
            try:
                int(value) if kind == "int" else float(value)
            except ValueError:
                raise ValueError(f"The starting value must be a number ({kind}).") from None
        return {"name": name, "type": kind, "value": value}


class ConditionDialog(Dialog):
    def __init__(self, parent, app, condition, variables, *, first):
        super().__init__(parent, app, "Event condition")
        self.variables = variables
        self.condition = condition or {"chain": "AND", "type": "True", "operator": "==", "value": ""}
        self.chain = ChoiceBox(self.body, values=scripted_events.CHAIN_OPS, width=8)
        self.chain.set(self.condition.get("chain", "AND"))
        self.kind = ChoiceBox(self.body, values=list(scripted_events.CONDITIONS), width=34)
        self.kind.set(self.condition.get("type", "True"))
        self.kind.bind("<<ComboboxSelected>>", lambda e: self._build(reset=True))
        ttk.Label(self.body, text="Chain").grid(row=0, column=0, sticky="w", pady=2)
        self.chain.grid(row=0, column=1, sticky="w", pady=2)
        if first:
            ttk.Label(self.body, text="(the first condition starts the chain)", foreground="#666").grid(
                row=0, column=2, sticky="w")
        ttk.Label(self.body, text="Condition").grid(row=1, column=0, sticky="w", pady=2)
        self.kind.grid(row=1, column=1, columnspan=2, sticky="ew", pady=2)
        self.help = ttk.Label(self.body, foreground="#555", wraplength=round(420 * app.scale))
        self.help.grid(row=2, column=0, columnspan=3, sticky="w", pady=(2, 6))
        self.fields_frame = ttk.Frame(self.body)
        self.fields_frame.grid(row=3, column=0, columnspan=3, sticky="nsew")
        self.fields_frame.columnconfigure(1, weight=1)
        self._build(reset=False)

    def _build(self, *, reset):
        for child in self.fields_frame.winfo_children():
            child.destroy()
        condition = {} if reset else self.condition
        definition = scripted_events.CONDITIONS[self.kind.get()]
        self.help.configure(text=definition.help_text)
        self.rule_fields = self.variable = self.province_ids = None
        frame = self.fields_frame
        if definition.option:
            self.rule_fields = RuleFields(frame, self.app, definition.option, condition.get("rule_parameters"), 0)
            return
        row = 0
        if definition.field == "variable":
            ttk.Label(frame, text="Variable").grid(row=row, column=0, sticky="w", pady=2)
            self.variable = ChoiceBox(frame, values=[v["name"] for v in self.variables])
            self.variable.set(condition.get("variable", ""))
            self.variable.grid(row=row, column=1, sticky="ew", pady=2)
            row += 1
            record = next((v for v in self.variables if v["name"] == condition.get("variable")), None)
            operators = list(scenario_options.variable_operators(record or {"type": "int"}))
            hint = "Value"
        else:
            operators, hint = CONDITION_FIELDS.get(definition.field, (["=="], "Value"))
        ttk.Label(frame, text="Operator").grid(row=row, column=0, sticky="w", pady=2)
        self.operator = ChoiceBox(frame, values=list(operators), width=16)
        self.operator.set(condition.get("operator", operators[0]) if condition.get("operator") in operators
                          else operators[0])
        self.operator.grid(row=row, column=1, sticky="w", pady=2)
        row += 1
        if definition.field == "none":
            self.value = None
            return
        ttk.Label(frame, text=hint).grid(row=row, column=0, sticky="w", pady=2)
        if definition.field == "compare_tiles":
            try:
                ids = _parse_ids(condition.get("value", ""))
            except ValueError:
                ids = []
            self.value = ProvinceIdsEntry(frame, self.app, ids)
        elif definition.field in ("country", "country_or_self", "received_action"):
            self.value = ttk.Combobox(frame, values=[""] + self.app.country_names())
            self.value.set(condition.get("value", ""))
        else:
            self.value = ttk.Entry(frame)
            self.value.insert(0, condition.get("value", ""))
        self.value.grid(row=row, column=1, sticky="ew", pady=2)

    def read(self):
        kind = self.kind.get()
        result = {"chain": self.chain.get(), "type": kind}
        if self.rule_fields is not None:
            result["rule_parameters"] = self.rule_fields.read()
            return result
        if self.variable is not None:
            if not self.variable.get():
                raise ValueError("Choose a variable.")
            result["variable"] = self.variable.get()
        result["operator"] = self.operator.get()
        result["value"] = "" if self.value is None else self.value.get().strip()
        return result


class ActionDialog(Dialog):
    def __init__(self, parent, app, action, variables):
        super().__init__(parent, app, "Event action")
        self.variables = variables
        self.action = action or {"type": "Declare War", "target": "None", "message": "", "ai_generate": False}
        ttk.Label(self.body, text="Action").grid(row=0, column=0, sticky="w", pady=2)
        kinds = list(scripted_events.ACTIONS)
        if self.action.get("type") not in kinds:
            kinds.append(self.action.get("type"))
        self.kind = ChoiceBox(self.body, values=kinds, width=34)
        self.kind.set(self.action.get("type"))
        self.kind.bind("<<ComboboxSelected>>", lambda e: self._build(reset=True))
        self.kind.grid(row=0, column=1, columnspan=2, sticky="ew", pady=2)
        self.help = ttk.Label(self.body, foreground="#555", wraplength=round(420 * app.scale))
        self.help.grid(row=1, column=0, columnspan=3, sticky="w", pady=(2, 6))
        self.fields_frame = ttk.Frame(self.body)
        self.fields_frame.grid(row=2, column=0, columnspan=3, sticky="nsew")
        self.fields_frame.columnconfigure(1, weight=1)
        self._build(reset=False)

    def _row(self, label, widget):
        row = len(self.fields_frame.grid_slaves(column=0))
        ttk.Label(self.fields_frame, text=label).grid(row=row, column=0, sticky="w", pady=2)
        widget.grid(row=row, column=1, sticky="ew", pady=2)
        return widget

    def _build(self, *, reset):
        for child in self.fields_frame.winfo_children():
            child.destroy()
        action = {} if reset else self.action
        definition = scripted_events.ACTIONS.get(self.kind.get())
        self.field = definition.field if definition else "unknown"
        self.help.configure(text=definition.help_text if definition else
                            "The game has no such action, so it does nothing. Choose another action.")
        self.rule_fields = self.target = self.unit_type = self.message = None
        self.must_control = tk.BooleanVar(value=bool(action.get("ai_generate", False)))
        frame = self.fields_frame
        if definition is None:
            self.message = self._row("Message", ttk.Entry(frame))
            self.message.insert(0, action.get("message", ""))
            return
        if definition.option:
            self.rule_fields = RuleFields(frame, self.app, definition.option, action.get("rule_parameters"), 0)
            return
        field = self.field
        if field == "variable":
            self.target = self._row("Variable", ChoiceBox(frame,
                                                             values=[v["name"] for v in self.variables]))
            self.target.set(action.get("target", ""))
            self.unit_type = self._row("Operation", ChoiceBox(frame,
                                                                 values=scenario_options.VARIABLE_MATH_OPERATORS))
            self.unit_type.set(action.get("unit_type", "Set"))
            self.message = self._row("Value", ttk.Entry(frame))
        elif field in ("target", "territory", "unit"):
            self.target = self._row("Country", ttk.Combobox(frame, values=["None"] + self.app.country_names()))
            self.target.set(action.get("target", "None"))
            if field == "unit":
                self.unit_type = self._row("Unit type", ChoiceBox(frame,
                                                                     values=sorted(self.app.world.unit_library)))
                self.unit_type.set(action.get("unit_type", ""))
            if field in ("territory", "unit"):
                self.message = self._row("Provinces", ProvinceIdsEntry(frame, self.app, _safe_ids(action)))
                self._row("", ttk.Checkbutton(frame, text="Must control the provinces", variable=self.must_control))
        elif field == "text":
            self.message = self._row("Text", ttk.Entry(frame))
        elif field == "color":
            self.message = self._row("Color (r, g, b)", ttk.Entry(frame))
            ttk.Button(frame, text="Pick...", command=self._pick_color).grid(row=0, column=2, padx=4)
        elif field in ("flag", "portrait"):
            self.image_text = action.get("message", "")
            self.image_label = self._row("Image", ttk.Label(frame, text="(image chosen)" if self.image_text
                                                            else "(none)"))
            ttk.Button(frame, text="Choose image...", command=self._pick_image).grid(row=0, column=2, padx=4)
        if isinstance(self.message, ttk.Entry):
            self.message.insert(0, action.get("message", ""))

    def _pick_color(self):
        _rgb, chosen = colorchooser.askcolor(parent=self)
        if chosen:
            self.message.delete(0, "end")
            self.message.insert(0, ", ".join(str(int(chosen[i:i + 2], 16)) for i in (1, 3, 5)))

    def _pick_image(self):
        path = filedialog.askopenfilename(parent=self, title="Choose image",
                                          filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.gif"), ("All", "*.*")])
        if path:
            field = "flag_data" if self.field == "flag" else "portrait_data"
            self.image_text = encode_image(Image.open(path), field)
            self.image_label.configure(text="(image chosen)")

    def read(self):
        kind = self.kind.get()
        if self.rule_fields is not None:
            return {"type": kind, "rule_parameters": self.rule_fields.read()}
        result = {"type": kind, "target": self.target.get() if self.target is not None else "None"}
        if self.field in ("flag", "portrait"):
            if not self.image_text:
                raise ValueError("Choose an image.")
            result["message"] = self.image_text
        elif self.message is not None:
            result["message"] = self.message.get() if not isinstance(self.message, ProvinceIdsEntry) \
                else _province_text(self.message.ids())
        if self.unit_type is not None:
            result["unit_type"] = self.unit_type.get()
        if self.field in ("territory", "unit", "target"):
            result["ai_generate"] = self.must_control.get()
        if self.field == "variable" and not result["target"]:
            raise ValueError("Choose a variable.")
        return result


def _safe_ids(action):
    try:
        return _parse_ids(str(action.get("message", "")))
    except ValueError:
        return []


# --- Game rules -------------------------------------------------------------------

# The scenario settings a map sets: (key, label, kind). kind is bool, int,
# float, or the choices of a setting. A new game starts with the map's values;
# a setting the map leaves out keeps its starting default.
RULE_SETTINGS = (
    ("fog_of_war", "Fog of war", bool),
    ("fog_of_war_strength", "Fog strength", ("lite", "normal", "extreme")),
    ("use_scripted_events", "Scripted events and global rules", bool),
    ("ai_disabled", "AI disabled", bool),
    ("force_time_appropriate_research", "Research set by the start year", bool),
    ("truce_days", f"Truce days after peace ({c.MIN_TRUCE_DAYS}-{c.MAX_TRUCE_DAYS})", int),
    ("damage_at_zero_health", "Damage at 0 health (0-1)", float),
    ("defense_at_zero_health", "Defense at 0 health (0-1)", float),
)
# Each must lie in its range.
RULE_RANGES = {
    "truce_days": (c.MIN_TRUCE_DAYS, c.MAX_TRUCE_DAYS),
    "damage_at_zero_health": (0, 1),
    "defense_at_zero_health": (0, 1),
}


class RulesWindow(Window):
    """The scenario's game rules. Every new game on this map starts with them."""

    def __init__(self, app):
        super().__init__(app, "Game rules")
        world = app.world
        settings = {**starting_defaults.get_starting_default("scenario_settings"),
                    **world.meta.get("scenario_settings", {})}

        bottom = widgets.buttons(self, ("Apply", self._apply), ("Close", self.destroy))
        bottom.pack(side="bottom", fill="x", padx=8, pady=8)
        body = ttk.Frame(self, padding=8)
        body.pack(fill="both", expand=True)
        form = ttk.Frame(body)
        form.pack(side="left", fill="y", anchor="n")
        self.widgets = {}
        for row, (key, label, kind) in enumerate(RULE_SETTINGS):
            value = settings.get(key)
            if kind is bool:
                var = tk.BooleanVar(value=settings[key])
                widget = ttk.Checkbutton(form, text=label, variable=var)
                widget.var = var
                widget.grid(row=row, column=0, columnspan=2, sticky="w", pady=1)
            else:
                ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=1)
                if isinstance(kind, tuple):
                    widget = ChoiceBox(form, values=kind, width=10)
                else:
                    low, high = RULE_RANGES[key]
                    widget = ttk.Spinbox(form, from_=low, to=high, width=10,
                                         increment=0.05 if kind is float else 1)
                widget.set(value)
                widget.grid(row=row, column=1, sticky="w", padx=(8, 0), pady=1)
            self.widgets[key] = widget

        # Units come in families ("Infantry"); disabling a family removes every
        # level of it and any research exclusive to it.
        column = ttk.Frame(body, padding=(16, 0, 0, 0))
        column.pack(side="left", fill="both", expand=True)
        ttk.Label(column, text="Disabled units", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        frame, box = widgets.list_box(column, 12, multiple=True)
        frame.pack(fill="both", expand=True)
        families = sorted({queries.get_base_item_name(name) for name in world.unit_library})
        widgets.fill(box, families)
        for index, family in enumerate(families):
            if family in settings.get("unit_disabled", []):
                box.selection_set(index)
        box.families = families
        self.disabled_units = box
        ttk.Label(column, text="The selected ones are disabled.", foreground="#666").pack(anchor="w")

    def _read(self):
        values = {}
        for key, label, kind in RULE_SETTINGS:
            widget = self.widgets[key]
            if kind is bool:
                values[key] = widget.var.get()
                continue
            text = widget.get().strip()
            if isinstance(kind, tuple):
                values[key] = text
                continue
            try:
                value = kind(text)
            except ValueError:
                raise ValueError(f"{label}: must be a {'whole ' if kind is int else ''}number.") from None
            low, high = RULE_RANGES[key]
            if not low <= value <= high:
                raise ValueError(f"{label}: must be from {low} to {high}.")
            values[key] = value
        return values

    def _apply(self):
        try:
            values = self._read()
        except ValueError as error:
            messagebox.showerror(self.title(), str(error), parent=self)
            return
        meta = self.app.world.meta
        settings = {**meta.get("scenario_settings", {}), **values}
        box = self.disabled_units
        chosen = [box.families[i] for i in box.curselection()]
        if chosen:
            settings["unit_disabled"] = chosen
        else:
            settings.pop("unit_disabled", None)
        self.apply_changes([(meta, "scenario_settings", settings)])


# --- Global rules -------------------------------------------------------------------

class GlobalRulesWindow(Window):
    """Rules that forbid one diplomatic outcome between two countries for the
    whole game (see map_logic/diplomacy/global_rules.py)."""

    def __init__(self, app):
        super().__init__(app, "Global rules")
        self.rules = copy.deepcopy(app.world.meta.get("global_rules", []))
        self.geometry(f"{round(640 * app.scale)}x{round(560 * app.scale)}")

        bottom = widgets.buttons(self, ("Apply", self._apply), ("Close", self.destroy))
        bottom.pack(side="bottom", fill="x", padx=8, pady=8)
        body = ttk.Frame(self, padding=8)
        body.pack(fill="both", expand=True)
        ttk.Label(body, wraplength=round(600 * app.scale), justify="left", text=(
            "Each rule reads \"country may never do this to target\". Rules apply while scripted events are on. "
            "Strong binds everyone, players too. Decent binds AI countries. Weak stops AI countries "
            "proposing or declaring it, but they may still accept it.")).pack(anchor="w")
        frame, self.list = widgets.list_box(body, 10)
        frame.pack(fill="both", expand=True, pady=6)
        self.list.bind("<<ListboxSelect>>", lambda e: self._load_rule())

        form = ttk.Frame(body)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        countries = app.country_names()
        self.country = ChoiceBox(form, values=countries)
        self.rule = ChoiceBox(form, values=global_rules.RULE_TYPES)
        self.rule.set(global_rules.RULE_TYPES[0])
        self.target = ChoiceBox(form, values=countries)
        self.strength = ChoiceBox(form, values=global_rules.STRENGTHS)
        self.strength.set(global_rules.STRONG)
        for row, (label, widget) in enumerate((("Country", self.country), ("May never", self.rule),
                                               ("Target", self.target), ("Strength", self.strength))):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="w", pady=2)
            widget.grid(row=row, column=1, sticky="ew", pady=2)
        self.bypass = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, text="Scripted events must obey it too", variable=self.bypass).grid(
            row=4, column=0, columnspan=2, sticky="w", pady=2)
        widgets.buttons(body, ("Add", self._add), ("Update", self._update), ("Remove", self._remove)).pack(
            anchor="w", pady=(4, 0))
        self._refresh()

    @staticmethod
    def _describe(rule):
        events = ", scripted events too" if rule["bypass_scripted_events"] else ""
        return f"{rule['country']} may never {rule['rule'].lower()} {rule['target']}  [{rule['strength']}{events}]"

    def _refresh(self, keep=None):
        widgets.fill(self.list, [self._describe(rule) for rule in self.rules])
        if keep is not None and keep < len(self.rules):
            self.list.selection_set(keep)

    def _load_rule(self):
        index = widgets.selected(self.list)
        if index is None:
            return
        rule = self.rules[index]
        for widget, field in ((self.country, "country"), (self.rule, "rule"),
                              (self.target, "target"), (self.strength, "strength")):
            widget.set(rule[field])
        self.bypass.set(rule["bypass_scripted_events"])

    def _read(self):
        country, target = self.country.get(), self.target.get()
        if not country or not target:
            messagebox.showerror(self.title(), "Choose both countries.", parent=self)
            return None
        if country == target:
            messagebox.showerror(self.title(), "A rule needs two different countries.", parent=self)
            return None
        return {"country": country, "rule": self.rule.get(), "target": target,
                "strength": self.strength.get(), "bypass_scripted_events": self.bypass.get()}

    def _add(self):
        rule = self._read()
        if rule is not None:
            self.rules.append(rule)
            self._refresh(keep=len(self.rules) - 1)

    def _update(self):
        index, rule = widgets.selected(self.list), self._read()
        if index is not None and rule is not None:
            self.rules[index] = rule
            self._refresh(keep=index)

    def _remove(self):
        index = widgets.selected(self.list)
        if index is not None:
            del self.rules[index]
            self._refresh()

    def _apply(self):
        self.apply_changes([(self.app.world.meta, "global_rules", copy.deepcopy(self.rules))])
