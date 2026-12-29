"""Editor windows: a country's research, focus tree, decisions, generals and scripted
events, and the scenario's game rules.

Each window edits a copy and writes it back with Apply as one undo step. The
rule tables (event conditions and actions, focus and decision conditions and effects) come
from the game itself, so the editor offers exactly what the game runs. The
game modules are imported as a library; no pygame window opens.
"""

import copy
import os
from pathlib import Path
import tkinter as tk
from tkinter import colorchooser, messagebox, ttk
from tkinter import font as tkfont
from urllib.parse import urlsplit
import uuid

import data.constants as c
from PIL import Image, ImageTk

from data import game_version, queries
from data import starting_defaults
from data.queries import equipment
from map_editor import widgets
from map_editor.widgets import ChoiceBox
from map_editor.world import DEFAULT_IMAGE, DELETE, image_files
from map_logic import decisions, focus_trees, scenario_options
from map_logic.ai import scripted_events
from ui.rendering.symbol_loader import CLASSIC_UNIT_ART_DIR

TRIGGER_TYPES = ("AI Only", "Player Only", "Both")
# The rule tables whose entries can be negated with "not".
CONDITION_TABLES = (scenario_options.CONDITIONS, scripted_events.CONDITIONS)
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


def describe_rule(rule, parameters):
    """One line for a stored rule, in the game's own wording."""
    values = {}
    for field in rule.fields:
        value = (parameters or {}).get(field)
        if field == "states":
            value = ", ".join("Capital" if state == scenario_options.CAPITAL_STATE else state for state in value or [])
        elif field in scenario_options.TOGGLE_FIELDS:
            value = scenario_options.toggle_text(field, value)
        elif value is None and field in ("country", "source_country", "unit_type", "request"):
            value = "Any"
        elif field == "request":
            value = scenario_options.DIPLOMATIC_ACTIONS.get(value, value)
        elif field == "subject":
            value = value or "This country"
        elif field == "quantity" and value is None and field in rule.optional_fields:
            value = NUMBER_FIELDS[field]
        elif field == "equipment":
            value = scenario_options.equipment_label(value)
        values[field] = value
    try:
        if "operation" in values:
            values["change"] = scenario_options.variable_change(values)
        text = rule.description.format(**values)
    except (KeyError, IndexError):
        return rule.label
    stats = scenario_options.stat_lines(parameters or {})
    return f"{text}: {', '.join(stats)}" if stats else text


def describe_entry(rules, entry):
    """One line for a stored rule entry, "not" included."""
    rule = rules.get(entry.get("kind"))
    if rule is None:
        return str(entry)
    text = describe_rule(rule, scenario_options.entry_parameters(entry))
    return f"Not: {text}" if entry.get("not") else text


DISCARD_QUESTION = "Discard changes?"


class Window(tk.Toplevel):
    """A window tied to the editor; it closes when another map opens. changes()
    says what Apply writes. Closing with changes not applied asks first."""

    def __init__(self, app, title):
        super().__init__(app.root)
        self.app = app
        self.title(title)
        self.transient(app.root)
        app.windows.append(self)
        self.bind("<Destroy>", lambda e: e.widget is self and self in app.windows and app.windows.remove(self))
        self.protocol("WM_DELETE_WINDOW", self.close)
        # What Apply would write when the window opened or last applied; the subclass
        # builds its form before this is first read.
        self._applied = None
        self.after_idle(self._remember)

    def changes(self):
        """The (container, key, value) changes Apply writes; ValueError when the form is not valid."""
        raise NotImplementedError

    def apply_changes(self, changes):
        self.app.edit(changes, reload_forms=True)

    def _apply(self):
        try:
            changes = self.changes()
        except ValueError as error:
            messagebox.showerror(self.title(), str(error), parent=self)
            return
        self.apply_changes(changes)
        self._remember()

    def _pending(self):
        """What Apply would write now, or why it cannot."""
        try:
            values = [value for _container, _key, value in self.changes()]
        except ValueError as error:
            return str(error)
        return copy.deepcopy(values, {id(DELETE): DELETE})

    def _remember(self):
        if self.winfo_exists():
            self._applied = self._pending()

    def has_changes(self):
        return self._pending() != self._applied

    def close(self):
        if not self.has_changes() or messagebox.askyesno(self.title(), DISCARD_QUESTION, parent=self):
            self.destroy()


def _field_values(widget):
    """Every value a form's fields and labels show, for telling whether it changed."""
    values = []
    for child in widget.winfo_children():
        if isinstance(child, tk.Text):
            values.append(child.get("1.0", "end-1c"))
        elif isinstance(child, ttk.Entry):
            values.append(child.get())
        elif isinstance(child, ttk.Checkbutton):
            variable = str(child.cget("variable"))
            values.append(child.getvar(variable) if variable else None)
        elif isinstance(child, ttk.Label):
            values.append(str(child.cget("text")))
        elif isinstance(child, tk.Listbox):
            values.append(child.get(0, "end"))
        values.extend(_field_values(child))
    return values


class Dialog(tk.Toplevel):
    """A form that returns its value from run(), or None when cancelled. It
    does not block the map, so provinces can be picked while it is open.
    Cancelling after changing a field asks first."""

    def __init__(self, parent, app, title):
        super().__init__(parent)
        self.app = app
        self.title(title)
        self.transient(parent)
        self.result = None
        self._opened = None
        self.body = ttk.Frame(self, padding=8)
        self.body.pack(fill="both", expand=True)
        self.body.columnconfigure(1, weight=1)
        bottom = ttk.Frame(self, padding=(8, 0, 8, 8))
        bottom.pack(fill="x")
        ttk.Button(bottom, text="OK", command=self._ok).pack(side="right")
        ttk.Button(bottom, text="Cancel", command=self.close).pack(side="right", padx=4)
        self.protocol("WM_DELETE_WINDOW", self.close)

    def add_entry(self, row, label, value):
        ttk.Label(self.body, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8), pady=2)
        entry = ttk.Entry(self.body, width=38)
        entry.insert(0, value)
        entry.grid(row=row, column=1, sticky="ew", pady=2)
        return entry

    def run(self):
        self._opened = _field_values(self)
        self.wait_window(self)
        return self.result

    def close(self):
        if (self._opened is None or _field_values(self) == self._opened
                or messagebox.askyesno(self.title(), DISCARD_QUESTION, parent=self)):
            self.destroy()

    def _ok(self):
        try:
            self.result = self.read()
        except ValueError as error:
            messagebox.showerror(self.title(), str(error), parent=self)
            return
        self.destroy()

    def read(self):
        raise NotImplementedError


class GameVersionDialog(Dialog):
    def __init__(self, parent, app):
        super().__init__(parent, app, "Game version")
        self.build = game_version.read_build_version()
        self.published = game_version.read_published_version()
        labels = ("Installed version", "GitHub repository", "Published version")
        self.fields = [self.add_entry(row, label, value)
                       for row, (label, value) in enumerate(zip(labels, (*self.build, self.published)))]

    def read(self):
        version, repository, published = (entry.get().strip() for entry in self.fields)
        game_version.version_number(version)
        game_version.validate_repository(repository)
        game_version.version_number(published)
        try:
            if (version, repository) != self.build:
                game_version.save_build_version(version, repository)
                self.build = (version, repository)
            if published != self.published:
                game_version.save_published_version(published)
        except OSError as error:
            raise ValueError(str(error)) from error
        return True


class MenuLinksDialog(Dialog):
    def __init__(self, parent, app, links):
        super().__init__(parent, app, "Main menu links")
        self.rows = []
        for index, link in enumerate(links):
            row = index * 3
            self.rows.append((
                self.add_entry(row, f"Text {index + 1}", link["text"]),
                self.add_entry(row + 1, f"Link text {index + 1}", link["link_text"]),
                self.add_entry(row + 2, f"URL {index + 1}", link["url"]),
            ))

    def read(self):
        links = []
        for label_entry, link_entry, url_entry in self.rows:
            label, link_text, url = (entry.get().strip() for entry in (label_entry, link_entry, url_entry))
            if not label or not link_text:
                raise ValueError("Enter the text and link text for each row.")
            address = urlsplit(url)
            if address.scheme not in ("http", "https") or not address.hostname or any(ch.isspace() for ch in url):
                raise ValueError("Enter an HTTP or HTTPS URL for each row.")
            links.append({"text": label, "link_text": link_text, "url": url})
        return links


class GeneralNamesDialog(Dialog):
    """The first and last name lists that recruited generals pick from."""

    def __init__(self, parent, app, name_lists):
        super().__init__(parent, app, "General names")
        self.boxes = {}
        for col, (key, label) in enumerate((("first_names", "First names"),
                                            ("last_names", "Last names"))):
            column = ttk.Frame(self.body, padding=(0 if col == 0 else 12, 0, 0, 0))
            column.grid(row=0, column=col, sticky="nsew")
            self.body.columnconfigure(col, weight=1)
            ttk.Label(column, text=label, font=("Segoe UI", 9, "bold")).pack(anchor="w")
            frame, box = widgets.text_box(column, 16, width=22)
            frame.pack(fill="both", expand=True)
            widgets.set_text(box, "\n".join(name_lists[key]))
            self.boxes[key] = box
        self.body.rowconfigure(0, weight=1)

    def read(self):
        result = {}
        for key, label in (("first_names", "First names"), ("last_names", "Last names")):
            names = [line.strip() for line in self.boxes[key].get("1.0", "end").splitlines() if line.strip()]
            if not names:
                raise ValueError(f"{label}: give at least one.")
            result[key] = names
        return result


class ConstructionCostsDialog(Dialog):
    def __init__(self, parent, app, costs):
        super().__init__(parent, app, "Construction costs")
        self.fields = {project: self.add_entry(row, project, cost)
                       for row, (project, cost) in enumerate(costs.items())}

    def read(self):
        costs = {project: _whole_number(entry, 0) for project, entry in self.fields.items()}
        if any(cost < 1 for cost in costs.values()):
            raise ValueError("Enter a positive whole number for each cost.")
        return costs


class UnitStatsDialog(Dialog):
    """A row for each unit family and for convoys, then the equipment that all divisions share."""
    STATS = (("health", "Health"), ("attack", "Attack"), ("defense", "Defense"), ("org", "Organization"),
             ("speed", "Speed"), ("training_days", "Training days"), ("manpower", "Manpower"),
             ("cost", "Vehicle / ship cost"))
    EQUIPMENT = (("rifle_cost", "Rifle cost"), ("truck_cost", "Truck cost"),
                 ("rifles_per_division", "Rifles per division"), ("trucks_per_division", "Trucks per division"),
                 ("vehicles_per_division", "Vehicles per division"))
    CONVOY = "Convoy"
    #: The stats that may be 0.
    ZERO_STATS = ("attack", "defense", "manpower")

    def __init__(self, parent, app, data):
        super().__init__(parent, app, "Unit stats")
        table = ttk.Frame(self.body)
        table.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8))
        for column, (_, label) in enumerate(self.STATS, start=1):
            ttk.Label(table, text=label).grid(row=0, column=column, sticky="w", padx=4)
        self.rows = {}
        for row, (name, stats) in enumerate({**data["families"], self.CONVOY: data["convoy"]}.items(), start=1):
            ttk.Label(table, text=name).grid(row=row, column=0, sticky="w", padx=4)
            self.rows[name] = {stat: self._add_cell(table, row, column, stats[stat])
                               for column, (stat, _) in enumerate(self.STATS, start=1) if stat in stats}
        self.equipment = {key: self.add_entry(row, label, data["equipment"][key])
                          for row, (key, label) in enumerate(self.EQUIPMENT, start=1)}

    @staticmethod
    def _add_cell(table, row, column, value):
        """The entries of a stat: its value, or the first type's value + the increase per type."""
        cell = ttk.Frame(table)
        cell.grid(row=row, column=column, sticky="w", padx=4, pady=2)
        entries = []
        for part in value if isinstance(value, list) else [value]:
            if entries:
                ttk.Label(cell, text="+").pack(side="left", padx=2)
            entry = ttk.Entry(cell, width=7)
            entry.insert(0, part)
            entry.pack(side="left")
            entries.append(entry)
        return entries

    @classmethod
    def _read_cell(cls, name, stat, entries):
        label = f"{name}: {dict(cls.STATS)[stat]}"
        try:
            values = [float(entry.get()) if stat == "speed" else int(entry.get()) for entry in entries]
        except ValueError:
            raise ValueError(f"{label} needs a {'' if stat == 'speed' else 'whole '}number.") from None
        # The first and the last type hold the smallest value.
        last = values[0] + sum(values[1:]) * (len(equipment.UNIT_TIERS) - 1)
        smallest = min(values[0], last)
        if not (0 <= smallest < float("inf") and (smallest or stat in cls.ZERO_STATS)):
            raise ValueError(f"{label} must be {'0 or more' if stat in cls.ZERO_STATS else 'more than 0'}"
                             f"{' for every type' if len(values) > 1 else ''}.")
        if stat == "speed" and values[0].is_integer():
            values = [int(values[0])]
        return values if len(values) > 1 else values[0]

    def read(self):
        rows = {name: {stat: self._read_cell(name, stat, entries) for stat, entries in cells.items()}
                for name, cells in self.rows.items()}
        shared = {key: _whole_number(entry, 0) for key, entry in self.equipment.items()}
        if any(value < 1 for value in shared.values()):
            raise ValueError("Enter a positive whole number for each equipment cost and amount.")
        convoy = rows.pop(self.CONVOY)
        return {"families": rows, "equipment": shared, "convoy": convoy}


class InfantryResearchDialog(Dialog):
    PRESENTATION_COLUMNS = (("icon_scale_multiplier", "Icon scale"), ("button_width", "Width (px)"))

    def __init__(self, parent, app, projects):
        super().__init__(parent, app, "Infantry research")
        self.projects = projects
        table = ttk.Frame(self.body)
        table.grid(row=0, column=0, columnspan=2, sticky="ew")
        headings = ("Year", "Name", "Icon", "Cost", "Bonus", *(label for _, label in self.PRESENTATION_COLUMNS))
        for column, label in enumerate(headings):
            ttk.Label(table, text=label).grid(row=0, column=column, sticky="w", padx=4)

        icons = sorted({file.stem for folder in (c.ASSETS_DIR, CLASSIC_UNIT_ART_DIR)
                        for file in Path(folder).glob("*.png")}, key=str.casefold)
        self.rows = {}
        for row, (key, tech) in enumerate(projects.items(), start=1):
            year = ttk.Entry(table, width=8)
            year.insert(0, tech["years"][0])
            name = ttk.Entry(table, width=24)
            name.insert(0, tech["display_name"])
            icon = ChoiceBox(table, values=icons, width=23)
            icon.set(tech["level_icons"]["1"])
            cost = ttk.Entry(table, width=7)
            cost.insert(0, tech["cost"])
            for column, field in enumerate((year, name, icon, cost)):
                field.grid(row=row, column=column, sticky="ew", padx=4, pady=2)

            effect, value = next(iter(tech["infantry_bonus"].items()))
            fields = ttk.Frame(table)
            fields.grid(row=row, column=4, sticky="w", padx=4)
            amount = ttk.Entry(fields, width=5)
            amount.insert(0, value)
            amount.pack(side="left")
            label = ("Rifle production (%)" if effect == "rifle_output"
                     else effect.replace("_", " ").capitalize())
            ttk.Label(fields, text=label).pack(side="left", padx=4)
            presentation = {}
            for column, (setting, _) in enumerate(self.PRESENTATION_COLUMNS, start=5):
                if setting in tech:
                    field = ttk.Entry(table, width=7)
                    field.insert(0, tech[setting])
                    field.grid(row=row, column=column, sticky="ew", padx=4, pady=2)
                    presentation[setting] = field
            self.rows[key] = year, name, icon, cost, effect, amount, presentation

    def read(self):
        projects = {}
        for key, (year, name, icon, cost, effect, amount, presentation) in self.rows.items():
            year = _whole_number(year, 0)
            cost = _whole_number(cost, 0)
            amount = _whole_number(amount, -1)
            name = name.get().strip()
            if not (1 <= year <= 9999 and cost >= 1 and amount >= 0 and name):
                raise ValueError("Enter a name, a year from 1 to 9999, a positive cost, and a nonnegative bonus.")
            sizes = {setting: _whole_number(field, 0) for setting, field in presentation.items()}
            if any(size < 1 for size in sizes.values()):
                raise ValueError("Enter a positive whole number for each icon scale or button width.")
            projects[key] = {**self.projects[key], "years": [year], "display_name": name, "cost": cost,
                             "level_icons": {"1": icon.get()}, "infantry_bonus": {effect: amount}, **sizes}
        return projects


class CheckerboardDefaultsDialog(Dialog):
    def __init__(self, parent, app, settings):
        super().__init__(parent, app, "Checkerboard defaults")
        self.speed = self.add_entry(0, "Scroll speed (px/s)", settings["checkerboard_scroll_speed"])
        self.strength = self.add_entry(1, "Saturation", settings["checkerboard_gradient_strength"])
        self.color_fields = {}
        for row, (key, label) in enumerate((("checkerboard_color", "Color (R, G, B)"),
                                           ("checkerboard_glow_color", "Glow color (R, G, B)")), start=2):
            self.color_fields[key] = self.add_entry(row, label, ", ".join(map(str, settings[key])))

    def read(self):
        speed = _whole_number(self.speed, -1)
        if not 0 <= speed <= c.MAX_CHECKERBOARD_SCROLL_SPEED:
            raise ValueError(f"Use a whole-number speed from 0 to {c.MAX_CHECKERBOARD_SCROLL_SPEED}.")
        strength = float(self.strength.get())
        if not 0 <= strength <= c.MAX_CHECKERBOARD_GRADIENT_STRENGTH:
            raise ValueError(f"Use a saturation from 0 to {c.MAX_CHECKERBOARD_GRADIENT_STRENGTH:g}.")
        values = {"checkerboard_scroll_speed": speed, "checkerboard_gradient_strength": round(strength, 2)}
        for key, entry in self.color_fields.items():
            color = [int(channel) for channel in entry.get().split(",")]
            if len(color) != 3 or any(not 0 <= channel <= 255 for channel in color):
                raise ValueError("Enter three color values from 0 to 255.")
            values[key] = color
        return values


class RuleFields:
    """Widgets for the parameters of one game rule (scenario_options.Rule)."""

    def __init__(self, master, app, rule, parameters, first_row):
        self.app, self.rule = app, rule
        self.widgets = {}
        parameters = parameters or {}
        world = app.world
        countries = app.country_names()
        equipment_labels = scenario_options.equipment_choices(world.unit_library)
        equipment_models = {label: model for model, label in equipment_labels.items()}
        self._equipment_models = equipment_models
        for row, field in enumerate(rule.fields, start=first_row):
            label = scenario_options.FIELD_LABELS.get(field, field)
            ttk.Label(master, text=label).grid(row=row, column=0, sticky="w", pady=2)
            value = parameters.get(field)
            any_allowed = scenario_options.allows_any(rule, field)
            if field in scenario_options.TOGGLE_FIELDS:
                var = tk.BooleanVar(value=scenario_options.TOGGLE_FIELDS[field][0] if value is None else value)
                widget = ttk.Checkbutton(master, variable=var)
                widget.var = var
            elif field in NUMBER_FIELDS:
                widget = ttk.Spinbox(master, from_=NUMBER_FIELDS[field], to=10 ** 9, width=12)
                widget.set(value if value is not None else NUMBER_FIELDS[field])
            elif field == "states":
                widget = StateList(master, app, value or [], capital=True)
            elif field == "stats":
                widget = StatList(master, app)
                widget.load(value or {})
            elif field == "subject":
                widget = ttk.Combobox(master, values=[""] + countries)
                widget.set(value or "")
            elif field in ("flag", "portrait"):
                # A flag or portrait file, as a general's portrait is.
                choices = image_files(f"{field}_data")
                widget = ChoiceBox(master, values=choices)
                widget.set(value or (choices[0] if choices else ""))
            else:
                choices = {
                    "technology": sorted(world.tech_tree),
                    "operator": list(scenario_options.COMPARISON_OPERATORS),
                    "country": countries, "source_country": countries,
                    "unit_type": sorted(world.unit_library),
                    "equipment": list(equipment_labels.values()),
                    "building": world.building_names,
                    "resource": list(c.ECON_RESOURCE_KEYS),
                    "variable": [v["name"] for v in world.meta.get("script_variables", [])],
                    "operation": list(scenario_options.VARIABLE_MATH_OPERATORS),
                    "request": list(scenario_options.DIPLOMATIC_ACTIONS),
                }.get(field)
                if choices is None:
                    widget = ttk.Entry(master)
                    widget.insert(0, "" if value is None else str(value))
                    if field == "date":
                        ttk.Label(master, text="YYYY-MM-DD", foreground="#666").grid(row=row, column=2, sticky="w")
                    elif field == "color":
                        ttk.Button(master, text="Pick...", command=lambda w=widget: self._pick_color(w)).grid(
                            row=row, column=2, padx=4)
                else:
                    if any_allowed:
                        choices = ["(Any)"] + choices
                    # The variable's name stays free text.
                    widget = (ttk.Combobox if field == "variable" else ChoiceBox)(master, values=choices)
                    shown = equipment_labels.get(value, value) if field == "equipment" and value is not None else value
                    widget.set("(Any)" if value is None and any_allowed else (shown or (choices[0] if choices else "")))
            widget.grid(row=row, column=1, sticky="ew", pady=2)
            self.widgets[field] = widget

    @staticmethod
    def _pick_color(entry):
        _rgb, chosen = colorchooser.askcolor(parent=entry)
        if chosen:
            entry.delete(0, "end")
            entry.insert(0, ", ".join(str(int(chosen[i:i + 2], 16)) for i in (1, 3, 5)))

    def read(self):
        parameters = {}
        for field, widget in self.widgets.items():
            if field in scenario_options.TOGGLE_FIELDS:
                parameters[field] = widget.var.get()
            elif field in NUMBER_FIELDS:
                try:
                    parameters[field] = int(widget.get())
                except ValueError:
                    raise ValueError(f"{scenario_options.FIELD_LABELS[field]} must be a whole number.") from None
            elif field == "states":
                parameters[field] = list(widget.states)
            elif field == "stats":
                parameters[field] = dict(widget.stats)
            elif field == "chance":
                try:
                    parameters[field] = float(widget.get())
                except ValueError:
                    raise ValueError(f"{scenario_options.FIELD_LABELS[field]} must be a number.") from None
            else:
                value = widget.get()
                if field == "equipment":
                    value = self._equipment_models.get(value, value)
                parameters[field] = None if value == "(Any)" else value
        scenario_options.validate_parameters(self.rule, parameters)
        return parameters


class StateList(ttk.Frame):
    """A list of state names. While Pick is down, clicking a state on the map adds it, or
    takes it off when it is already listed. In a rule, Capital adds or takes off the rule country's capital."""

    def __init__(self, master, app, states, *, capital=False):
        super().__init__(master)
        self.app, self.states = app, []
        frame, self.box = widgets.list_box(self, 3)
        frame.pack(fill="x")
        self.picking = tk.BooleanVar(value=False)
        row = ttk.Frame(self)
        ttk.Checkbutton(row, text="Pick", style="Toolbutton", variable=self.picking,
                        command=self._toggle_picking).pack(side="left", padx=(0, 4))
        ttk.Button(row, text="Remove", command=self._remove).pack(side="left")
        if capital:
            # The capital of the country the rule belongs to, whichever state that is when it runs.
            ttk.Button(row, text="Capital", command=lambda: self._pick(scenario_options.CAPITAL_STATE)).pack(
                side="left", padx=(4, 0))
        ttk.Label(row, text="With Pick on, click a province on the map to add or remove its state",
                  foreground="#666").pack(side="left", padx=(6, 0))
        row.pack(anchor="w", pady=(2, 0))
        self.bind("<Destroy>", lambda e: e.widget is self and self._stop_picking())
        self.load(states)

    def load(self, states):
        self.states = list(states)
        widgets.fill(self.box, self.states)

    def _toggle_picking(self):
        if not self.picking.get():
            self._stop_picking()
            return
        # One list picks at a time.
        other = getattr(self.app.state_picker, "__self__", None)
        if other is not None and other is not self:
            other.picking.set(False)
        self.app.state_picker = self._pick

    def _stop_picking(self):
        if getattr(self.app.state_picker, "__self__", None) is self:
            self.app.state_picker = None

    def _pick(self, state):
        self.load([name for name in self.states if name != state] if state in self.states else [*self.states, state])

    def _remove(self):
        index = widgets.selected(self.box)
        if index is not None:
            self.load(self.states[:index] + self.states[index + 1:])


class RuleDialog(Dialog):
    """Pick a rule kind and fill in its parameters; returns {"kind": ..., **parameters}.
    A condition can be negated ("not"); with `chain`, an event condition also picks its chain operator."""

    def __init__(self, parent, app, title, rules, entry, *, chain=False):
        super().__init__(parent, app, title)
        entry = entry or {}
        self.rules = rules
        self.labels = {rule.label: kind for kind, rule in rules.items()}
        self.parameters = scenario_options.entry_parameters(entry)
        row = 0
        self.chain = None
        if chain:
            ttk.Label(self.body, text="Chain").grid(row=row, column=0, sticky="w", pady=2)
            self.chain = ChoiceBox(self.body, values=scripted_events.CHAIN_OPS, width=8)
            self.chain.set(entry.get("chain", "AND"))
            self.chain.grid(row=row, column=1, sticky="w", pady=2)
            row += 1
        ttk.Label(self.body, text="Kind").grid(row=row, column=0, sticky="w", pady=2)
        self.kind = ChoiceBox(self.body, values=list(self.labels), width=34)
        kind = entry.get("kind", next(iter(rules)))
        self.kind.set(rules[kind].label if kind in rules else "")
        self.kind.grid(row=row, column=1, sticky="ew", pady=2)
        self.kind.bind("<<ComboboxSelected>>", lambda e: self._build(None))
        row += 1
        self.negated = None
        if any(rules is table for table in CONDITION_TABLES):
            self.negated = tk.BooleanVar(value=bool(entry.get("not")))
            ttk.Checkbutton(self.body, text="Not", variable=self.negated).grid(row=row, column=1, sticky="w", pady=2)
            row += 1
        self.fields_frame = ttk.Frame(self.body)
        self.fields_frame.grid(row=row, column=0, columnspan=3, sticky="nsew")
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
        result = {"kind": kind, **self.fields.read()}
        if self.negated is not None and self.negated.get():
            result["not"] = True
        if self.chain is not None:
            result["chain"] = self.chain.get()
        return result


# --- Research ------------------------------------------------------------------

class ResearchWindow(Window):
    def __init__(self, app, country):
        super().__init__(app, f"Research · {country}")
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
                          ("All to max", lambda: self._set_all(None)), ("Close", self.close))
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
        label.configure(text="Not researched" if level == "0" else "")

    def _set_all(self, value):
        for tech, spinbox in self.spinboxes.items():
            spinbox.set(self.app.world.tech_tree[tech].get("max_lvl", 1) if value is None else value)

    def changes(self):
        record = self.app.world.nations.get(self.country)
        if record is None:
            return []
        research = dict(record.get("research", {}))
        for tech, spinbox in self.spinboxes.items():
            try:
                research[tech] = int(spinbox.get())
            except ValueError:
                raise ValueError(f"{tech}: the level must be a whole number.") from None
        return [(record, "research", research)]


# --- Focus trees -------------------------------------------------------------------

class FocusTreeWindow(Window):
    """Edit a country's own focus tree, or the default tree that countries
    without one use. Without a country it edits the default tree."""

    def __init__(self, app, country=None):
        super().__init__(app, f"Focus tree · {country}" if country else "Default focus tree")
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
                          ("Apply", self._apply), ("Close", self.close))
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
        frame, self.description = widgets.text_box(form, 3)
        frame.grid(row=4, column=1, sticky="ew", pady=2)
        ttk.Label(form, text="Requires").grid(row=5, column=0, sticky="nw")
        frame, self.prerequisites = widgets.list_box(form, 4, toggle=True)
        frame.grid(row=5, column=1, sticky="ew", pady=2)
        ttk.Label(form, text="Excludes").grid(row=6, column=0, sticky="nw")
        frame, self.exclusive = widgets.list_box(form, 4, toggle=True)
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
        self._remember()  # The stored tree has nothing to apply.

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

    def changes(self):
        self._store_form()
        focus_trees.validate_tree(self.tree)
        tree = copy.deepcopy(self.tree)
        if self.which.get() == "country":
            return [(self._record(), "focus_tree", tree or DELETE)]
        return [(self.app.world.meta, "default_focus_tree", tree)]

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
        widgets.set_text(self.description, (node or {}).get("description", ""))
        others = self._others()
        widgets.fill(self.prerequisites, [self.tree[i]["name"] for i in others])
        widgets.fill(self.exclusive, [self.tree[i]["name"] for i in others])
        if node is None:
            for box in self.rule_lists.values():
                widgets.fill(box, [])
            return
        self.name.insert(0, node.get("name", ""))
        self.days.set(node.get("days", 30))
        self.priority.set(node.get("priority", 0))
        self.mode.set(node.get("prerequisite_mode", "all"))
        for field, box in (("prerequisites", self.prerequisites), ("exclusive", self.exclusive)):
            for position, other in enumerate(others):
                if other in node.get(field, []):
                    box.selection_set(position)
        for field, _title, rules in FOCUS_LISTS:
            widgets.fill(self.rule_lists[field], [describe_entry(rules, entry) for entry in node.get(field, [])])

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


# --- Decisions -------------------------------------------------------------------

DECISION_NUMBERS = (("cost", "Cost", 0, 100000), ("days", "Days", 0, 3650), ("cooldown_days", "Cooldown", 0, 3650),
                    ("priority", "AI priority", -1000, 1000))
DECISION_LISTS = (("visible_conditions", "Visible when", scenario_options.CONDITIONS),
                  ("conditions", "Available when", scenario_options.CONDITIONS),
                  ("start_effects", "Effects when taken", scenario_options.REWARDS),
                  ("effects", "Effects when done", scenario_options.REWARDS))
# Stored even when empty or 0, as the scenario's decisions are; the rest only when set.
DECISION_ALWAYS = {"cost", "days", "cooldown_days", "priority", "visible_conditions", "conditions",
                   "start_effects", "effects"}


def _whole_number(widget, default):
    try:
        return int(widget.get())
    except ValueError:
        return default


def _positive_number(widget, default):
    try:
        return max(0, round(float(widget.get()), 6))
    except ValueError:
        return default


class RuleList:
    """A titled list of game rules (conditions or effects) with Add, Edit and Remove."""

    def __init__(self, master, app, row, title, rules):
        self.app, self.rules, self.entries = app, rules, []
        ttk.Label(master, text=title, font=("Segoe UI", 9, "bold")).grid(row=row, column=0, columnspan=2,
                                                                       sticky="w", pady=(6, 0))
        frame, self.box = widgets.list_box(master, 3)
        frame.grid(row=row + 1, column=0, columnspan=2, sticky="ew")
        self.box.bind("<Double-Button-1>", lambda e: self._edit_selected())
        widgets.buttons(master, ("Add", lambda: self._edit(None)), ("Edit", self._edit_selected),
                        ("Remove", self._remove)).grid(row=row + 2, column=0, columnspan=2, sticky="w", pady=(2, 0))

    def load(self, entries):
        self.entries = copy.deepcopy(list(entries))
        widgets.fill(self.box, [describe_entry(self.rules, entry) for entry in self.entries])

    def _edit_selected(self):
        index = widgets.selected(self.box)
        if index is not None:
            self._edit(index)

    def _edit(self, index):
        current = self.entries[index] if index is not None else None
        result = RuleDialog(self.box.winfo_toplevel(), self.app, "Rule", self.rules, current).run()
        if result is None:
            return
        entries = list(self.entries)
        if index is None:
            entries.append(result)
        else:
            entries[index] = result
        self.load(entries)

    def _remove(self):
        index = widgets.selected(self.box)
        if index is not None:
            self.load([entry for i, entry in enumerate(self.entries) if i != index])


class ModifierDialog(Dialog):
    """One stat of a decision's modifier; returns (stat, value)."""

    def __init__(self, parent, app, stat, value):
        super().__init__(parent, app, "Modifier")
        ttk.Label(self.body, text="Stat").grid(row=0, column=0, sticky="w", pady=2)
        self.stat = ChoiceBox(self.body, values=list(c.NATIONAL_MODIFIER_STATS), width=24)
        self.stat.set(stat or next(iter(c.NATIONAL_MODIFIER_STATS)))
        self.stat.grid(row=0, column=1, sticky="ew", pady=2)
        ttk.Label(self.body, text="Value").grid(row=1, column=0, sticky="w", pady=2)
        self.value = ttk.Entry(self.body)
        self.value.insert(0, "" if value is None else f"{value:g}")
        self.value.grid(row=1, column=1, sticky="ew", pady=2)

    def read(self):
        stat = self.stat.get()
        if stat not in c.NATIONAL_MODIFIER_STATS:
            raise ValueError("Choose a stat.")
        try:
            return stat, float(self.value.get())
        except ValueError:
            raise ValueError("The value must be a number, such as 0.1 for +10%.") from None


class StatList(ttk.Frame):
    """A modifier's stats, {stat: value}, as a list with Add, Edit and Remove."""

    def __init__(self, master, app):
        super().__init__(master)
        self.app, self.stats = app, {}
        frame, self.box = widgets.list_box(self, 3)
        frame.pack(fill="x")
        self.box.bind("<Double-Button-1>", lambda e: self._edit(True))
        widgets.buttons(self, ("Add", lambda: self._edit(False)), ("Edit", lambda: self._edit(True)),
                        ("Remove", self._remove)).pack(anchor="w", pady=(2, 0))

    def load(self, stats):
        self.stats = dict(stats)
        widgets.fill(self.box, [f"{stat}: {value:+g}" for stat, value in self.stats.items()])

    def _edit(self, existing):
        index = widgets.selected(self.box) if existing else None
        if existing and index is None:
            return
        stat = list(self.stats)[index] if index is not None else None
        result = ModifierDialog(self.winfo_toplevel(), self.app, stat, self.stats.get(stat)).run()
        if result is None:
            return
        stats = {key: value for key, value in self.stats.items() if key != stat}
        stats[result[0]] = result[1]
        self.load(stats)

    def _remove(self):
        index = widgets.selected(self.box)
        if index is not None:
            self.load({key: value for i, (key, value) in enumerate(self.stats.items()) if i != index})


class NationalModifiersWindow(Window):
    def __init__(self, app, country):
        super().__init__(app, f"National modifiers · {country}")
        self.record = app.world.nations[country]
        self.modifiers = copy.deepcopy(self.record["modifiers"])
        self.current = next(iter(self.modifiers))
        body = ttk.Frame(self, padding=8)
        body.pack(fill="both", expand=True)
        self.choice = ChoiceBox(body, values=list(self.modifiers), width=28)
        self.choice.set(self.current)
        self.choice.pack(fill="x", pady=(0, 6))
        self.choice.bind("<<ComboboxSelected>>", self._select_modifier)
        self.remove_at_war = tk.BooleanVar(master=self)
        ttk.Checkbutton(body, text=scenario_options.FIELD_LABELS["remove_at_war"],
                        variable=self.remove_at_war).pack(anchor="w", pady=(0, 6))
        self.stats = StatList(body, app)
        self._load_modifier()
        self.stats.pack(fill="both", expand=True)
        ttk.Button(body, text="Apply", command=self._apply).pack(anchor="e", pady=(6, 0))

    def _load_modifier(self):
        entry = self.modifiers[self.current]
        self.stats.load(entry["stats"])
        self.remove_at_war.set(entry.get("remove_at_war", False))

    def _store_modifier(self):
        entry = self.modifiers[self.current]
        entry["stats"] = dict(self.stats.stats)
        if self.remove_at_war.get():
            entry["remove_at_war"] = True
        else:
            entry.pop("remove_at_war", None)

    def _select_modifier(self, _event):
        self._store_modifier()
        self.current = self.choice.get()
        self._load_modifier()

    def changes(self):
        self._store_modifier()
        return [(self.record, "modifiers", copy.deepcopy(self.modifiers))]


class DecisionsWindow(Window):
    """Edit a country's own decision categories and decisions, which it has on top of
    the default ones. Without a country it edits the defaults every country has. A country's
    decisions may go in a default category, listed greyed out among its own."""

    def __init__(self, app, country=None):
        super().__init__(app, f"Decisions · {country}" if country else "Default decisions")
        self.country = country
        self.geometry(f"{round(1300 * app.scale)}x{round(820 * app.scale)}")
        stored = (app.world.nations[country].get("decisions") if country
                  else app.world.meta.get("default_decisions")) or {}
        self.catalog = {"categories": copy.deepcopy(stored.get("categories", {})),
                        "decisions": copy.deepcopy(stored.get("decisions", {}))}
        self.selected = None  # ("category" or "decision", id)
        variables = [""] + [v["name"] for v in app.world.meta.get("script_variables", [])]

        bottom = widgets.buttons(self, ("Add category", self._add_category), ("Add decision", self._add_decision),
                                 ("Delete", self._delete), ("Apply", self._apply), ("Close", self.close))
        bottom.pack(side="bottom", fill="x", padx=8, pady=8)
        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(fill="both", expand=True, padx=8, pady=8)
        left = ttk.Frame(panes)
        # Rows tall enough for the scaled font.
        line = tkfont.nametofont("TkDefaultFont").metrics("linespace")
        ttk.Style(self).configure("Decisions.Treeview", rowheight=line + round(4 * app.scale))
        self.tree = ttk.Treeview(left, show="tree", selectmode="browse", style="Decisions.Treeview")
        bar = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._on_select())
        self.tree.tag_configure("default", foreground="grey")
        panes.add(left, weight=1)
        right = ttk.Frame(panes, padding=(8, 0, 0, 0))
        panes.add(right, weight=3)

        # Category form
        form = self.category_form = ttk.Frame(right)
        form.columnconfigure(1, weight=1)
        self.cat_name = ttk.Entry(form)
        self.cat_priority = ttk.Spinbox(form, from_=-1000, to=1000, width=8)
        self.meter_variable = ChoiceBox(form, values=variables)
        self.meter_max = ttk.Spinbox(form, from_=1, to=10 ** 6, width=8)
        self.meter_daily = ChoiceBox(form, values=variables)
        self.meter_variation = ttk.Spinbox(form, from_=0, to=10 ** 6, increment=0.01, width=8)
        self.meter_full_panel = tk.BooleanVar(master=self)
        text_frame, self.cat_description = widgets.text_box(form, 3)
        for row, (label, widget) in enumerate((("Name", self.cat_name), ("Priority", self.cat_priority),
                                               ("Description", text_frame), ("Meter", self.meter_variable),
                                               ("Meter max", self.meter_max), ("Daily change", self.meter_daily),
                                               ("Daily variation", self.meter_variation))):
            ttk.Label(form, text=label).grid(row=row, column=0, sticky="nw", pady=2)
            widget.grid(row=row, column=1, sticky="w" if isinstance(widget, ttk.Spinbox) else "ew", pady=2)
        ttk.Checkbutton(form, text="Full meter panel", variable=self.meter_full_panel).grid(
            row=form.grid_size()[1], column=1, sticky="w", pady=2)
        self.cat_conditions = RuleList(form, app, form.grid_size()[1], "Visible when", scenario_options.CONDITIONS)
        row = form.grid_size()[1]
        self.operation_mode = ttk.Combobox(form, state="readonly", values=("Disabled", *decisions.OPERATION_MODES.values()))
        self.operation_attack = ttk.Spinbox(form, from_=0.01, to=100, increment=0.5, width=8)
        self.operation_duration = ttk.Spinbox(form, from_=1, to=10 ** 6, width=8)
        self.operation_states = StateList(form, app, [])
        ttk.Label(form, text="Operation").grid(row=row, column=0, sticky="nw", pady=2)
        self.operation_mode.grid(row=row, column=1, sticky="w", pady=2)
        ttk.Label(form, text="Max attack bonus (%)").grid(row=row + 1, column=0, sticky="nw", pady=2)
        self.operation_attack.grid(row=row + 1, column=1, sticky="w", pady=2)
        self.operation_duration_label = ttk.Label(form, text="Duration (days)")
        self.operation_duration_label.grid(row=row + 2, column=0, sticky="nw", pady=2)
        self.operation_duration.grid(row=row + 2, column=1, sticky="w", pady=2)
        ttk.Label(form, text="Target states").grid(row=row + 3, column=0, sticky="nw", pady=2)
        self.operation_states.grid(row=row + 3, column=1, sticky="ew", pady=2)
        self.operation_mode.bind("<<ComboboxSelected>>", lambda _event: self._show_operation_duration())

        # Decision form: fields on the left, rule lists on the right
        form = self.decision_form = ttk.Frame(right)
        form.columnconfigure((0, 1), weight=1)
        fields = ttk.Frame(form)
        fields.grid(row=0, column=0, sticky="nsew")
        fields.columnconfigure(1, weight=1)
        rules = ttk.Frame(form)
        rules.grid(row=0, column=1, sticky="nsew", padx=(12, 0))
        rules.columnconfigure(1, weight=1)
        self.dec_name = ttk.Entry(fields)
        self.dec_category = ChoiceBox(fields)
        text_frame, self.dec_description = widgets.text_box(fields, 3)
        self.numbers = {key: ttk.Spinbox(fields, from_=low, to=high, width=8)
                        for key, _label, low, high in DECISION_NUMBERS}
        rows = [("Name", self.dec_name), ("Category", self.dec_category), ("Description", text_frame),
                *((label, self.numbers[key]) for key, label, _low, _high in DECISION_NUMBERS)]
        for row, (label, widget) in enumerate(rows):
            ttk.Label(fields, text=label).grid(row=row, column=0, sticky="nw", pady=2)
            widget.grid(row=row, column=1, sticky="w" if isinstance(widget, ttk.Spinbox) else "ew", pady=2)
        self.fire_once = tk.BooleanVar()
        ttk.Checkbutton(fields, text="Fire once", variable=self.fire_once).grid(
            row=len(rows), column=0, columnspan=2, sticky="w", pady=2)
        ttk.Label(fields, text="Modifier while active", font=("Segoe UI", 9, "bold")).grid(
            row=len(rows) + 1, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.modifier = StatList(fields, app)
        self.modifier.grid(row=len(rows) + 2, column=0, columnspan=2, sticky="ew")
        self.execute_operation = tk.BooleanVar()
        ttk.Checkbutton(fields, text="Execute category operation", variable=self.execute_operation).grid(
            row=len(rows) + 3, column=0, columnspan=2, sticky="w", pady=2)
        self.rule_lists = {field: RuleList(rules, app, index * 3, title, rule_set)
                           for index, (field, title, rule_set) in enumerate(DECISION_LISTS)}

        first = next(iter(self.catalog["categories"]), None)
        self.selected = ("category", first) if first else None
        self._refresh_tree()
        self._load_form()

    # Tree

    @staticmethod
    def _iid(kind, key):
        return f"{kind[0]}:{key}"

    def _default_categories(self):
        """The default categories, which a country's decisions may also go in."""
        if self.country is None:
            return {}
        return (self.app.world.meta.get("default_decisions") or {}).get("categories", {})

    def _all_categories(self):
        """The categories this window's decisions may go in: its own over the default ones."""
        return {**self._default_categories(), **self.catalog["categories"]}

    def _refresh_tree(self):
        tree = self.tree
        tree.delete(*tree.get_children())
        # The game's order: full meter panels, then country categories, then other defaults.
        # A default category is listed only while it holds one of this country's decisions.
        shared = self.catalog["categories"] if self.country is None else self._default_categories()
        used = {dec.get("category") for dec in self.catalog["decisions"].values()}
        listed = {cat_id: cat for cat_id, cat in self._all_categories().items()
                  if cat_id in self.catalog["categories"] or cat_id in used}
        ordered = sorted(listed.items(), key=lambda item: (
            decisions.category_group(shared, *item), -item[1].get("priority", 0), item[0]))
        for cat_id, cat in ordered:
            tree.insert("", "end", iid=self._iid("category", cat_id), text=cat.get("name", cat_id), open=True,
                        tags=() if cat_id in self.catalog["categories"] else ("default",))
        for dec_id, dec in self.catalog["decisions"].items():
            parent = self._iid("category", dec.get("category"))
            tree.insert(parent if tree.exists(parent) else "", "end", iid=self._iid("decision", dec_id),
                        text=dec.get("name", dec_id))
        if self.selected:
            iid = self._iid(*self.selected)
            tree.selection_set(iid)
            tree.see(iid)

    def _on_select(self):
        chosen = self.tree.selection()
        if not chosen:
            return
        iid = chosen[0]
        picked = ("category" if iid.startswith("c:") else "decision", iid[2:])
        if picked == self.selected:
            return
        self._store_form()
        self.selected = picked
        self._refresh_tree()
        self._load_form()

    def _category_names(self):
        return {cat.get("name", cat_id): cat_id for cat_id, cat in reversed(self._all_categories().items())}

    # Forms

    def _show_operation_duration(self):
        for widget in (self.operation_duration_label, self.operation_duration):
            if self.operation_mode.get() in ("Timed", "Linear decay"):
                widget.grid()
            else:
                widget.grid_remove()

    def _load_form(self):
        self.operation_states.picking.set(False)
        self.operation_states._stop_picking()
        self.category_form.pack_forget()
        self.decision_form.pack_forget()
        if self.selected is None:
            return
        kind, key = self.selected
        if kind == "category":
            cat = self.catalog["categories"].get(key)
            if cat is None:  # A default category, edited with the defaults.
                return
            self.cat_name.delete(0, "end")
            self.cat_name.insert(0, cat.get("name", ""))
            self.cat_priority.set(cat.get("priority", 0))
            widgets.set_text(self.cat_description, cat.get("description", ""))
            meter = cat.get("meter") or {}
            self.meter_variable.set(meter.get("variable", ""))
            self.meter_max.set(meter.get("max", 100))
            self.meter_daily.set(meter.get("daily", ""))
            self.meter_variation.set(f"{meter.get('variation', 0):g}")
            self.meter_full_panel.set(meter.get("full_panel", self._full_panel_default(key)))
            operation = meter.get("operation", {})
            self.operation_mode.set(decisions.OPERATION_MODES.get(operation.get("mode"), "Disabled"))
            self.operation_attack.set(f"{operation.get('max_attack_percent', 50):g}")
            self.operation_duration.set(operation.get("duration", 60))
            self.operation_states.load(operation.get("states", []))
            self._show_operation_duration()
            self.cat_conditions.load(cat.get("conditions", []))
            self.category_form.pack(fill="both", expand=True)
            return
        dec = self.catalog["decisions"][key]
        self.dec_name.delete(0, "end")
        self.dec_name.insert(0, dec.get("name", ""))
        names = self._category_names()
        self.dec_category.configure(values=list(reversed(names)))
        self.dec_category.set(self._all_categories().get(dec.get("category"), {}).get("name", ""))
        widgets.set_text(self.dec_description, dec.get("description", ""))
        for field, spinbox in self.numbers.items():
            spinbox.set(dec.get(field, 0))
        self.fire_once.set(dec.get("fire_once", False))
        self.execute_operation.set(dec.get("execute_operation", False))
        self.modifier.load(dec.get("modifier") or {})
        for field, rule_list in self.rule_lists.items():
            rule_list.load(dec.get(field, []))
        self.decision_form.pack(fill="both", expand=True)

    def _full_panel_default(self, category_id):
        return self.country is None or category_id in self._default_categories()

    def _store_form(self):
        if self.selected is None:
            return
        kind, key = self.selected
        if kind == "category":
            cat = self.catalog["categories"].get(key)
            if cat is None:
                return
            cat["name"] = self.cat_name.get().strip() or cat.get("name", "Category")
            cat["priority"] = _whole_number(self.cat_priority, cat.get("priority", 0))
            self._store_description(cat, self.cat_description)
            variable = self.meter_variable.get()
            if variable:
                meter = {"variable": variable, "max": max(1, _whole_number(self.meter_max, 100))}
                full_panel = self.meter_full_panel.get()
                if full_panel != self._full_panel_default(key):
                    meter["full_panel"] = full_panel
                if self.meter_daily.get():
                    meter["daily"] = self.meter_daily.get()
                    variation = _positive_number(self.meter_variation, (cat.get("meter") or {}).get("variation", 0))
                    if variation:
                        meter["variation"] = variation
                mode = next((key for key, label in decisions.OPERATION_MODES.items()
                             if label == self.operation_mode.get()), None)
                if mode:
                    operation = {"mode": mode, "max_attack_percent": _positive_number(self.operation_attack, 50),
                                 "states": list(self.operation_states.states)}
                    if mode != "permanent":
                        operation["duration"] = _whole_number(self.operation_duration, 60)
                    meter["operation"] = operation
                cat["meter"] = meter
            else:
                cat.pop("meter", None)
            cat["conditions"] = self.cat_conditions.entries
            return
        dec = self.catalog["decisions"].get(key)
        if dec is None:
            return
        dec["name"] = self.dec_name.get().strip() or dec.get("name", "Decision")
        dec["category"] = self._category_names().get(self.dec_category.get(), dec.get("category"))
        self._store_description(dec, self.dec_description)
        values = {field: _whole_number(spinbox, dec.get(field, 0)) for field, spinbox in self.numbers.items()}
        values["fire_once"] = self.fire_once.get()
        values["execute_operation"] = self.execute_operation.get()
        values["modifier"] = dict(self.modifier.stats)
        values.update((field, rule_list.entries) for field, rule_list in self.rule_lists.items())
        for field, value in values.items():
            if field in DECISION_ALWAYS or field == "fire_once" or value:
                dec[field] = value
            else:
                dec.pop(field, None)

    @staticmethod
    def _store_description(record, box):
        description = box.get("1.0", "end").strip()
        if description:
            record["description"] = description
        else:
            record.pop("description", None)

    # Adding, deleting and applying

    def _add_category(self):
        self._store_form()
        cat_id = uuid.uuid4().hex
        self.catalog["categories"][cat_id] = {"name": "New category", "priority": 0, "conditions": []}
        self.selected = ("category", cat_id)
        self._refresh_tree()
        self._load_form()

    def _add_decision(self):
        self._store_form()
        cat_id = None
        if self.selected is not None:
            kind, key = self.selected
            cat_id = key if kind == "category" else self.catalog["decisions"][key].get("category")
        if cat_id not in self._all_categories():
            cat_id = next(iter(self.catalog["categories"]), None)
        if cat_id is None:
            messagebox.showinfo(self.title(), "Add a category first.", parent=self)
            return
        dec_id = uuid.uuid4().hex
        self.catalog["decisions"][dec_id] = {
            "name": "New decision", "category": cat_id, "cost": 50, "days": 0, "cooldown_days": 0,
            "fire_once": True, "priority": 0, "visible_conditions": [], "conditions": [],
            "start_effects": [], "effects": []}
        self.selected = ("decision", dec_id)
        self._refresh_tree()
        self._load_form()

    def _delete(self):
        if self.selected is None:
            return
        kind, key = self.selected
        own = self.catalog["decisions"]
        if kind == "category" and key not in self.catalog["categories"]:
            return
        if kind == "category":
            inside = [dec_id for dec_id, dec in own.items() if dec.get("category") == key]
            name = self.catalog["categories"][key].get("name", key)
            if inside and not messagebox.askyesno(
                    self.title(), f"Delete {name} and its {len(inside)} decisions?", parent=self):
                return
            for dec_id in inside:
                del own[dec_id]
            del self.catalog["categories"][key]
        else:
            del own[key]
        first = next(iter(self.catalog["categories"]), None)
        self.selected = ("category", first) if first else None
        self._refresh_tree()
        self._load_form()

    def changes(self):
        self._store_form()
        decisions.validate_catalog(self.catalog, self._default_categories())
        catalog = copy.deepcopy(self.catalog)
        if self.country is None:
            # Countries' decisions may be in a default category: keep the ones they use.
            for country, nation in self.app.world.nations.items():
                try:
                    decisions.validate_catalog(nation.get("decisions") or {}, catalog["categories"])
                except ValueError as error:
                    raise ValueError(f"{country}: {error}") from error
            return [(self.app.world.meta, "default_decisions", catalog)]
        empty = not catalog["categories"] and not catalog["decisions"]
        return [(self.app.world.nations[self.country], "decisions", DELETE if empty else catalog)]


# --- Scripted events -------------------------------------------------------------------

class GeneralsWindow(Window):
    """A country's generals: ID, name, portrait, attack, defense and speed, and
    whether they start active. Scenario effects and the console add and remove
    them in game by ID; only active ones can command an army."""

    def __init__(self, app, country):
        super().__init__(app, f"Generals · {country}")
        self.country = country
        self.generals = copy.deepcopy(app.world.nations[country].get("generals") or {})
        self.selected = None

        widgets.buttons(self, ("Apply", self._apply), ("Close", self.close)).pack(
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
        # A portrait is one of the files in the portrait library.
        self.portrait_files = image_files("portrait_data")
        self.portrait_var = tk.StringVar()
        ttk.Label(form, text="Portrait").grid(row=len(rows) + 1, column=0, sticky="w", pady=2)
        self.portrait = ChoiceBox(form, values=[DEFAULT_IMAGE, *self.portrait_files],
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
        if not self._stored():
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
        self.portrait.set((general or {}).get("portrait") or DEFAULT_IMAGE)
        if general is None:
            for field in fields:
                field.state(["disabled"])
        self._fill_list()
        self._show_portrait()

    def _store_form(self):
        """Write the form into the selected general; ValueError when it is not valid."""
        general = self.generals.get(self.selected)
        if general is None:
            return
        general_id = self.id_entry.get().strip()
        name = self.name.get().strip()
        if not general_id or not name or (general_id != self.selected and general_id in self.generals):
            raise ValueError("Each general needs a name and an ID no other general uses.")
        low, high = c.GENERAL_LEVELS
        try:
            levels = {stat: max(low, min(high, int(box.get()))) for stat, box in self.stats.items()}
        except ValueError:
            raise ValueError(f"Skills are whole numbers from {low} to {high}.") from None
        general.update(name=name, active=self.active.get(), **levels)
        if self.portrait.get() in self.portrait_files:
            general["portrait"] = self.portrait.get()
        else:
            general.pop("portrait", None)
        if general_id != self.selected:
            self.generals = {(general_id if key == self.selected else key): value
                             for key, value in self.generals.items()}
            self.selected = general_id

    def _stored(self):
        """Store the form, or say why it cannot be; False when it is not valid."""
        try:
            self._store_form()
        except ValueError as error:
            messagebox.showerror(self.title(), str(error), parent=self)
            return False
        return True

    def _new(self):
        if not self._stored():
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
        path = os.path.join(c.PORTRAITS_DIR, file if file in self.portrait_files else c.GENERIC_PORTRAIT_FILE)
        size = round(64 * self.app.scale)
        image = Image.open(path).convert("RGBA").resize((size, size), Image.NEAREST)
        self.preview.photo = ImageTk.PhotoImage(image)
        self.preview.configure(image=self.preview.photo)

    def changes(self):
        self._store_form()
        queries.validate_generals({self.country: {"generals": self.generals}})
        record = self.app.world.nations[self.country]
        return [(record, "generals", copy.deepcopy(self.generals) if self.generals else DELETE)]

    def _apply(self):
        super()._apply()
        self._fill_list()


class EventsWindow(Window):
    def __init__(self, app, country):
        super().__init__(app, f"Scripted events · {country}")
        self.country = country
        world = app.world
        self.geometry(f"{round(1100 * app.scale)}x{round(760 * app.scale)}")
        self.events = copy.deepcopy(world.nations[country].get("scripted_events", []))
        self.variables = copy.deepcopy(world.meta.get("script_variables", []))
        self.current = None

        bottom = widgets.buttons(self, ("Apply", self._apply), ("Close", self.close))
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
        actions = ", ".join(scripted_events.ACTIONS[action["kind"]].label if action.get("kind") in scripted_events.ACTIONS
                            else "?" for action in event.get("actions", [])) or "no actions"
        return f"{index + 1}. {actions}  [{event.get('trigger_type', 'AI Only')}]"

    @staticmethod
    def _condition_summary(index, condition):
        prefix = "IF" if index == 0 else condition.get("chain", "AND")
        return f"{prefix} {describe_entry(scripted_events.CONDITIONS, condition)}"

    def _select_event(self):
        self.current = widgets.selected(self.event_list)
        event = self.events[self.current] if self.current is not None else None
        self.fire_once.set(event.get("fire_once", True) if event else True)
        self.trigger.set(event.get("trigger_type", "AI Only") if event else "")
        widgets.fill(self.lists["conditions"], [self._condition_summary(i, condition)
                                                for i, condition in enumerate(event.get("conditions", []))] if event else [])
        widgets.fill(self.lists["actions"], [describe_entry(scripted_events.ACTIONS, action)
                                             for action in event.get("actions", [])] if event else [])

    def _store_header(self):
        if self.current is not None:
            event = self.events[self.current]
            event["fire_once"] = self.fire_once.get()
            event["trigger_type"] = self.trigger.get() or "AI Only"

    def _add_event(self):
        self.events.append({"conditions": [{"kind": "always"}],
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
            result = RuleDialog(self, self.app, "Event condition", scripted_events.CONDITIONS, current, chain=True).run()
        else:
            result = RuleDialog(self, self.app, "Event action", scripted_events.ACTIONS, current).run()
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

    def changes(self):
        self._store_header()
        record = self.app.world.nations.get(self.country)
        if record is None:
            return []
        events = copy.deepcopy(self.events)
        return [(record, "scripted_events", events or DELETE),
                (self.app.world.meta, "script_variables", copy.deepcopy(self.variables))]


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


# --- Game rules -------------------------------------------------------------------

# The scenario settings a map sets: (key, label, kind). kind is bool, int,
# float, str (a line of text), or the choices of a setting. A new game starts with the map's values;
# a setting the map leaves out keeps its starting default.
RULE_SETTINGS = (
    ("fog_of_war", "Fog of war", bool),
    ("fog_of_war_strength", "Fog strength", ("lite", "normal", "extreme")),
    ("ai_disabled", "AI disabled", bool),
    ("force_time_appropriate_research", "Research set by the start year", bool),
    ("truce_days", f"Truce days after peace ({c.MIN_TRUCE_DAYS}-{c.MAX_TRUCE_DAYS})", int),
    ("capitulation_equipment_share", "Equipment captured at capitulation (0-1)", float),
    ("damage_at_zero_health", "Damage at 0 health (0-1)", float),
    ("defense_at_zero_health", "Defense at 0 health (0-1)", float),
    ("ai_war_chance", "AI war chance (0 = off)", float),
    ("ai_war_ratio", "AI war strength, claims (1-10)", float),
    ("ai_conquest_ratio", "AI war strength, no claims (1-10)", float),
    ("ai_war_sea_days", "AI war reach by sea, days (0-45)", int),
    ("ai_war_prep_days", "AI war preparation, days (15-365)", int),
    ("ai_queue_days", "AI unit queue, days of output (1-90)", int),
    ("ai_faction_leave_opinion", "AI leaves faction, opinion of leader below (-200 to 200)", int),
    ("war_notice_days", "War notice shown, days (1-60)", int),
    ("faction_cost", "Create faction, Political Power (0-1000)", int),
    ("faction_factories", "Create faction, civilian factories (1-100)", int),
    ("faction_days", "Create faction, days (1-365)", int),
    ("faction_refusal_opinion", "Refused faction invite, opinion (-200 to 0)", int),
    ("faction_refusal_days", "Refused faction invite, days before a new invite (0-365)", int),
    ("faction_distance_opinion", "Faction join, opinion lost per 100 map pixels from the faction (0-100)", float),
    ("general_cost_base", "General cost, first (0-1000)", int),
    ("general_cost_step", "General cost, added per general (0-1000)", int),
    ("diplomacy_locked_text", "Diplomacy locked text (empty: the unmet condition)", str),
    ("war_locked_text", "Declare war locked text (empty: the text above)", str),
)
# Each must lie in its range.
RULE_RANGES = {
    "truce_days": (c.MIN_TRUCE_DAYS, c.MAX_TRUCE_DAYS),
    "capitulation_equipment_share": (0, 1),
    "damage_at_zero_health": (0, 1),
    "defense_at_zero_health": (0, 1),
    "ai_war_chance": (0, 1),
    "ai_war_ratio": (1, 10),
    "ai_conquest_ratio": (1, 10),
    "ai_war_sea_days": (0, 45),
    "ai_war_prep_days": (15, 365),
    "ai_queue_days": (1, 90),
    "ai_faction_leave_opinion": (-200, 200),
    "war_notice_days": (1, 60),
    "faction_cost": (0, 1000),
    "faction_factories": (1, 100),
    "faction_days": (1, 365),
    "faction_refusal_opinion": (-200, 0),
    "faction_refusal_days": (0, 365),
    "faction_distance_opinion": (0, 100),
    "general_cost_base": (0, 1000),
    "general_cost_step": (0, 1000),
}


class RulesWindow(Window):
    """The scenario's game rules. Every new game on this map starts with them."""

    def __init__(self, app):
        super().__init__(app, "Game rules")
        world = app.world
        settings = {**starting_defaults.get_starting_default("scenario_settings"),
                    **world.meta.get("scenario_settings", {})}

        bottom = widgets.buttons(self, ("Apply", self._apply), ("Close", self.close))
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
                if kind is str:
                    widget = ttk.Entry(form, width=44)
                    widget.insert(0, value)
                elif isinstance(kind, tuple):
                    widget = ChoiceBox(form, values=kind, width=10)
                    widget.set(value)
                else:
                    low, high = RULE_RANGES[key]
                    widget = ttk.Spinbox(form, from_=low, to=high, width=10,
                                         increment=0.05 if kind is float else 1)
                    widget.set(value)
                widget.grid(row=row, column=1, sticky="w", padx=(8, 0), pady=1)
            self.widgets[key] = widget
        # A country chooses its own diplomatic actions once all of these hold for it.
        self.diplomacy = RuleList(form, app, len(RULE_SETTINGS), "Diplomacy unlocked when", scenario_options.CONDITIONS)
        self.diplomacy.load(settings.get("diplomacy_conditions", []))

        # Units come in families ("Infantry"); disabling a family removes every
        # level of it and any research exclusive to it.
        column = ttk.Frame(body, padding=(16, 0, 0, 0))
        column.pack(side="left", fill="both", expand=True)
        ttk.Label(column, text="Disabled units", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        frame, box = widgets.list_box(column, 12, toggle=True)
        frame.pack(fill="both", expand=True)
        families = sorted({stats["metadata"]["family"] for stats in world.unit_library.values()})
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
            if kind is str or isinstance(kind, tuple):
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

    def changes(self):
        values = self._read()
        meta = self.app.world.meta
        settings = {**meta.get("scenario_settings", {}), **values,
                    "diplomacy_conditions": copy.deepcopy(self.diplomacy.entries)}
        box = self.disabled_units
        chosen = [box.families[i] for i in box.curselection()]
        if chosen:
            settings["unit_disabled"] = chosen
        else:
            settings.pop("unit_disabled", None)
        return [(meta, "scenario_settings", settings)]
