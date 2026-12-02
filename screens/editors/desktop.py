"""Tk menus and inspector for the desktop Pygame map editor."""

from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk

import pygame

import data.constants as c
from data import queries
from data.io import country_io
from data.map import save_map
from data.map.editor_geometry import imported_geometry
from screens.game.map_launch import open_new_map
from ui.navigation import modal_stack
from ui.rendering import country_names


async def write_scenario_copy(game_map, destination, geometry=None):
    destination = Path(destination).resolve()
    queries.validated_scenario_name(destination.name)
    if destination.exists():
        raise FileExistsError(destination)
    original_name = game_map.session.editor_scenario_name
    try:
        with TemporaryDirectory(dir=destination.parent) as temporary:
            staged = Path(temporary) / destination.name
            if not await save_map.save_map_data(game_map, save_path=staged, geometry=geometry):
                raise OSError("The scenario could not be saved. See the game log for details.")
            if destination.exists():
                raise FileExistsError(destination)
            staged.rename(destination)
    finally:
        game_map.session.editor_scenario_name = original_name


class DesktopEditor:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Twilight of Eurasia Map Editor")
        self.root.protocol("WM_DELETE_WINDOW", self.request_close)
        self.game_map = self.source = self.pending = None
        self.running = True
        self.saved_history = self.shown_province = self.shown_revision = None
        self.country = tk.StringVar(value="Unclaimed")
        self.country_name = tk.StringVar()
        self.mode = tk.StringVar(value="INSPECT")
        self.province_label = tk.StringVar()
        self.buildings = tk.StringVar()
        self.resources = tk.StringVar()
        self.status = tk.StringVar()
        self.build_menu()
        self.build_inspector()

    def build_menu(self):
        menu = tk.Menu(self.root)
        file_menu = tk.Menu(menu, tearoff=False)
        for text, action in (("Open Scenario…", "open"), ("Save Scenario Copy…", "save"),
                             ("Import Province Image…", "import")):
            file_menu.add_command(label=text, command=lambda action=action: self.enqueue(action))
        file_menu.add_separator()
        file_menu.add_command(label="Close Editor", command=self.request_close)
        menu.add_cascade(label="File", menu=file_menu)

        edit = tk.Menu(menu, tearoff=False)
        for text, key, operation in (("Undo", "z", queries.restore_editor_state),
                                     ("Redo", "y", queries.redo_editor_state)):
            def invoke(event=None, operation=operation):
                self.change_history(operation)
                return "break"

            edit.add_command(label=text, accelerator=f"Ctrl+{key.upper()}", command=invoke)
            self.root.bind(f"<Control-{key}>", invoke)
        menu.add_cascade(label="Edit", menu=edit)

        tools = tk.Menu(menu, tearoff=False)
        for mode, label in (("INSPECT", "Inspect"), ("NATION", "Paint Ownership"), ("CORE", "Paint Cores")):
            tools.add_radiobutton(label=label, variable=self.mode, value=mode, command=self.set_tool)
        menu.add_cascade(label="Tools", menu=tools)
        self.root.config(menu=menu)

    def build_inspector(self):
        panel = ttk.Frame(self.root, padding=12)
        panel.grid(sticky="nsew")
        self.root.columnconfigure(0, weight=1)
        panel.columnconfigure(1, weight=1)
        ttk.Label(panel, text="Brush country").grid(row=0, column=0, sticky="w")
        self.country_list = ttk.Combobox(panel, textvariable=self.country, state="readonly", width=28)
        self.country_list.grid(row=0, column=1, sticky="ew")
        self.country_list.bind("<<ComboboxSelected>>", self.select_country)
        ttk.Label(panel, text="Country name").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(panel, textvariable=self.country_name).grid(row=1, column=1, sticky="ew")
        ttk.Button(panel, text="Set Name", command=self.rename_country).grid(row=2, column=0, sticky="w")
        ttk.Button(panel, text="Set Map Color…", command=self.recolor_country).grid(row=2, column=1, sticky="w")
        ttk.Separator(panel).grid(row=3, columnspan=2, sticky="ew", pady=12)
        ttk.Label(panel, textvariable=self.province_label, wraplength=390).grid(row=4, columnspan=2, sticky="w")
        for row, label, value in ((5, "Buildings (comma-separated)", self.buildings),
                                  (6, "Deposits (e.g. Oil=20)", self.resources)):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(panel, textvariable=value, width=32).grid(row=row, column=1, sticky="ew")
        ttk.Button(panel, text="Apply Province Changes", command=self.apply_province).grid(row=7, columnspan=2, sticky="w")
        ttk.Label(panel, textvariable=self.status, wraplength=390).grid(row=8, columnspan=2, sticky="w", pady=(10, 0))

    def ready(self):
        return (self.game_map is not None and modal_stack.active() is None
                and queries.can_bulk_edit_map(self.game_map))

    def enqueue(self, action):
        if (action == "open" and self.game_map is None) or self.ready():
            self.pending = action

    def open_initial(self, app, source):
        if source:
            self.open_scenario(app, source)
        else:
            self.enqueue("open")

    def open_scenario(self, app, path):
        source = Path(path).resolve()
        for name in ("map_data.json", "id_map.png", "terrain.png"):
            if not (source / name).is_file():
                raise ValueError(f"This scenario folder is missing {name}.")
        previous = app.active_state
        open_new_map(app, load_path=str(source), is_scenario=True, force_editor=True, skip_initial_income=True)
        self.game_map = app.states["MAP"]
        self.game_map.desktop_editor = True
        app.active_state = self.game_map
        self.game_map.on_enter(app, previous)
        self.source = source
        self.saved_history = self.game_map.session.editor_revision
        self.shown_province = None
        choices = [name for name in self.game_map.world.nation_data
                   if queries.is_playable(name, self.game_map.world.nation_data)]
        self.country_list["values"] = ("Unclaimed", *sorted(choices))
        self.country.set("Unclaimed")
        self.select_country()
        self.set_tool()
        self.refresh_province(force=True)
        self.status.set(f"Opened {source.name}")

    def set_tool(self):
        if self.ready():
            self.game_map.editor_mode = self.mode.get()
            self.game_map.set_editor_selection_tool("BRUSH")
            self.refresh_province(force=True)

    def select_country(self, event=None):
        if self.ready():
            key = self.country.get()
            self.game_map.brush_nation = key
            self.country_name.set(self.game_map.world.nation_data.get(key, {}).get("name", key))

    def rename_country(self):
        name = self.country_name.get().strip()
        if name:
            self.apply_country("name", name)

    def recolor_country(self):
        if self.ready():
            current = self.game_map.nation_colors.get(self.country.get(), (128, 128, 128))
            value, _ = colorchooser.askcolor(color="#%02x%02x%02x" % tuple(current), parent=self.root)
            if value:
                self.apply_country("color", tuple(round(channel) for channel in value))

    def apply_country(self, field, value):
        if not self.ready():
            return
        nation_data = self.game_map.world.nation_data
        key = self.country.get()
        if not queries.is_playable(key, nation_data) or nation_data[key].get(field) == value:
            return
        queries.save_editor_state(self.game_map)
        queries.apply_country_appearance(nation_data, key, {field: value})
        self.game_map.nation_colors = country_io.nation_colors_from(nation_data)
        country_names.clear_country_name_cache(self.game_map)
        self.game_map.refresh_map_layers("political", "cores")
        self.refresh_province(force=True)

    def refresh_province(self, *, force=False):
        province = self.game_map.selected_province
        revision = self.current_edit()
        if not force and self.shown_province is province and self.shown_revision is revision:
            return
        self.shown_province = province
        self.shown_revision = revision
        if province is None:
            self.province_label.set("Choose Inspect, then click a province on the map.")
            self.buildings.set("")
            self.resources.set("")
            return
        owner = queries.get_country_display_name(province["owner"], self.game_map.world.nation_data)
        self.province_label.set(f"Province {province['id']} · {owner} · {province['terrain']}")
        self.buildings.set(", ".join(province.get("buildings", [])))
        self.resources.set(", ".join(f"{key}={value}" for key, value in province.get("resources", {}).items()))

    def apply_province(self):
        if not self.ready() or self.shown_province is None:
            return
        province = self.shown_province
        try:
            buildings = [part.strip() for part in self.buildings.get().split(",") if part.strip()]
            unknown = set(buildings) - queries.get_building_library(self.game_map).keys() - set(province["buildings"])
            if unknown:
                raise ValueError(f"Unknown building: {', '.join(sorted(unknown))}")
            resources = {}
            deposit_names = {key.casefold(): key for key in c.NATURAL_RESOURCE_OUTPUTS}
            deposit_names.update({key.casefold(): key for key in province.get("resources", {})})
            for entry in self.resources.get().split(","):
                if entry.strip():
                    name, separator, amount = entry.partition("=")
                    if not separator or not name.strip() or not amount.strip().isascii() or not amount.strip().isdecimal():
                        raise ValueError("Use name=amount with a nonnegative whole number for each resource.")
                    deposit = deposit_names.get(name.strip().casefold())
                    if deposit is None:
                        raise ValueError(f"Unknown deposit: {name.strip()}")
                    resources[deposit] = int(amount)
        except ValueError as exc:
            messagebox.showerror("Invalid Province Data", str(exc), parent=self.root)
            return
        if buildings == province.get("buildings", []) and resources == province.get("resources", {}):
            return
        queries.save_editor_state(self.game_map)
        province.update(buildings=buildings, resources=resources)
        self.game_map.invalidate_map_presentation_cache()
        self.game_map.refresh_ui()
        self.status.set(f"Updated province {province['id']}")

    def change_history(self, operation):
        if self.ready():
            operation(self.game_map)
            self.refresh_province(force=True)
            self.select_country()

    def current_edit(self):
        return self.game_map.session.editor_revision

    def confirm_discard(self):
        if self.game_map is None or self.current_edit() is self.saved_history:
            return True
        return messagebox.askyesno("Unsaved Changes", "Discard changes since the last scenario copy?", parent=self.root)

    def request_close(self):
        if self.confirm_discard():
            self.running = False

    def save_destination(self):
        initial = self.source.parent if self.source else Path.cwd()
        parent = filedialog.askdirectory(parent=self.root, initialdir=initial, title="Choose a folder for the scenario copy")
        if not parent:
            return None
        name = simpledialog.askstring("Scenario Copy", "Name of the new scenario folder", parent=self.root)
        if name:
            name = queries.validated_scenario_name(name)
            if name:
                return Path(parent) / name

    async def update(self, app):
        self.root.update()
        if not self.running:
            return False
        action, self.pending = self.pending, None
        try:
            if action == "open" and self.confirm_discard():
                source = filedialog.askdirectory(parent=self.root, initialdir=self.source or Path.cwd(), title="Open Scenario")
                if source:
                    self.open_scenario(app, source)
            elif action == "save":
                destination = self.save_destination()
                if destination is not None:
                    await write_scenario_copy(self.game_map, destination)
                    self.saved_history = self.current_edit()
                    self.status.set(f"Saved {destination}")
            elif action == "import":
                image = filedialog.askopenfilename(parent=self.root, title="Import Province Image", filetypes=[("PNG image", "*.png")])
                if image:
                    geometry = imported_geometry(self.game_map, image)
                    destination = self.save_destination()
                    if destination is not None:
                        await write_scenario_copy(self.game_map, destination, geometry)
                        self.open_scenario(app, destination)
        except (OSError, ValueError, MemoryError, pygame.error) as exc:
            messagebox.showerror("Map Editor", str(exc), parent=self.root)
        if self.game_map is not None:
            self.refresh_province()
        return True

    def close(self):
        self.root.destroy()
