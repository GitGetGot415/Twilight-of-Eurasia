"""The editor's side tabs: Province, Country, States, Scenario and Events.

Province edits apply at once. Country and Scenario forms apply with their
Apply button, so a map edit never overwrites what is being typed.
"""

import copy
import random
import tkinter as tk
from tkinter import colorchooser, messagebox, simpledialog, ttk

from PIL import Image, ImageTk

import data.constants as c
from data.game_state import DAYS_PER_MONTH
from data.queries.geometry import get_victory_points
from map_editor import diplomacy, widgets, windows
from map_editor.widgets import ChoiceBox
from map_editor.world import DEFAULT_IMAGE, DELETE, TERRAIN_COLORS, country_image, image_files, is_water

# Reset on a new country copied from another, so it starts with no relations
# and no industry orders. Its flag and portrait go too, so it uses its own.
NEW_COUNTRY_FIELDS = {
    "manpower": 0, "construction": [], "production": [], "stockpile": {}, "deployments": [],
    "leader_name": "", "leader_title": "",
    "at_war_with": [],
    "puppets": [], "master": "", "armies": [], "temp_modifiers": {},
    "requests": [], "inbox": [], "relations": {},
    "war_durations": {}, "scripted_events": [], "focus_tree": {}, "military_access": [], "guarantees": [],
}
RECOMMENDATION_RANKS = ("major", "minor")
# A country's own text for its locked diplomatic actions (actions.locked_reason).
OWN_LOCKED_TEXT = "diplomacy_locked_text"
RESERVED_COUNTRY_IDS = set(c.UNPLAYABLE_NATIONS)


def _hex(color):
    return "#%02x%02x%02x" % tuple(color)


class StatsTable(ttk.Frame):
    def __init__(self, master, scale, name, height, *, countries=False):
        super().__init__(master)
        columns = [("name", name, 113), ("provinces", "Prov.", 45)]
        if countries:
            columns.append(("states", "States", 49))
        columns += [("factories", "Fac.", 42), ("victory_points", "VP", 40),
                    ("civilian", "Civ.", 40), ("military", "Mil.", 40), ("dockyards", "Dock.", 44),
                    ("units", "Units", 48)]
        self.columns = {key: label for key, label, _ in columns}
        self.sort_key, self.descending = "name", False
        self.rows = {}
        self.tree = ttk.Treeview(self, columns=tuple(self.columns), show="headings", selectmode="browse", height=height)
        vertical = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        horizontal = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        for key, _, width in columns:
            self.tree.column(key, width=round(width * scale), stretch=False, anchor="w" if key == "name" else "e")
        self.configure(width=round(300 * scale), height=self.tree.winfo_reqheight() + horizontal.winfo_reqheight())
        self.grid_propagate(False)
        self._update_headings()

    def _update_headings(self):
        for key, label in self.columns.items():
            arrow = (" ↓" if self.descending else " ↑") if key == self.sort_key else ""
            self.tree.heading(key, text=label + arrow, command=lambda key=key: self._sort_by(key))

    def _sort_by(self, key):
        self.descending = not self.descending if key == self.sort_key else key != "name"
        self.sort_key = key
        self._update_headings()
        self._reorder()
        if name := self.selected():
            self.tree.see(name)

    def _reorder(self):
        names = sorted(self.rows, key=str.casefold)
        if self.sort_key != "name":
            names.sort(key=lambda name: self.rows[name][self.sort_key], reverse=self.descending)
        elif self.descending:
            names.reverse()
        for index, name in enumerate(names):
            self.tree.move(name, "", index)

    def selected(self):
        return next(iter(self.tree.selection()), None)

    def set_rows(self, rows, selected):
        self.rows = rows
        for name in self.tree.get_children():
            if name not in rows:
                self.tree.delete(name)
        for name, stats in rows.items():
            values = (name, *(f"{stats[key]:,}" for key in self.columns if key != "name"))
            if self.tree.exists(name):
                self.tree.item(name, values=values)
            else:
                self.tree.insert("", "end", iid=name, values=values)
        self._reorder()
        if selected in rows and self.selected() != selected:
            self.tree.selection_set(selected)
            self.tree.see(selected)


class ProvincePanel(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=6)
        self.app = app
        self.province = None
        self._core_names = []
        world = app.world
        self.columnconfigure(1, weight=1)

        self.header = ttk.Label(self, text="No province selected", font=("Segoe UI", 10, "bold"))
        self.header.grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        ttk.Button(self, text="Split", command=self._split).grid(row=0, column=2, sticky="e")

        self.owner = ChoiceBox(self)
        self.owner.bind("<<ComboboxSelected>>", lambda e: self._set_owner())
        self.terrain = ChoiceBox(self, values=list(TERRAIN_COLORS))
        self.terrain.bind("<<ComboboxSelected>>", lambda e: self._set_terrain())
        self.state_name = ttk.Entry(self)
        self.state_name.bind("<Return>", lambda e: self._set_state())
        # Positive points make this province the state's city.
        self.victory_points = ttk.Spinbox(self, from_=0, to=999, width=6)
        self.victory_points.bind("<Return>", lambda e: self._set_city())
        # The most factories the state's city can hold; empty goes back to the default for the state's size.
        self.building_slots = ttk.Spinbox(self, from_=0, to=999, width=6)
        self.building_slots.bind("<Return>", lambda e: self._set_building_slots())
        # The state's population, which its manpower comes from; empty means none.
        self.population = ttk.Entry(self, width=14)
        self.population.bind("<Return>", lambda e: self._set_population())
        for row, (label, widget) in enumerate((("State owner", self.owner), ("Terrain", self.terrain),
                                               ("State", self.state_name), ("City VP", self.victory_points),
                                               ("Max buildings", self.building_slots),
                                               ("Population", self.population)), start=1):
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w", pady=2)
            narrow = (self.victory_points, self.building_slots, self.population)
            widget.grid(row=row, column=1, sticky="w" if widget in narrow else "ew", pady=2)
        ttk.Button(self, text="Set", width=5, command=self._set_state).grid(row=3, column=2, padx=(4, 0))
        ttk.Button(self, text="Set", width=5, command=self._set_city).grid(row=4, column=2, padx=(4, 0))
        # A capital city is drawn as a star.
        self.capital = tk.BooleanVar()
        self.capital_box = ttk.Checkbutton(self, text="Capital", variable=self.capital, command=self._set_capital)
        self.capital_box.grid(row=4, column=1, sticky="e")
        self.building_slots_set = ttk.Button(self, text="Set", width=5, command=self._set_building_slots)
        self.building_slots_set.grid(row=5, column=2, padx=(4, 0))
        self.population_set = ttk.Button(self, text="Set", width=5, command=self._set_population)
        self.population_set.grid(row=6, column=2, padx=(4, 0))

        self.cores = self._section(7, "State cores", (), (
            ("Add", self._add_core), ("Remove", self._remove_core)))
        self.buildings = self._section(9, "State buildings", world.building_names, (
            ("Add", self._add_building), ("Remove", self._remove_building)))
        self.units = self._section(11, "Units", sorted(world.unit_library), (
            ("Add", self._add_unit), ("Remove", self._remove_unit)), multiple=True)
        # The owner of the units selected in the list (Ctrl or Shift selects several).
        owner_row = ttk.Frame(self.units.controls.master)
        owner_row.pack(fill="x", pady=(2, 0))
        ttk.Label(owner_row, text="Owner").pack(side="left")
        self.unit_owner = ChoiceBox(owner_row)
        self.unit_owner.pack(side="left", fill="x", expand=True, padx=(4, 0))
        self.unit_owner.bind("<<ComboboxSelected>>", lambda e: self._set_unit_owner())
        self.units.bind("<<ListboxSelect>>", lambda e: self._show_unit_owner())

    def _section(self, row, title, choices, buttons, *, multiple=False):
        ttk.Label(self, text=title, font=("Segoe UI", 9, "bold")).grid(
            row=row, column=0, columnspan=3, sticky="w", pady=(8, 2))
        frame = ttk.Frame(self)
        frame.grid(row=row + 1, column=0, columnspan=3, sticky="nsew")
        list_frame, box = widgets.list_box(frame, 4, multiple=multiple)
        list_frame.pack(fill="both", expand=True)
        controls = ttk.Frame(frame)
        controls.pack(fill="x", pady=(2, 0))
        box.choice = None
        if choices is not None:
            box.choice = ChoiceBox(controls, values=choices, width=12)
            if choices:
                box.choice.set(choices[0])
            box.choice.pack(side="left", fill="x", expand=True)
        box.controls = controls
        box.buttons = [ttk.Button(controls, text=text, command=command) for text, command in buttons]
        for button in box.buttons:
            button.pack(side="left", padx=(4, 0))
        return box

    def load(self, province):
        # An edit reloads the same province; its selected units stay selected.
        kept = self.units.curselection() if province is not None and province is self.province else ()
        self.province = province
        names = self.app.country_names()
        countries = [name for name in names if name not in c.UNPLAYABLE_NATIONS]
        self.owner.configure(values=names)
        self.unit_owner.configure(values=countries)
        land = province is not None and not is_water(province)
        members = self.app.world.state_provinces(province.get("state")) if land else []
        city = next((p for p in members if get_victory_points(p)), None)
        building_control_state = "normal" if city is not None else "disabled"
        self.buildings.choice.configure(state=building_control_state)
        for button in (*self.buildings.buttons, self.building_slots_set, self.population_set):
            button.configure(state=building_control_state)
        for entry, value in ((self.building_slots, lambda: city.get(
                                  "building_slots", self.app.world.default_building_slots(city["state"]))),
                             (self.population, lambda: city.get("population", ""))):
            entry.configure(state="normal")
            entry.delete(0, "end")
            if city is not None:
                entry.insert(0, value())
            entry.configure(state=building_control_state)
        is_city = province is not None and bool(get_victory_points(province))
        self.capital.set(is_city and bool(province.get("capital")))
        self.capital_box.configure(state="normal" if is_city else "disabled")
        self.owner.configure(state="normal" if members else "disabled")
        self.cores.choice.configure(values=countries, state="normal" if members else "disabled")
        if self.cores.choice.get() not in countries:
            self.cores.choice.set("")
        for button in self.cores.buttons:
            button.configure(state="normal" if members else "disabled")
        self._core_names = list(dict.fromkeys(core for p in members for core in p["cores"])) if members else []
        if province is None:
            self.header.configure(text="No province selected")
            for widget in (self.owner, self.terrain):
                widget.set("")
            for entry in (self.state_name, self.victory_points):
                entry.delete(0, "end")
            for box in (self.cores, self.buildings, self.units):
                widgets.fill(box, [])
            return
        self.header.configure(text=f"Province {province['id']}  {tuple(province['map_color'])}")
        owners = {p["owner"] for p in members} if members else {province["owner"]}
        self.owner.set(owners.pop() if len(owners) == 1 else "")
        self.terrain.set(province["terrain"])
        for entry, value in ((self.state_name, province.get("state", "")),
                             (self.victory_points, get_victory_points(province))):
            entry.delete(0, "end")
            entry.insert(0, value)
        widgets.fill(self.cores, self._core_names)
        widgets.fill(self.buildings, city["buildings"] if city is not None else ())
        widgets.fill(self.units, [f"{unit.get('custom_name') or unit['type']}  ({unit['owner']})"
                           for unit in province["units"]])
        for index in kept:
            if index < len(province["units"]):
                self.units.selection_set(index)
        self._show_unit_owner()

    def _edit(self, changes):
        if self.province is not None:
            self.app.edit(changes)

    def _split(self):
        """A new province like this one, ready to be drawn with the Draw tool."""
        if self.province is None:
            return
        index = self.app.world.new_province(self.province)
        self.app.select(index)
        self.app.draw_whole_province.set(False)
        self.app.tool.set("draw")
        self.app.changed()
        self.app.status.set("New province made. Draw its area over the old one with the Draw tool.")

    def _set_owner(self):
        if self.province is not None:
            self._edit(self.app.world.owner_changes(self.province, self.owner.get()))

    def _set_terrain(self):
        if self.province is not None:
            self.app.world.set_terrain([self.province], self.terrain.get())
            self.app.changed()

    def _set_state(self):
        if self.province is not None:
            self._edit(self.app.world.state_changes([self.province], self.state_name.get().strip()))

    def _set_city(self):
        """Set the city's victory points on the selected province."""
        if self.province is None:
            return
        if not self.province.get("state") or is_water(self.province):
            messagebox.showinfo("City", "Only a province in a state can be a city.")
            return
        try:
            points = int(self.victory_points.get() or 0)
        except ValueError:
            return
        if points <= 0 and get_victory_points(self.province) and self.province["buildings"]:
            self.app.status.set("Move the city or clear its buildings first.")
            return
        self._edit(self.app.world.city_changes(self.province, points))

    def _set_capital(self):
        """Make the selected city a capital, or a plain city again."""
        if self.province is None or not get_victory_points(self.province):
            return
        self._edit([(self.province, "capital", True if self.capital.get() else DELETE)])

    def _set_building_slots(self):
        """Set the state's building limit on its city; empty goes back to the default."""
        city = self._building_city()
        if city is None:
            return
        text = self.building_slots.get().strip()
        if not text:
            if "building_slots" in city:
                self._edit([(city, "building_slots", DELETE)])
            return
        try:
            slots = int(text)
        except ValueError:
            return
        if slots >= 0 and slots != city.get("building_slots"):
            self._edit([(city, "building_slots", slots)])

    def _set_population(self):
        """Set the state's population on its city; empty removes it."""
        city = self._building_city()
        if city is None:
            return
        text = self.population.get().strip().replace(",", "")
        if not text:
            if "population" in city:
                self._edit([(city, "population", DELETE)])
            return
        try:
            population = int(text)
        except ValueError:
            return
        if population >= 0 and population != city.get("population"):
            self._edit([(city, "population", population)])

    def _add_core(self):
        if self.province is not None:
            self._edit(self.app.world.core_changes(self.province, self.cores.choice.get(), True))

    def _remove_core(self):
        index = widgets.selected(self.cores)
        if self.province is not None and index is not None:
            self._edit(self.app.world.core_changes(self.province, self._core_names[index], False))

    def _add_building(self):
        city = self._building_city()
        building = self.buildings.choice.get()
        if city is not None and building:
            self._edit([(city, "buildings", city["buildings"] + [building])])

    def _remove_building(self):
        city = self._building_city()
        index = widgets.selected(self.buildings)
        if city is not None and index is not None:
            buildings = city["buildings"]
            self._edit([(city, "buildings", buildings[:index] + buildings[index + 1:])])

    def _building_city(self):
        if self.province is None or is_water(self.province):
            return None
        return self.app.world.state_city(self.province.get("state"))

    def _add_unit(self):
        province, unit_type = self.province, self.units.choice.get()
        if province is None or not unit_type:
            return
        # Ships placed at sea belong to the brush country.
        owner = self.app.brush_country.get() if is_water(province) else province["owner"]
        if owner not in self.app.world.nations or owner in c.UNPLAYABLE_NATIONS:
            messagebox.showinfo("Add unit", f"{owner or 'No country'} cannot own units. "
                                "Choose a brush country for ships at sea.")
            return
        self._edit([(province, "units", province["units"] + [self.app.world.new_unit(unit_type, owner)])])

    def _remove_unit(self):
        chosen = set(self.units.curselection())
        if self.province is not None and chosen:
            self.units.selection_clear(0, "end")
            units = self.province["units"]
            self._edit([(self.province, "units", [unit for i, unit in enumerate(units) if i not in chosen])])

    def _selected_units(self):
        units = self.province["units"] if self.province is not None else []
        return [units[i] for i in self.units.curselection() if i < len(units)]

    def _show_unit_owner(self):
        """The owner box shows the selected units' owner, or nothing when they differ."""
        owners = {unit["owner"] for unit in self._selected_units()}
        self.unit_owner.set(owners.pop() if len(owners) == 1 else "")

    def _set_unit_owner(self):
        units, owner = self._selected_units(), self.unit_owner.get()
        if not units:
            messagebox.showinfo("Unit owner", "Select the units to change in the Units list first.")
            self._show_unit_owner()
            return
        if owner not in self.app.world.nations or owner in c.UNPLAYABLE_NATIONS:
            return
        # Units are replaced rather than changed in place, so undo puts the old ones back.
        chosen = {id(unit) for unit in units}
        self._edit([(self.province, "units", [dict(unit, owner=owner) if id(unit) in chosen else unit
                                              for unit in self.province["units"]])])


class CountryPanel(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=6)
        self.app = app
        self.country = None
        self.color = None
        self.images = {}
        self._previews = {}
        self._image_choices = {}
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)

        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self.refresh())
        ttk.Label(self, text="Search").grid(row=0, column=0, sticky="w")
        ttk.Entry(self, textvariable=self.search).grid(row=0, column=1, columnspan=2, sticky="ew", pady=2)
        self.table = StatsTable(self, app.scale, "Country", 7, countries=True)
        self.table.grid(row=1, column=0, columnspan=3, sticky="nsew", pady=(2, 4))
        self.table.tree.bind("<<TreeviewSelect>>", self._on_list_select)
        _buttons = ttk.Frame(self)
        _buttons.grid(row=2, column=0, columnspan=3, sticky="ew")
        for text, command in (("New...", self._new_country), ("Rename...", self._rename_country),
                              ("Delete", self._delete_country)):
            ttk.Button(_buttons, text=text, command=command).pack(side="left", padx=(0, 4))

        self.key_label = ttk.Label(self, font=("Segoe UI", 10, "bold"))
        self.key_label.grid(row=3, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Label(self, text="ID").grid(row=4, column=0, sticky="w", pady=2)
        self.id_entry = ttk.Entry(self)
        self.id_entry.grid(row=4, column=1, columnspan=2, sticky="ew", pady=2)
        self.fields = {}
        # The diplomacy locked text replaces the scenario's own for this country; empty keeps that.
        for row, (field, label) in enumerate((("name", "Name"), ("adjective", "Adjective"),
                                              ("leader_name", "Leader name"), ("leader_title", "Leader title"),
                                              (OWN_LOCKED_TEXT, "Diplomacy locked text")),
                                             start=5):
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w", pady=2)
            self.fields[field] = ttk.Entry(self)
            self.fields[field].grid(row=row, column=1, columnspan=2, sticky="ew", pady=2)
        row += 1
        self.playable = tk.BooleanVar()
        ttk.Checkbutton(self, text="Playable", variable=self.playable).grid(row=row, column=0, columnspan=2,
                                                                             sticky="w")
        ttk.Label(self, text="Color").grid(row=row + 1, column=0, sticky="w", pady=2)
        self.swatch = tk.Button(self, width=6, relief="groove", command=self._choose_color)
        self.swatch.grid(row=row + 1, column=1, sticky="w", pady=2)

        images = ttk.Frame(self)
        images.grid(row=row + 2, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        images.columnconfigure((0, 1), weight=1)
        for column, (field, title) in enumerate((("flag_data", "Flag"), ("portrait_data", "Portrait"))):
            box = ttk.Frame(images)
            box.grid(row=0, column=column, sticky="new", padx=(0, 6 if column == 0 else 0))
            ttk.Label(box, text=title).pack(anchor="w")
            preview = ttk.Label(box)
            preview.pack(anchor="w", pady=2)
            self._previews[field] = preview
            # A file in assets/flags or assets/portraits, or the country's own.
            choice = ChoiceBox(box, values=[DEFAULT_IMAGE, *image_files(field)], width=16)
            choice.pack(fill="x")
            choice.bind("<<ComboboxSelected>>", lambda _event, f=field: self._choose_image(f))
            self._image_choices[field] = choice

        apply_row = ttk.Frame(self)
        apply_row.grid(row=row + 3, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Button(apply_row, text="Apply", command=self._apply).pack(side="left")
        editors = ttk.Frame(self)
        editors.grid(row=row + 4, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        for index, (text, window) in enumerate((
                ("Research...", windows.ResearchWindow), ("Focus tree...", windows.FocusTreeWindow),
                ("Events...", windows.EventsWindow), ("Diplomacy...", diplomacy.DiplomacyWindow),
                ("Generals...", windows.GeneralsWindow), ("Decisions...", windows.DecisionsWindow),
                ("National modifiers...", windows.NationalModifiersWindow))):
            ttk.Button(editors, text=text, command=lambda w=window: self._open(w)).grid(
                row=index // 2, column=index % 2, sticky="ew", padx=(0, 4), pady=(0, 4))
        editors.columnconfigure((0, 1), weight=1)

    def refresh(self):
        """Refresh the table without reloading the editable form."""
        needle = self.search.get().strip().lower()
        nations = self.app.world.nations
        stats = self.app.world.country_statistics()
        self.table.set_rows({name: totals for name, totals in stats.items()
                             if needle in name.lower() or needle in str(nations[name].get("name", "")).lower()},
                            self.country)

    def load_form(self):
        name = self.app.brush_country.get()
        record = self.app.world.nations.get(name)
        self.country = name if record is not None else None
        self.key_label.configure(text=name if record is not None else "No country selected")
        self.id_entry.configure(state="normal")
        self.id_entry.delete(0, "end")
        if record is not None and name not in RESERVED_COUNTRY_IDS:
            self.id_entry.insert(0, name)
        else:
            if record is not None:
                self.id_entry.insert(0, name)
            self.id_entry.configure(state="disabled")
        for field, entry in self.fields.items():
            entry.delete(0, "end")
            if record is not None:
                entry.insert(0, str(record.get(field, "")))
        self.playable.set(bool(record and record.get("is_playable")))
        self.color = list(record["color"]) if record and "color" in record else None
        self.swatch.configure(background=_hex(self.color) if self.color else "SystemButtonFace")
        self.images = {field: record.get(field) for field in self._previews} if record else {}
        for field, choice in self._image_choices.items():
            choice.set(self.images.get(field) or DEFAULT_IMAGE)
        self._show_images()
        self.refresh()

    def _show_images(self):
        for field, label in self._previews.items():
            if self.country is None:
                label.configure(image="")
                continue
            image = country_image(self.images, self.country, field)
            height = round(48 * self.app.scale)
            width = round(image.width * height / image.height)
            label.photo = ImageTk.PhotoImage(image.resize((width, height), Image.NEAREST))
            label.configure(image=label.photo)

    def _choose_image(self, field):
        if self.country is not None:
            chosen = self._image_choices[field].get()
            self.images[field] = None if chosen in ("", DEFAULT_IMAGE) else chosen
            self._show_images()

    def _on_list_select(self, _event):
        name = self.table.selected()
        if name and name != self.country:
            self.app.brush_country.set(name)

    def _choose_color(self):
        if self.country is None:
            return
        _rgb, chosen = colorchooser.askcolor(_hex(self.color) if self.color else None, parent=self)
        if chosen:
            self.color = [int(chosen[i:i + 2], 16) for i in (1, 3, 5)]
            self.swatch.configure(background=chosen)

    def _apply(self):
        if self.country is None:
            return
        world = self.app.world
        new_id = self.id_entry.get().strip()
        renamed = new_id != self.country
        if renamed:
            if not new_id:
                messagebox.showerror("Country ID", "Country ID cannot be empty.", parent=self)
                return
            if self.country in RESERVED_COUNTRY_IDS:
                messagebox.showerror("Country ID", f"{self.country} cannot be renamed.", parent=self)
                return
            if new_id in RESERVED_COUNTRY_IDS:
                messagebox.showerror("Country ID", f"{new_id} is a reserved ID.", parent=self)
                return
            if new_id in world.nations:
                messagebox.showerror("Country ID", f"{new_id} already exists.", parent=self)
                return

        with world.step():
            if renamed:
                world.rename_country(self.country, new_id)
                self.country = new_id
            record = world.nations[self.country]
            changes = [(record, field, entry.get().strip() or (DELETE if field == OWN_LOCKED_TEXT else ""))
                       for field, entry in self.fields.items()]
            changes.append((record, "is_playable", self.playable.get()))
            if self.color:
                changes.append((record, "color", self.color))
            changes += [(record, field, value or DELETE) for field, value in self.images.items()]
            changed = world.apply(changes) or renamed
        if renamed and self.app.brush_country.get() != self.country:
            self.app.brush_country.set(self.country)
        if changed:
            self.app.changed(reload_forms=True)

    def _open(self, window):
        if self.country is None:
            return
        if window is diplomacy.DiplomacyWindow and self.country in c.UNPLAYABLE_NATIONS:
            messagebox.showinfo("Diplomacy", f"{self.country} cannot have diplomatic relations.", parent=self)
            return
        if window is windows.NationalModifiersWindow and not self.app.world.nations[self.country].get("modifiers"):
            messagebox.showinfo("National modifiers", "This country has no starting modifiers.", parent=self)
            return
        window(self.app, self.country)

    def _ask_name(self, title, prompt, initial=""):
        name = (simpledialog.askstring(title, prompt, initialvalue=initial, parent=self) or "").strip()
        if not name:
            return None
        if name in RESERVED_COUNTRY_IDS:
            messagebox.showerror(title, f"{name} is a reserved ID.", parent=self)
            return None
        if name in self.app.world.nations:
            messagebox.showerror(title, f"{name} already exists.", parent=self)
            return None
        return name

    def _new_country(self):
        world = self.app.world
        key = self._ask_name("New country", "Name of the new country:")
        if key is None:
            return
        base = world.nations.get(self.country) or world.nations[next(iter(world.nations))]
        record = copy.deepcopy(base)
        for field, value in NEW_COUNTRY_FIELDS.items():
            if field in record:
                record[field] = copy.deepcopy(value)
        record.pop("flag_data", None)
        record.pop("portrait_data", None)
        record.update(name=key, adjective=key, is_playable=True,
                      color=[random.randint(40, 230) for _ in range(3)])
        world.add_country(key, record)
        self.app.brush_country.set(key)
        self.app.changed(reload_forms=True)

    def _rename_country(self):
        if self.country is None:
            return
        if self.country in RESERVED_COUNTRY_IDS:
            messagebox.showerror("Rename country", f"{self.country} cannot be renamed.", parent=self)
            return
        new = self._ask_name("Rename country", f"New ID for {self.country}. Every province, event, "
                             "focus and relation that names it is updated.", self.country)
        if new is None:
            return
        self.app.world.rename_country(self.country, new)
        self.app.brush_country.set(new)
        self.app.changed(reload_forms=True)

    def _delete_country(self):
        if self.country is None:
            return
        if not messagebox.askyesno("Delete country", f"Delete {self.country}? Its provinces become "
                                   f"{'Unclaimed'}, and its cores, units and every mention of it are removed.",
                                   parent=self):
            return
        self.app.world.delete_country(self.country)
        self.app.brush_country.set("")
        self.app.changed(reload_forms=True)


class StatesPanel(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=6)
        self.app = app
        self.columnconfigure(0, weight=1)
        ttk.Label(self, text="A state and its city share a name. Place the city with the City tool.",
                  wraplength=round(260 * app.scale)).grid(row=0, column=0, columnspan=2, sticky="w")
        self.table = StatsTable(self, app.scale, "State", 16)
        self.table.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=6)
        self.table.tree.bind("<<TreeviewSelect>>", self._on_list_select)
        self.new_name = ttk.Entry(self)
        self.new_name.grid(row=2, column=0, sticky="ew")
        ttk.Button(self, text="Rename", command=self._rename).grid(row=2, column=1, padx=(4, 0))
        ttk.Button(self, text="Delete state", command=self._delete).grid(row=3, column=0, sticky="w", pady=4)
        ttk.Button(self, text="Generate states", command=self._generate).grid(row=3, column=1, padx=(4, 0))
        ttk.Button(self, text="Generate cities", command=self._generate_cities).grid(
            row=4, column=1, padx=(4, 0), sticky="ew")

    def refresh(self):
        self.table.set_rows(self.app.world.state_statistics(), self.app.brush_state.get())

    def _selected(self):
        return self.table.selected()

    def _on_list_select(self, _event):
        name = self._selected()
        if name:
            self.app.brush_state.set(name)
            self.new_name.delete(0, "end")
            self.new_name.insert(0, name)

    def _rename(self):
        old, new = self._selected(), self.new_name.get().strip()
        if old and new and new != old:
            world = self.app.world
            self.app.edit(world.state_changes(world.state_provinces(old), new) + world.state_name_changes(old, new))
            self.app.brush_state.set(new)
            self.refresh()

    def _delete(self):
        name = self._selected()
        if name:
            world = self.app.world
            self.app.edit(world.state_changes(world.state_provinces(name), ""))

    def _generate(self):
        """New states for the land without one, as one undo step."""
        self.app.edit(self.app.world.generated_state_changes())

    def _generate_cities(self):
        """A city for every state without one, as one undo step."""
        self.app.edit(self.app.world.generated_city_changes())


class ScenarioPanel(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master, padding=6)
        self.app = app
        self.columnconfigure(1, weight=1)
        self.day = ttk.Spinbox(self, from_=1, to=DAYS_PER_MONTH, width=6)
        self.month = ttk.Spinbox(self, from_=1, to=12, width=6)
        self.year = ttk.Entry(self, width=8)
        for row, (label, widget) in enumerate((("Start day", self.day), ("Start month", self.month),
                                               ("Start year", self.year))):
            ttk.Label(self, text=label).grid(row=row, column=0, sticky="w", pady=2)
            widget.grid(row=row, column=1, sticky="w", pady=2)
        self.loop_map = tk.BooleanVar()
        ttk.Checkbutton(self, text="Map wraps east to west", variable=self.loop_map).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=2)
        apply_row = ttk.Frame(self)
        apply_row.grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(apply_row, text="Apply", command=self._apply).pack(side="left")
        ttk.Button(apply_row, text="Game rules...", command=lambda: windows.RulesWindow(app)).pack(
            side="left", padx=(4, 0))

        ttk.Label(self, text="Recommended countries", font=("Segoe UI", 9, "bold")).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(14, 2))
        list_frame, self.recommended = widgets.list_box(self, 7)
        list_frame.grid(row=6, column=0, columnspan=2, sticky="nsew")
        self.recommended.bind("<<ListboxSelect>>", lambda e: self._load_recommendation())
        self.pick_country = ChoiceBox(self)
        self.pick_rank = ChoiceBox(self, values=RECOMMENDATION_RANKS, width=8)
        self.pick_rank.set("major")
        text_frame, self.pick_text = widgets.text_box(self, 5)
        for row, (label, widget) in enumerate((("Country", self.pick_country), ("Rank", self.pick_rank),
                                               ("Description", text_frame)), start=7):
            ttk.Label(self, text=label).grid(row=row, column=0,
                                               sticky="nw" if widget is text_frame else "w", pady=2)
            widget.grid(row=row, column=1, sticky="ew" if widget is not self.pick_rank else "w", pady=2)
        buttons = ttk.Frame(self)
        buttons.grid(row=10, column=0, columnspan=2, sticky="w", pady=(4, 0))
        for text, command in (("Add / update", self._save_recommendation), ("Remove", self._remove_recommendation),
                              ("Up", lambda: self._move_recommendation(-1)),
                              ("Down", lambda: self._move_recommendation(1))):
            ttk.Button(buttons, text=text, command=command).pack(side="left", padx=(0, 4))

    def _metadata(self):
        return self.app.world.meta.setdefault("scenario_metadata", {})

    def _entries(self):
        return self._metadata().get("interesting_countries", [])

    def load_form(self):
        meta = self.app.world.meta
        date = meta["date"]
        self.day.set(date["day"])
        self.month.set(date["month"] + 1)
        self.year.delete(0, "end")
        self.year.insert(0, date["year"])
        self.loop_map.set(bool(meta.get("loop_map", True)))
        self.refresh()

    def refresh(self):
        self.pick_country.configure(values=self.app.country_names())
        widgets.fill(self.recommended, [f"{entry['country']} ({entry['rank']})" for entry in self._entries()])

    def _load_recommendation(self):
        index = widgets.selected(self.recommended)
        if index is None:
            return
        entry = self._entries()[index]
        self.pick_country.set(entry["country"])
        self.pick_rank.set(entry["rank"])
        widgets.set_text(self.pick_text, entry.get("description", ""))

    def _set_entries(self, entries, select=None):
        self.app.edit([(self._metadata(), "interesting_countries", entries)])
        if select is not None:
            self.recommended.selection_set(select)

    def _save_recommendation(self):
        country = self.pick_country.get()
        if not country:
            return
        entry = {"country": country, "rank": self.pick_rank.get() or "major",
                 "description": self.pick_text.get("1.0", "end").strip()}
        entries = [dict(item) for item in self._entries()]
        listed = [item["country"] for item in entries]
        if country in listed:
            entries[listed.index(country)] = entry
        else:
            entries.append(entry)
        self._set_entries(entries, listed.index(country) if country in listed else len(entries) - 1)

    def _remove_recommendation(self):
        index = widgets.selected(self.recommended)
        if index is not None:
            self._set_entries([item for i, item in enumerate(self._entries()) if i != index])

    def _move_recommendation(self, offset):
        entries, index = windows.move_item(self._entries(), widgets.selected(self.recommended), offset)
        if index is not None and entries is not self._entries():
            self._set_entries(entries, index)

    def _apply(self):
        meta = self.app.world.meta
        try:
            day, month, year = int(self.day.get()), int(self.month.get()), int(self.year.get())
        except ValueError:
            messagebox.showerror("Scenario", "The start date must be numbers.", parent=self)
            return
        if not (1 <= day <= DAYS_PER_MONTH and 1 <= month <= 12):
            messagebox.showerror("Scenario", f"Days run 1-{DAYS_PER_MONTH} and months 1-12.", parent=self)
            return
        self.app.edit([(meta["date"], "day", day), (meta["date"], "month", month - 1), (meta["date"], "year", year),
                       (meta, "loop_map", self.loop_map.get())], reload_forms=True)


class EventsPanel(ttk.Frame):
    """Scripted events, focus trees and decisions for the whole scenario."""

    def __init__(self, master, app):
        super().__init__(master, padding=6)
        self.app = app
        self.columnconfigure(1, weight=1)
        bold = ("Segoe UI", 9, "bold")
        wrap = round(300 * app.scale)
        ttk.Label(self, text="Countries with scripted events or a focus tree of their own", font=bold,
                  wraplength=wrap).grid(row=0, column=0, columnspan=2, sticky="w")
        list_frame, self.list = widgets.list_box(self, 10)
        list_frame.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(2, 6))
        self.list.bind("<<ListboxSelect>>", self._on_list_select)
        self._listed = []
        ttk.Label(self, text="Country").grid(row=2, column=0, sticky="w")
        self.country = ChoiceBox(self)
        self.country.grid(row=2, column=1, sticky="ew", pady=2)
        buttons = ttk.Frame(self)
        buttons.grid(row=3, column=0, columnspan=2, sticky="w", pady=(2, 0))
        for text, window in (("Scripted events...", windows.EventsWindow), ("Focus tree...", windows.FocusTreeWindow),
                             ("Decisions...", windows.DecisionsWindow)):
            ttk.Button(buttons, text=text, command=lambda w=window: self._open(w)).pack(side="left", padx=(0, 4))

        for row, (title, text, button, command) in enumerate((
                ("Default focus tree", "Every country without a focus tree of its own uses this one.",
                 "Default focus tree...", lambda: windows.FocusTreeWindow(app)),
                ("Default decisions", "Every country has these decisions as well as its own.",
                 "Default decisions...", lambda: windows.DecisionsWindow(app)))):
            top = 4 + row * 3
            ttk.Label(self, text=title, font=bold).grid(row=top, column=0, columnspan=2, sticky="w", pady=(14, 2))
            ttk.Label(self, text=text, wraplength=wrap).grid(row=top + 1, column=0, columnspan=2, sticky="w")
            ttk.Button(self, text=button, command=command).grid(row=top + 2, column=0, columnspan=2,
                                                                sticky="w", pady=(4, 0))

    def refresh(self):
        nations = self.app.world.nations
        names = self.app.country_names()
        self.country.configure(values=names)
        if self.country.get() not in nations:
            self.country.set("")
        self._listed = [name for name in names
                        if nations[name].get("scripted_events") or nations[name].get("focus_tree")]
        lines = []
        for name in self._listed:
            events = len(nations[name].get("scripted_events") or [])
            parts = [f"{events} event{'' if events == 1 else 's'}"] if events else []
            if nations[name].get("focus_tree"):
                parts.append("own focus tree")
            lines.append(f"{name}  ({', '.join(parts)})")
        widgets.fill(self.list, lines)

    def _on_list_select(self, _event):
        index = widgets.selected(self.list)
        if index is not None:
            self.country.set(self._listed[index])

    def _open(self, window):
        country = self.country.get()
        if country in self.app.world.nations:
            window(self.app, country)
        else:
            messagebox.showinfo("Events", "Choose a country first.", parent=self)
