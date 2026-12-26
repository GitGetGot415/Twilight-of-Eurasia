"""The map editor window: menu, toolbar, map and side tabs."""

import ctypes
import json
import os
from pathlib import Path
import sys
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk

import data.constants as c
from data import map_files, starting_defaults
from map_editor import panels, windows
from map_editor.widgets import ChoiceBox, install_undo
from map_editor.map_view import FACTORY_KINDS, MapView
from map_editor.world import TERRAIN_COLORS, MapFolder, is_water

TITLE = "Twilight of Eurasia Map Editor"
# Owner and core tools paint states. Terrain, state membership and cities are
# edited by province. Reshaping can move borders or absorb entire provinces.
TOOL_GROUPS = (
    ("", (("Select", "select"),)),
    ("Paint states", (("Owner", "owner"), ("Add core", "core_add"), ("Remove core", "core_remove"))),
    ("Provinces", (("Terrain", "terrain"), ("State", "state"), ("City", "city"), ("Unit", "unit"))),
    ("Reshape", (("Draw", "draw"), ("Erase", "erase"), ("Cut", "cut"))),
)
TOOL_HINTS = {
    "select": "Click a province to edit it in the Province tab.",
    "owner": "Click or drag to give whole states to the brush country.",
    "core_add": "Click or drag to add the brush country's core to whole states.",
    "core_remove": "Click or drag to remove the brush country's core from whole states.",
    "terrain": "Click or drag over provinces to give them the terrain in the Terrain box.",
    "state": "Click or drag to move provinces into a state and give them its owner and cores.",
    "city": "Click to place a city. Set City VP in Province or rename it in States.",
    "unit": "Click or drag to add or remove units. Ctrl+click picks a unit from the province.",
    "draw": "Drag to move borders: the brush gives map pixels to the selected province "
            "(Ctrl+click picks it).",
    "erase": "Drag to remove map pixels from every province.",
    "cut": "Drag a line across a province to split it in two.",
}
TOOL_MODES = {
    "select": "Political",
    "owner": "Political",
    "core_add": "Cores",
    "core_remove": "Cores",
    "terrain": "Terrain",
    "state": "States",
    "city": "States",
}
# Tools that paint province geometry.
SHAPE_TOOLS = ("draw", "erase")
# Tools that paint with the brush country.
COUNTRY_TOOLS = ("owner", "core_add", "core_remove")
# Terrain and State can affect one province, connected matching provinces, or the whole state.
FILL_MODES = ("Off", "Connected", "State")
PROVINCE_OWNER = "Province owner"
UNIT_ACTIONS = ("Add", "Remove", "Remove all")
HELP = ("Left: use tool, drag to paint   Right click: pick country and state   "
        "Ctrl+Left: pick the brush (Draw: the province to draw)   Right/Middle drag: pan   Wheel: zoom")
PAN_STEP = 120
CONTROL_MASK = 0x0004


class EditorApp:
    def __init__(self, root, path):
        self.root = root
        # Pixel sizes below are for a 96 DPI screen.
        self.scale = root.winfo_fpixels("1i") / 96
        self.world = None
        self.body = None
        self.tool = tk.StringVar(value="select")
        self.fill = tk.StringVar(value="Off")
        self.brush_country = tk.StringVar()
        self.brush_terrain = tk.StringVar(value="plains")
        self.brush_state = tk.StringVar()
        self.brush_unit_action = tk.StringVar(value="Add")
        self.brush_unit = tk.StringVar()
        self.brush_unit_owner = tk.StringVar(value=PROVINCE_OWNER)
        self.brush_size = tk.IntVar(value=1)
        self.draw_whole_province = tk.BooleanVar(value=False)
        self.show_units = tk.BooleanVar(value=False)
        self.show_buildings = tk.BooleanVar(value=False)
        # Which factories the Buildings overlay counts: map_view.FACTORY_KINDS.
        self.counted_factories = {kind: tk.BooleanVar(value=True) for kind in FACTORY_KINDS}
        self.show_cores = tk.BooleanVar(value=False)
        self.status = tk.StringVar()
        self.tool_hint = tk.StringVar()
        self.windows = []
        # While a rule's state list picks (windows.StateList), a map click gives it the clicked state.
        self.state_picker = None
        self._stroke = None
        self._shape_stroke = None
        self._cut_start = None

        self._build_menu()
        root.protocol("WM_DELETE_WINDOW", self.quit)
        for sequence, command in (("<Control-z>", self.undo), ("<Control-y>", self.redo),
                                  ("<Control-Z>", self.redo), ("<Control-s>", self.save),
                                  ("<Control-o>", self.ask_open)):
            root.bind(sequence, lambda e, command=command: command())
        install_undo(root)
        self.brush_country.trace_add("write", lambda *_: self._brush_country_changed())
        self.brush_unit_action.trace_add("write", lambda *_: self._update_unit_brush_fields())
        self.tool.trace_add("write", lambda *_: self._tool_changed())
        self.brush_size.trace_add("write", lambda *_: self._update_shape_controls())
        self.draw_whole_province.trace_add("write", lambda *_: self._update_shape_controls())
        self.show_units.trace_add("write", lambda *_: self._set_overlays())
        self.show_buildings.trace_add("write", lambda *_: self._set_overlays())
        for variable in self.counted_factories.values():
            variable.trace_add("write", lambda *_: self._set_counted_factories())
        self.open(path)

    # --- Window -------------------------------------------------------------

    def _build_menu(self):
        menu = tk.Menu(self.root)
        file_menu = tk.Menu(menu, tearoff=False)
        file_menu.add_command(label="Open map folder...", accelerator="Ctrl+O", command=self.ask_open)
        file_menu.add_command(label="Save", accelerator="Ctrl+S", command=self.save)
        file_menu.add_command(label="Save as...", command=self.save_as)
        file_menu.add_separator()
        file_menu.add_command(label="Quit", command=self.quit)
        edit_menu = tk.Menu(menu, tearoff=False)
        edit_menu.add_command(label="Undo", accelerator="Ctrl+Z", command=self.undo)
        edit_menu.add_command(label="Redo", accelerator="Ctrl+Y", command=self.redo)
        edit_menu.add_separator()
        edit_menu.add_command(label="Renumber provinces", command=self.renumber_provinces)
        edit_menu.add_separator()
        edit_menu.add_command(label="Game version", command=self.edit_game_version)
        edit_menu.add_command(label="Main menu links", command=self.edit_menu_links)
        edit_menu.add_command(label="General names", command=self.edit_general_names)
        edit_menu.add_command(label="Main menu title image", command=self.edit_menu_title_image)
        edit_menu.add_command(label="Construction costs", command=self.edit_construction_costs)
        edit_menu.add_command(label="Unit stats", command=self.edit_unit_stats)
        edit_menu.add_command(label="Infantry research", command=self.edit_infantry_research)
        edit_menu.add_command(label="Checkerboard defaults", command=self.edit_checkerboard_defaults)
        edit_menu.add_command(label="Focus tree background", command=self.edit_focus_tree_background)
        menu.add_cascade(label="File", menu=file_menu)
        menu.add_cascade(label="Edit", menu=edit_menu)
        self.root.configure(menu=menu)

    def edit_game_version(self):
        windows.GameVersionDialog(self.root, self).run()

    def edit_menu_links(self):
        path = Path(c.MENU_LINKS_PATH)
        try:
            current = map_files.read_json(path)
            links = windows.MenuLinksDialog(self.root, self, current).run()
            if links is not None and links != current:
                map_files.write_json(path.parent, path.name, links)
        except (OSError, ValueError) as error:
            messagebox.showerror("Main menu links", str(error), parent=self.root)

    def edit_general_names(self):
        path = Path(c.GENERAL_NAMES_PATH)
        try:
            current = map_files.read_json(path)
            names = windows.GeneralNamesDialog(self.root, self, current).run()
            if names is not None and names != current:
                with path.open("w", encoding="utf-8") as stream:
                    json.dump(names, stream, indent=c.LIBRARY_JSON_INDENT)
                    stream.write("\n")
        except (OSError, ValueError, KeyError) as error:
            messagebox.showerror("General names", str(error), parent=self.root)

    def edit_menu_title_image(self):
        title = "Main menu title image"

        def choose_image(current):
            folder = Path(c.BACKGROUNDS_DIR).resolve()
            filename = filedialog.askopenfilename(parent=self.root, title=title, initialdir=str(folder),
                                                   initialfile=current["menu_title_image"],
                                                   filetypes=[("PNG images", "*.png")])
            if not filename:
                return None
            image = Path(filename).resolve()
            if image.parent != folder or image.suffix.lower() != ".png":
                raise ValueError(f"Choose a PNG in {c.BACKGROUNDS_DIR}.")
            return {"menu_title_image": image.name}

        self._edit_appearance_defaults(title, choose_image)

    def edit_construction_costs(self):
        path = Path(c.BUILDING_DATA_PATH)
        try:
            library = map_files.read_json(path)
            current = {project: library[project]["cost"] for project in c.CONSTRUCTION_PROJECTS}
            costs = windows.ConstructionCostsDialog(self.root, self, current).run()
            changes = {project: cost for project, cost in (costs or {}).items() if cost != current[project]}
            if changes:
                library = map_files.read_json(path)
                for project, cost in changes.items():
                    library[project]["cost"] = cost
                map_files.write_json(path.parent, path.name, library)
        except (OSError, ValueError, KeyError) as error:
            messagebox.showerror("Construction costs", str(error), parent=self.root)

    def edit_unit_stats(self):
        path = Path(c.UNIT_DATA_PATH)
        try:
            current = map_files.read_json(path)
            stats = windows.UnitStatsDialog(self.root, self, current).run()
            if stats is not None and stats != current:
                map_files.write_json(path.parent, path.name, stats)
        except (OSError, ValueError, KeyError) as error:
            messagebox.showerror("Unit stats", str(error), parent=self.root)

    def edit_infantry_research(self):
        path = Path(c.RESEARCH_TEMPLATE_PATH)
        try:
            library = map_files.read_json(path)
            current = {key: tech for key, tech in library.items() if "infantry_bonus" in tech}
            research = windows.InfantryResearchDialog(self.root, self, current).run()
            if research is not None and research != current:
                library = map_files.read_json(path)
                library.update(research)
                map_files.write_json(path.parent, path.name, library)
                if self.world is not None:
                    self.world.tech_tree = library
        except (OSError, ValueError, KeyError) as error:
            messagebox.showerror("Infantry research", str(error), parent=self.root)

    def edit_checkerboard_defaults(self):
        self._edit_appearance_defaults(
            "Checkerboard defaults", lambda current: windows.CheckerboardDefaultsDialog(self.root, self, current).run())

    def edit_focus_tree_background(self):
        title = "Focus tree background"

        def choose_color(current):
            color, _ = colorchooser.askcolor(tuple(current["focus_tree_board_color"]), title=title, parent=self.root)
            if color is not None:
                return {"focus_tree_board_color": [round(channel) for channel in color]}

        self._edit_appearance_defaults(title, choose_color)

    def _edit_appearance_defaults(self, title, edit):
        path = Path(starting_defaults.STARTING_DEFAULTS_PATH)
        try:
            current = starting_defaults.read_starting_defaults(path)["settings"]
            values = edit(current)
            changes = {key: value for key, value in (values or {}).items() if value != current[key]}
            if changes:
                defaults = starting_defaults.read_starting_defaults(path)
                defaults["settings"].update(changes)
                map_files.write_json(path.parent, path.name, defaults)
        except (OSError, ValueError, KeyError) as error:
            messagebox.showerror(title, str(error), parent=self.root)

    def _build_body(self):
        self.body = ttk.Frame(self.root)
        self.body.pack(fill="both", expand=True)

        toolbar = ttk.Frame(self.body, padding=(6, 4, 6, 0))
        toolbar.pack(side="top", fill="x")
        for title, tools in TOOL_GROUPS:
            if title:
                ttk.Separator(toolbar, orient="vertical").pack(side="left", fill="y", padx=8)
                ttk.Label(toolbar, text=title, font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 4))
            for text, value in tools:
                ttk.Radiobutton(toolbar, text=text, value=value, variable=self.tool,
                                style="Toolbutton").pack(side="left", padx=1)
            # Fill goes with painting, and the brush size with reshaping.
            if "terrain" in dict(tools).values():
                ttk.Label(toolbar, text="Fill").pack(side="left", padx=(8, 4))
                self.fill_box = ChoiceBox(toolbar, textvariable=self.fill, width=10,
                                             values=FILL_MODES)
                self.fill_box.pack(side="left")
            elif "draw" in dict(tools).values():
                ttk.Label(toolbar, text="Brush size").pack(side="left", padx=(8, 4))
                self.size_box = ttk.Spinbox(toolbar, from_=1, to=60, width=4, textvariable=self.brush_size)
                self.size_box.pack(side="left")
        ttk.Separator(toolbar, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Label(toolbar, text="Show").pack(side="left")
        ttk.Checkbutton(toolbar, text="Units", variable=self.show_units).pack(side="left", padx=(4, 0))
        ttk.Checkbutton(toolbar, text="Buildings", variable=self.show_buildings).pack(side="left", padx=(4, 0))
        for kind, label in zip(FACTORY_KINDS, ("Civ", "Mil", "Dock")):
            ttk.Checkbutton(toolbar, text=label, variable=self.counted_factories[kind]).pack(side="left", padx=(2, 0))
        ttk.Checkbutton(toolbar, text="Cores", variable=self.show_cores, command=self._set_cores_view).pack(
            side="left", padx=(4, 0))

        brush_row = ttk.Frame(self.body)
        self._brush_boxes = {}
        self._brush_bars = {}
        self._active_brush_bar = None
        for name, variable, width, options in (
            ("country", self.brush_country, 22, {}),
            ("terrain", self.brush_terrain, 12, {"values": list(TERRAIN_COLORS)}),
            # An unused state name creates a state where it is painted.
            ("state", self.brush_state, 18, {"free": True}),
        ):
            bar = ttk.Frame(brush_row, padding=(6, 4))
            ttk.Label(bar, text=name.capitalize()).pack(side="left")
            box = ChoiceBox(bar, textvariable=variable, width=width, **options)
            box.pack(side="left", padx=(4, 8))
            self._brush_boxes[name] = box
            self._brush_bars[name] = (bar, (box,))

        draw_bar = ttk.Frame(brush_row, padding=(6, 4))
        ttk.Checkbutton(draw_bar, text="Whole province", variable=self.draw_whole_province).pack(side="left")
        self._brush_bars["draw"] = (draw_bar, ())

        unit_bar = ttk.Frame(brush_row, padding=(6, 4))
        unit_boxes = []
        for label, variable, width, values in (
            ("Action", self.brush_unit_action, 11, UNIT_ACTIONS),
            ("Unit", self.brush_unit, 28, sorted(self.world.unit_library)),
            ("Owner", self.brush_unit_owner, 20, self._unit_owner_choices()),
        ):
            ttk.Label(unit_bar, text=label).pack(side="left")
            box = ChoiceBox(unit_bar, textvariable=variable, width=width, values=values)
            box.pack(side="left", padx=(4, 8))
            unit_boxes.append(box)
        self._brush_boxes["unit_action"], self._brush_boxes["unit"], self._brush_boxes["unit_owner"] = unit_boxes
        self._brush_bars["unit"] = (unit_bar, tuple(unit_boxes))
        self._update_unit_brush_fields()

        # Keep room for the brush controls even when the active tool hides them.
        brush_row.update_idletasks()
        brush_row.configure(width=max(bar.winfo_reqwidth() for bar, _ in self._brush_bars.values()),
                            height=max(bar.winfo_reqheight() for bar, _ in self._brush_bars.values()))
        brush_row.pack_propagate(False)
        brush_row.pack(side="top", fill="x")
        ttk.Label(self.body, textvariable=self.tool_hint, foreground="#444",
                  padding=(8, 0, 6, 4)).pack(side="top", fill="x")

        status_bar = ttk.Frame(self.body, padding=(6, 2))
        status_bar.pack(side="bottom", fill="x")
        ttk.Label(status_bar, textvariable=self.status).pack(side="left")
        ttk.Label(status_bar, text=HELP, foreground="#666").pack(side="right")

        panes = ttk.PanedWindow(self.body, orient="horizontal")
        panes.pack(fill="both", expand=True)
        self.view = MapView(panes, self.world, scale=self.scale, on_press=self._press, on_drag=self._drag,
                            on_release=self._release, on_hover=self._hover, on_right_click=self._right_click)
        self.view.show_cores = self.show_cores.get()
        self.view.factory_kinds = self._counted_factory_kinds()
        self._tool_changed()
        if self.view.show_cores:
            self.view.refresh_colors()
        for key, dx, dy in (("Left", -1, 0), ("Right", 1, 0), ("Up", 0, -1), ("Down", 0, 1)):
            step = PAN_STEP * self.scale
            self.view.bind(f"<{key}>", lambda e, dx=dx, dy=dy, step=step: self.view.pan_by(dx * step, dy * step))
        panes.add(self.view, weight=1)

        tabs = ttk.Notebook(panes, width=round(330 * self.scale))
        self.province_panel = panels.ProvincePanel(tabs, self)
        self.country_panel = panels.CountryPanel(tabs, self)
        self.states_panel = panels.StatesPanel(tabs, self)
        self.scenario_panel = panels.ScenarioPanel(tabs, self)
        self.events_panel = panels.EventsPanel(tabs, self)
        for panel, text in ((self.province_panel, "Province"), (self.country_panel, "Country"),
                            (self.states_panel, "States"), (self.scenario_panel, "Scenario"),
                            (self.events_panel, "Events")):
            tabs.add(panel, text=text)
        panes.add(tabs, weight=0)

    # --- Files ----------------------------------------------------------------

    def open(self, path):
        if not self._confirm_discard():
            return
        self.status.set(f"Loading {path}...")
        self.root.config(cursor="watch")
        self.root.update()
        try:
            world = MapFolder(path)
        except (OSError, ValueError, KeyError) as error:
            self.root.config(cursor="")
            messagebox.showerror("Open map", f"Could not open {path}:\n{error}")
            if self.world is None:
                self.root.destroy()
            return
        self.root.config(cursor="")
        # The old map's view, panels and windows go before the brushes reset.
        for window in list(self.windows):
            window.destroy()
        if self.body is not None:
            self.body.destroy()
            self.body = None
        self.world = world
        self.brush_country.set("")
        self.brush_state.set("")
        self.brush_unit_action.set("Add")
        units = sorted(world.unit_library)
        self.brush_unit.set(units[0] if units else "")
        self.brush_unit_owner.set(PROVINCE_OWNER)
        self._build_body()
        self.select(0)
        self.changed(reload_forms=True)
        self.status.set(f"Opened {self.world.path}")

    def ask_open(self):
        path = filedialog.askdirectory(title="Open map folder", mustexist=True,
                                       initialdir=os.path.dirname(os.path.abspath(c.SCENARIO_PATH)))
        if path:
            if not os.path.isfile(os.path.join(path, "meta.json")):
                messagebox.showerror("Open map", "That folder has no meta.json.")
                return
            self.open(path)

    def save(self):
        try:
            self.world.save()
        except OSError as error:
            messagebox.showerror("Save", f"Could not save:\n{error}")
            return False
        self._update_title()
        self.status.set(f"Saved {self.world.path}")
        return True

    def save_as(self):
        path = filedialog.askdirectory(title="Save map into folder", mustexist=False)
        if not path:
            return
        if os.path.abspath(path) != self.world.path and os.path.isdir(path) and os.listdir(path):
            if not messagebox.askyesno("Save as", f"{path} is not empty. Write the map into it anyway?"):
                return
        try:
            self.world.save(path)
        except OSError as error:
            messagebox.showerror("Save as", f"Could not save:\n{error}")
            return
        self._update_title()
        self.status.set(f"Saved {self.world.path}")

    def _confirm_discard(self):
        # Changes a window has not applied are not in the map either.
        for window in list(self.windows):
            if window.has_changes() and not messagebox.askyesno(window.title(), windows.DISCARD_QUESTION,
                                                                parent=window):
                return False
        if self.world is None or not self.world.dirty:
            return True
        answer = messagebox.askyesnocancel(TITLE, "Save changes to this map first?")
        if answer is None:
            return False
        return self.save() if answer else True

    def quit(self):
        if self._confirm_discard():
            self.root.destroy()

    # --- Changes --------------------------------------------------------------

    def country_names(self):
        return sorted(self.world.nations, key=str.lower)

    def _unit_owner_choices(self):
        return [PROVINCE_OWNER, *(name for name in self.country_names() if name not in c.UNPLAYABLE_NATIONS)]

    def edit(self, changes, *, reload_forms=False):
        if self.world.apply(changes):
            self.changed(reload_forms=reload_forms)

    def changed(self, *, reload_forms=False):
        """Redraw after the world changed. Forms reload only when asked, so
        painting never overwrites a half-typed Country or Scenario form."""
        self._brush_boxes["country"].configure(values=self.country_names())
        land_states = self.world.province_counts("state", land_only=True)
        self._brush_boxes["state"].configure(values=sorted(land_states, key=str.lower))
        self._brush_boxes["unit"].configure(values=sorted(self.world.unit_library))
        self._brush_boxes["unit_owner"].configure(values=self._unit_owner_choices())
        if self.view.selected not in self.world.provinces:
            self.view.selected = 0
        self.view.refresh_colors()
        self.province_panel.load(self.selected_province())
        self.states_panel.refresh()
        self.scenario_panel.refresh()
        self.events_panel.refresh()
        if reload_forms:
            self.country_panel.load_form()
            self.scenario_panel.load_form()
        else:
            self.country_panel.refresh()
        self._update_title()

    def renumber_provinces(self):
        self.world.renumber_provinces()
        self.changed(reload_forms=True)

    def undo(self):
        if self.world.undo():
            self.changed(reload_forms=True)

    def redo(self):
        if self.world.redo():
            self.changed(reload_forms=True)

    def _update_title(self):
        name = os.path.basename(self.world.path)
        self.root.title(f"{name}{'*' if self.world.dirty else ''} · {TITLE}")

    def _brush_country_changed(self):
        if self.body is not None:
            self.country_panel.load_form()

    def _set_cores_view(self):
        self.view.show_cores = self.show_cores.get()
        self.view.refresh_colors()

    def _update_unit_brush_fields(self):
        if self.body is not None and "unit" in self._brush_boxes:
            state = "disabled" if self.brush_unit_action.get() == "Remove all" else "normal"
            self._brush_boxes["unit"].configure(state=state)
            self._brush_boxes["unit_owner"].configure(state=state)

    def _counted_factory_kinds(self):
        return tuple(kind for kind in FACTORY_KINDS if self.counted_factories[kind].get())

    def _set_counted_factories(self):
        """Recolor the Buildings overlay with only the checked factory kinds."""
        if self.body is not None:
            self.view.factory_kinds = self._counted_factory_kinds()
            self.view.refresh_colors()

    def _set_overlays(self):
        if self.body is not None:
            overlays = {"Buildings"} if self.show_buildings.get() else set()
            if self.show_units.get():
                overlays.add("Units")
            self.view.overlays = overlays
            self.view.request_render()

    def _brush_radius(self):
        try:
            return max(0, int(self.brush_size.get()) - 1)
        except (tk.TclError, ValueError):
            return 0

    def _tool_changed(self):
        if self.body is None:
            return
        tool = self.tool.get()
        bar = self._brush_bars.get("country" if tool in COUNTRY_TOOLS else tool)
        if bar is not self._active_brush_bar:
            if self._active_brush_bar is not None:
                old_frame, old_boxes = self._active_brush_bar
                for box in old_boxes:
                    box.commit()
                old_frame.pack_forget()
            self._active_brush_bar = bar
            if bar is not None:
                bar[0].pack(side="top", fill="x")
        self._set_overlays()
        self._cut_start = None
        self.view.clear_cut_line()
        self.view.show_cities = tool in ("state", "city")
        self.view.show_city_names = tool == "city"
        self.fill_box.configure(state="readonly" if tool in ("terrain", "state", "unit") else "disabled")
        self._update_shape_controls()
        mode = TOOL_MODES.get(tool, self.view.mode)
        if mode != self.view.mode:
            self.view.mode = mode
            self.view.refresh_colors()
        else:
            self.view.request_render()

    def _update_shape_controls(self):
        if self.body is not None:
            tool = self.tool.get()
            whole = tool == "draw" and self.draw_whole_province.get()
            pixel_brush = tool in SHAPE_TOOLS and not whole
            self.tool_hint.set("Ctrl+click the receiving province, then paint over provinces to absorb."
                               if whole else TOOL_HINTS[tool])
            self.size_box.configure(state="normal" if pixel_brush else "disabled")
            self.view.brush_outline = self._brush_radius() if pixel_brush else None
            self.view.show_seams = tool in SHAPE_TOOLS or tool == "cut"
            if self.view.brush_outline is None:
                self.view.delete("brush")

    def select(self, index):
        self.view.selected = index
        self.province_panel.load(self.world.provinces.get(index))
        self.view.request_render()

    def selected_province(self):
        return self.world.provinces.get(self.view.selected)

    # --- Map tools --------------------------------------------------------------

    def _hover(self, index):
        if not index:
            self.status.set(f"Zoom {self.view.zoom:.2f}")
            return
        province = self.world.provinces.get(index)
        if province is None:
            return
        state = province.get("state")
        self.status.set(f"Province {province['id']}  {province['owner']}  {province['terrain']}"
                        f"{'  ' + state if state else ''}"
                        f"   Zoom {self.view.zoom:.2f}")

    def _press(self, index, event):
        # A brush name typed but not yet entered counts for this click.
        if self._active_brush_bar is not None:
            for box in self._active_brush_bar[1]:
                box.commit()
        self.view.focus_set()
        if self.state_picker is not None:
            state = self.world.provinces.get(index, {}).get("state") if index else None
            if state:
                self.state_picker(state)
            return
        tool = self.tool.get()
        if tool == "cut":
            self._cut_press(index, event)
            return
        if tool in SHAPE_TOOLS:
            self._shape_press(index, event)
            return
        if not index:
            return
        province = self.world.provinces[index]
        if tool == "select":
            self.select(index)
            return
        if tool == "city":
            self.select(index)
            if province.get("state") and not is_water(province):
                self.edit(self.world.moved_city_changes(province))
            else:
                self.status.set("Only a province in a state can be a city.")
            return
        if event.state & CONTROL_MASK:
            self._pick(province)
            return
        if tool in COUNTRY_TOOLS and self.brush_country.get() not in self.world.nations:
            messagebox.showinfo(TITLE, "Choose the country to paint with: pick it in the Country box, "
                                "or Ctrl+click one of its provinces.")
            return
        self._stroke = set()
        self.world.begin_step()
        fill = "Off" if tool in COUNTRY_TOOLS else self.fill.get()
        if fill == "Connected":
            connected = self.world.connected(province, self._same_as(province))
            self._paint([province, *(p for p in connected if p is not province)])
        elif fill == "State" and province.get("state"):
            self._paint(self.world.state_provinces(province["state"], water=is_water(province)))
        else:
            self._paint([province])

    def _drag(self, index, event):
        if self._cut_start is not None:
            self.view.set_cut_line(self._cut_start, self.view.raw_map_pixel(event.x, event.y))
            return
        if self._shape_stroke is not None:
            self._shape_drag(event)
            return
        if self._stroke is None or not index:
            return
        if self.tool.get() not in COUNTRY_TOOLS and (self.fill.get() != "Off" or index in self._stroke):
            return
        self._paint([self.world.provinces[index]])

    def _release(self, _index, event):
        if self._cut_start is not None:
            start = self._cut_start
            self._cut_start = None
            self.view.clear_cut_line()
            end = self.view.raw_map_pixel(event.x, event.y)
            created = self.world.cut_line(*start, *end)
            if created:
                self.select(created[-1])
                self.changed()
                self.status.set(f"Split into {len(created) + 1} provinces." if len(created) == 1
                                else f"Created {len(created)} new provinces from cut.")
            else:
                self.status.set("Drag a line all the way across a province to split it.")
            return
        if self._shape_stroke is not None:
            self._shape_stroke = None
            self.world.finish_shapes()
            self.world.end_step()
            self.changed()
            return
        if self._stroke is not None:
            self._stroke = None
            self.world.end_step()

    def _paint(self, provinces):
        world, tool = self.world, self.tool.get()
        if tool in COUNTRY_TOOLS:
            province, = provinces
            state = province.get("state")
            if is_water(province) or not state:
                self.status.set("Choose a land state.")
                return
            if state in self._stroke:
                return
            self._stroke.add(state)
            country = self.brush_country.get()
            if tool == "owner":
                changes = world.owner_changes(province, country)
            else:
                changes = world.core_changes(province, country, tool == "core_add")
            self.edit(changes)
            return

        self._stroke.update(world.index_of[p["id"]] for p in provinces)
        if tool == "terrain":
            world.set_terrain(provinces, self.brush_terrain.get())
            self.changed()
        elif tool == "state":
            self.edit(world.state_changes(provinces, self.brush_state.get().strip()))
        elif tool == "unit":
            owner = self.brush_unit_owner.get()
            resolved_owner = None if owner == PROVINCE_OWNER else owner
            changes, reason = world.unit_changes(
                provinces, self.brush_unit.get(), resolved_owner, action=self.brush_unit_action.get())
            if changes:
                self.edit(changes)
            elif reason and len(provinces) == 1:
                self.status.set(reason)

    # Draw paints the selected province's area; Erase leaves no province.

    def _cut_press(self, index, event):
        if event.state & CONTROL_MASK:
            if index:
                self.select(index)
            return
        start = self.view.raw_map_pixel(event.x, event.y)
        self._cut_start = start
        self.view.set_cut_line(start, start)

    def _shape_press(self, index, event):
        if event.state & CONTROL_MASK:
            if index:
                self.select(index)
            return
        draw = self.tool.get() == "draw"
        target = self.view.selected if draw else 0
        if draw and not target:
            self.status.set("Ctrl+click the province to draw with, or Split one from the Province tab.")
            return
        point = self.view.map_pixel(event.x, event.y)
        whole = draw and self.draw_whole_province.get()
        self._shape_stroke = (target, point, whole)
        self.world.begin_step()
        self._stamp(target, *point, whole=whole)

    def _shape_drag(self, event):
        target, (last_x, last_y), whole = self._shape_stroke
        x, y = self.view.map_pixel(event.x, event.y)
        radius = 0 if whole else self._brush_radius()
        distance = max(abs(x - last_x), abs(y - last_y))
        # Stamps along the path leave no gaps; a jump across the date line is not a path.
        steps = 1 if distance > self.world.width / 2 else max(1, int(distance / max(1, radius / 2)))
        for step in range(1, steps + 1):
            self._stamp(target, round(last_x + (x - last_x) * step / steps),
                        round(last_y + (y - last_y) * step / steps), whole=whole)
        self._shape_stroke = (target, (x, y), whole)

    def _stamp(self, target, x, y, *, whole):
        if whole:
            if not self.world.absorb_province(x, y, target):
                return
        else:
            self.world.paint_disc(x, y, self._brush_radius(), target)
        self.view.request_render()

    def _right_click(self, index):
        """Make the clicked land province's owner the brush country and its
        state the brush state. A province without a state keeps the brush state."""
        province = self.world.provinces.get(index)
        if province is None or is_water(province):
            return
        if province["owner"] in self.world.nations:
            self.brush_country.set(province["owner"])
        if province.get("state"):
            self.brush_state.set(province["state"])
            self.states_panel.refresh()

    def _same_as(self, province):
        """What Fill spreads through: provinces that match the clicked one."""
        field = "owner" if self.tool.get() == "unit" else self.tool.get()
        return lambda other: other.get(field) == province.get(field)

    def _pick(self, province):
        tool = self.tool.get()
        if tool == "terrain":
            self.brush_terrain.set(province["terrain"])
        elif tool == "state":
            if not is_water(province):
                self.brush_state.set(province.get("state", ""))
        elif tool == "unit":
            if province["units"]:
                unit = province["units"][-1]
                self.brush_unit.set(unit["type"])
                self.brush_unit_owner.set(PROVINCE_OWNER if unit["owner"] == province["owner"] else unit["owner"])
        elif province["owner"] in self.world.nations:
            self.brush_country.set(province["owner"])


def make_root():
    if sys.platform == "win32":
        # Draw at the screen's own resolution rather than stretched by Windows scaling.
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    root = tk.Tk()
    root.title(TITLE)
    scale = root.winfo_fpixels("1i") / 96
    width = min(round(1500 * scale), int(root.winfo_screenwidth() * 0.95))
    height = min(round(900 * scale), int(root.winfo_screenheight() * 0.9))
    root.geometry(f"{width}x{height}")
    return root


def main(path=None):
    root = make_root()
    EditorApp(root, path or c.SCENARIO_PATH)
    root.mainloop()
