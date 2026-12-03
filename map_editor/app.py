"""The map editor window: menu, toolbar, map and side tabs."""

import ctypes
import os
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import data.constants as c
from map_editor import panels
from map_editor.map_view import MAP_MODES, MapView
from map_editor.world import TERRAIN_COLORS, MapFolder

TITLE = "Twilight of Eurasia Map Editor"
TOOLS = (("Select", "select"), ("Owner", "owner"), ("Add core", "core_add"),
         ("Remove core", "core_remove"), ("Terrain", "terrain"), ("State", "state"))
HELP = ("Left: use tool   Ctrl+Left: pick the brush from a province   "
        "Right/Middle drag: pan   Wheel: zoom   Arrows: pan")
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
        self.fill = tk.BooleanVar(value=False)
        self.mode = tk.StringVar(value="Political")
        self.brush_country = tk.StringVar()
        self.brush_terrain = tk.StringVar(value="plains")
        self.brush_state = tk.StringVar()
        self.status = tk.StringVar()
        self._stroke = None

        self._build_menu()
        root.protocol("WM_DELETE_WINDOW", self.quit)
        for sequence, command in (("<Control-z>", self.undo), ("<Control-y>", self.redo),
                                  ("<Control-Z>", self.redo), ("<Control-s>", self.save),
                                  ("<Control-o>", self.ask_open)):
            root.bind(sequence, lambda e, command=command: command())
        self.mode.trace_add("write", lambda *_: self._set_mode())
        self.brush_country.trace_add("write", lambda *_: self._brush_country_changed())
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
        menu.add_cascade(label="File", menu=file_menu)
        menu.add_cascade(label="Edit", menu=edit_menu)
        self.root.configure(menu=menu)

    def _build_body(self):
        self.body = ttk.Frame(self.root)
        self.body.pack(fill="both", expand=True)

        toolbar = ttk.Frame(self.body, padding=(6, 4))
        toolbar.pack(side="top", fill="x")
        for text, value in TOOLS:
            ttk.Radiobutton(toolbar, text=text, value=value, variable=self.tool,
                            style="Toolbutton").pack(side="left", padx=1)
        ttk.Checkbutton(toolbar, text="Fill", variable=self.fill).pack(side="left", padx=(8, 0))
        ttk.Separator(toolbar, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Label(toolbar, text="Country").pack(side="left")
        self.country_box = ttk.Combobox(toolbar, textvariable=self.brush_country, state="readonly", width=22)
        self.country_box.pack(side="left", padx=(4, 8))
        ttk.Label(toolbar, text="Terrain").pack(side="left")
        ttk.Combobox(toolbar, textvariable=self.brush_terrain, state="readonly", width=12,
                     values=list(TERRAIN_COLORS)).pack(side="left", padx=(4, 8))
        ttk.Label(toolbar, text="State").pack(side="left")
        self.state_box = ttk.Combobox(toolbar, textvariable=self.brush_state, width=18)
        self.state_box.pack(side="left", padx=(4, 8))
        ttk.Separator(toolbar, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Label(toolbar, text="Map").pack(side="left")
        ttk.Combobox(toolbar, textvariable=self.mode, state="readonly", width=10,
                     values=MAP_MODES).pack(side="left", padx=4)

        status_bar = ttk.Frame(self.body, padding=(6, 2))
        status_bar.pack(side="bottom", fill="x")
        ttk.Label(status_bar, textvariable=self.status).pack(side="left")
        ttk.Label(status_bar, text=HELP, foreground="#666").pack(side="right")

        panes = ttk.PanedWindow(self.body, orient="horizontal")
        panes.pack(fill="both", expand=True)
        self.view = MapView(panes, self.world, on_press=self._press, on_drag=self._drag,
                            on_release=self._release, on_hover=self._hover)
        self.view.mode = self.mode.get()
        self.view.focus_country = self.brush_country.get()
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
        for panel, text in ((self.province_panel, "Province"), (self.country_panel, "Country"),
                            (self.states_panel, "States"), (self.scenario_panel, "Scenario")):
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
        # The old map's view and panels go before the brushes reset.
        if self.body is not None:
            self.body.destroy()
            self.body = None
        self.world = world
        self.brush_country.set("")
        self.brush_state.set("")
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

    def edit(self, changes, *, reload_forms=False):
        if self.world.apply(changes):
            self.changed(reload_forms=reload_forms)

    def changed(self, *, reload_forms=False):
        """Redraw after the world changed. Forms reload only when asked, so
        painting never overwrites a half-typed Country or Scenario form."""
        self.country_box.configure(values=self.country_names())
        self.state_box.configure(values=sorted(self.world.province_counts("state"), key=str.lower))
        self.view.refresh_colors()
        province = self.world.provinces[self.view.selected] if self.view.selected else None
        self.province_panel.load(province)
        self.states_panel.refresh()
        if reload_forms:
            self.country_panel.load_form()
            self.scenario_panel.load_form()
        else:
            self.country_panel.refresh()
        self._update_title()

    def undo(self):
        if self.world.undo():
            self.changed(reload_forms=True)

    def redo(self):
        if self.world.redo():
            self.changed(reload_forms=True)

    def _update_title(self):
        name = os.path.basename(self.world.path)
        self.root.title(f"{name}{'*' if self.world.dirty else ''} - {TITLE}")

    def _set_mode(self):
        if self.body is not None:
            self.view.mode = self.mode.get()
            self.view.refresh_colors()

    def _brush_country_changed(self):
        if self.body is not None:
            self.view.focus_country = self.brush_country.get()
            if self.view.mode == "Cores":
                self.view.refresh_colors()
            self.country_panel.load_form()

    def select(self, index):
        self.view.selected = index
        self.province_panel.load(self.world.provinces[index] if index else None)
        self.view.request_render()

    # --- Map tools --------------------------------------------------------------

    def _hover(self, index):
        if not index:
            self.status.set(f"Zoom {self.view.zoom:.2f}")
            return
        province = self.world.provinces[index]
        state = province.get("state")
        self.status.set(f"Province {province['id']}  {province['owner']}  {province['terrain']}"
                        f"{'  ' + state if state else ''}   Zoom {self.view.zoom:.2f}")

    def _press(self, index, event):
        self.view.focus_set()
        if not index:
            return
        province = self.world.provinces[index]
        tool = self.tool.get()
        if tool == "select":
            self.select(index)
            return
        if event.state & CONTROL_MASK:
            self._pick(province)
            return
        self._stroke = set()
        self.world.begin_step()
        if self.fill.get():
            self._paint(self.world.connected(province, self._same_as(province)))
        else:
            self._paint([province])

    def _drag(self, index, _event):
        if self._stroke is None or self.fill.get() or not index or index in self._stroke:
            return
        self._paint([self.world.provinces[index]])

    def _release(self, _index, _event):
        if self._stroke is not None:
            self._stroke = None
            self.world.end_step()

    def _paint(self, provinces):
        world, tool = self.world, self.tool.get()
        country = self.brush_country.get()
        self._stroke.update(world.index_of[p["id"]] for p in provinces)
        if tool == "terrain":
            world.set_terrain(provinces, self.brush_terrain.get())
            self.changed()
            return
        changes = []
        for province in provinces:
            if tool == "owner":
                changes += world.owner_changes(province, country)
            elif tool in ("core_add", "core_remove"):
                changes += world.core_changes(province, country, tool == "core_add")
            elif tool == "state":
                changes += world.state_changes(province, self.brush_state.get().strip())
        if world.apply(changes):
            self.changed()

    def _same_as(self, province):
        """What Fill spreads through: provinces that match the clicked one."""
        field = {"terrain": "terrain", "state": "state"}.get(self.tool.get(), "owner")
        return lambda other: other.get(field) == province.get(field)

    def _pick(self, province):
        tool = self.tool.get()
        if tool == "terrain":
            self.brush_terrain.set(province["terrain"])
        elif tool == "state":
            self.brush_state.set(province.get("state", ""))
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
