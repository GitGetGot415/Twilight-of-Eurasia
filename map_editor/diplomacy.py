"""Diplomacy editing model and window for the map editor."""

import copy
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
import uuid

import data.constants as c
from data import queries
from map_editor.choice_box import ChoiceBox
from map_editor.world import DELETE
from map_logic.diplomacy import faction_records, guarantees, puppet_actions

DIPLO_LIST_FIELDS = ("at_war_with", "puppets", "military_access", "guarantees")
DIPLO_DICT_FIELDS = ("war_durations", "truces", "wargoals", "temp_modifiers")
DIPLO_STR_FIELDS = ("faction", "master", "puppet_type")
DIPLO_FIELDS = DIPLO_LIST_FIELDS + DIPLO_DICT_FIELDS + DIPLO_STR_FIELDS + ("is_faction_leader",)
PUPPET_TYPES = (c.PUPPET_TYPE_AUTONOMOUS, c.PUPPET_TYPE_INTEGRATED)


def _list_box(master, height):
    frame = ttk.Frame(master)
    box = tk.Listbox(frame, height=height, exportselection=False, activestyle="none", selectmode="browse")
    bar = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=bar.set)
    box.pack(side="left", fill="both", expand=True)
    bar.pack(side="right", fill="y")
    return frame, box


def _fill(box, lines):
    box.delete(0, "end")
    for line in lines:
        box.insert("end", line)


def _selected(box):
    selection = box.curselection()
    return selection[0] if selection else None


def _buttons(master, *specs):
    frame = ttk.Frame(master)
    for text, command in specs:
        ttk.Button(frame, text=text, command=command).pack(side="left", padx=(0, 4))
    return frame


def _format_modifier_entry(entry):
    value = queries.modifier_value(entry)
    decay = queries.modifier_decay(entry)
    days = queries.modifier_days(entry)
    reason = entry.get("reason", "") if isinstance(entry, dict) else ""
    parts = [f"{value:+d}", f"decay {decay}/30d"]
    if days is not None:
        parts.append(f"{days}d left")
    if reason:
        parts.append(reason)
    return ", ".join(parts)


class DiplomacyDraft:
    """Editable in-memory snapshot of all countries' diplomacy and factions."""

    def __init__(self, nations, factions):
        self.nations = nations
        self.factions = factions
        self._project_factions()

    @classmethod
    def from_world(cls, world):
        nations = {}
        for name, record in world.nations.items():
            if not isinstance(record, dict):
                continue
            nations[name] = {
                "at_war_with": list(record.get("at_war_with") or []),
                "war_durations": dict(record.get("war_durations") or {}),
                "faction": record.get("faction") or "",
                "is_faction_leader": bool(record.get("is_faction_leader", False)),
                "master": record.get("master") or "",
                "puppet_type": record.get("puppet_type") or "",
                "puppets": list(record.get("puppets") or []),
                "military_access": list(record.get("military_access") or []),
                "guarantees": list(record.get("guarantees") or []),
                "truces": dict(record.get("truces") or {}),
                "wargoals": dict(record.get("wargoals") or {}),
                "temp_modifiers": copy.deepcopy(record.get("temp_modifiers") or {}),
            }
        factions = faction_records.canonical_records(world.nations, world.meta.get("factions"))
        return cls(nations, factions)

    def countries(self):
        return sorted((name for name in self.nations if name not in c.UNPLAYABLE_NATIONS), key=str.lower)

    def _require_playable(self, *names):
        for name in names:
            if name not in self.nations or name in c.UNPLAYABLE_NATIONS:
                raise ValueError(f"Invalid country: {name or '(none)'}.")

    def _other_countries(self, country):
        return [name for name in self.countries() if name != country]

    def _project_factions(self):
        for record in self.nations.values():
            record["faction"] = ""
            record["is_faction_leader"] = False
        for record in self.factions.values():
            for member in record["members"]:
                if member in self.nations:
                    self.nations[member]["faction"] = record["name"]
                    self.nations[member]["is_faction_leader"] = (member == record.get("leader"))

    def faction_names(self):
        return sorted((record["name"] for record in self.factions.values()), key=str.lower)

    def faction_record(self, name):
        if not name:
            return None
        return next((record for record in self.factions.values() if record["name"] == name), None)

    def _are_in_same_faction(self, a, b):
        fac_a = self.nations.get(a, {}).get("faction", "")
        return bool(fac_a and fac_a == self.nations.get(b, {}).get("faction", ""))

    def _recursive_puppets(self, country):
        visited = {country}
        ordered = []
        pending = list(reversed(self.nations.get(country, {}).get("puppets", [])))
        while pending:
            puppet = pending.pop()
            if puppet in visited or puppet not in self.nations:
                continue
            visited.add(puppet)
            ordered.append(puppet)
            pending.extend(reversed(self.nations[puppet].get("puppets", [])))
        return ordered

    def _sever_bilateral_peace_ties(self, a, b):
        for grantor, grantee in ((a, b), (b, a)):
            access = self.nations[grantor]["military_access"]
            if grantee in access:
                access.remove(grantee)
            self.nations[grantor]["truces"].pop(grantee, None)
            self.nations[grantor]["wargoals"].pop(grantee, None)

    def _clear_war_pair(self, a, b):
        for country, other in ((a, b), (b, a)):
            enemies = self.nations[country]["at_war_with"]
            if other in enemies:
                enemies.remove(other)
            self.nations[country]["war_durations"].pop(other, None)

    def _remove_from_factions(self, countries):
        targets = set(countries)
        for fid, record in list(self.factions.items()):
            if not any(m in targets for m in record["members"]):
                continue
            record["members"] = [m for m in record["members"] if m not in targets]
            if record.get("leader") in targets:
                record["leader"] = None
            if not record["members"]:
                del self.factions[fid]

    def _settle_group_with_faction(self, group, members):
        for newcomer in group:
            for existing in members:
                if newcomer == existing:
                    continue
                self._clear_war_pair(newcomer, existing)
                self._sever_bilateral_peace_ties(newcomer, existing)

    # --- Wars ----------------------------------------------------------------

    def add_war(self, country, target):
        self._require_playable(country, target)
        if country == target:
            raise ValueError("A country cannot be at war with itself.")
        if target in self.nations[country]["at_war_with"]:
            raise ValueError(f"{country} and {target} are already at war.")
        if self._are_in_same_faction(country, target):
            raise ValueError("Countries in the same faction cannot be at war.")
        if self.nations[country]["master"] == target or self.nations[target]["master"] == country:
            raise ValueError("An overlord and its puppet cannot be at war.")
        for a, b in ((country, target), (target, country)):
            if b not in self.nations[a]["at_war_with"]:
                self.nations[a]["at_war_with"].append(b)
            self.nations[a]["war_durations"][b] = 0
        self._sever_bilateral_peace_ties(country, target)
        guarantees.reconcile(self.nations)

    def remove_war(self, country, target):
        self._require_playable(country, target)
        self._clear_war_pair(country, target)

    # --- Factions ------------------------------------------------------------

    def create_faction(self, leader, name):
        self._require_playable(leader)
        name = name.strip()
        if not name:
            raise ValueError("Enter a faction name.")
        if len(name) > c.FACTION_NAME_MAX_LENGTH:
            raise ValueError(f"Faction names can be at most {c.FACTION_NAME_MAX_LENGTH} characters.")
        if self.faction_record(name) is not None:
            raise ValueError(f"A faction named '{name}' already exists.")
        if self.nations[leader]["master"]:
            raise ValueError("A puppet follows its overlord's faction.")

        group = [leader] + self._recursive_puppets(leader)
        self._remove_from_factions(group)
        self.factions["faction-" + uuid.uuid4().hex] = {
            "name": name,
            "leader": leader,
            "members": group,
            "pre_war_borders": {},
        }
        self._settle_group_with_faction(group, group)
        self._project_factions()
        guarantees.reconcile(self.nations)

    def join_faction(self, country, faction_name):
        self._require_playable(country)
        if self.nations[country]["master"]:
            raise ValueError("A puppet follows its overlord's faction.")
        record = self.faction_record(faction_name)
        if record is None:
            raise ValueError("Choose an existing faction.")
        if country in record["members"]:
            return

        group = [country] + self._recursive_puppets(country)
        self._remove_from_factions(group)
        self._settle_group_with_faction(group, record["members"])
        order = {name: index for index, name in enumerate(self.nations)}
        for member in group:
            if member not in record["members"]:
                record["members"].append(member)
        record["members"].sort(key=order.__getitem__)
        self._project_factions()
        guarantees.reconcile(self.nations)

    def leave_faction(self, country):
        self._require_playable(country)
        if self.nations[country]["master"]:
            raise ValueError("A puppet follows its overlord's faction.")
        if not self.nations[country]["faction"]:
            return
        self._remove_from_factions([country] + self._recursive_puppets(country))
        self._project_factions()

    def set_faction_leader(self, faction_name, leader):
        record = self.faction_record(faction_name)
        if record is None:
            raise ValueError("Choose an existing faction.")
        if not leader:
            record["leader"] = None
        else:
            self._require_playable(leader)
            if leader not in record["members"]:
                raise ValueError(f"{leader} is not a member of {faction_name}.")
            if self.nations[leader]["master"]:
                raise ValueError("A puppet cannot lead a faction.")
            record["leader"] = leader
        self._project_factions()

    def rename_faction(self, old_name, new_name):
        record = self.faction_record(old_name)
        if record is None:
            raise ValueError("Choose an existing faction.")
        new_name = new_name.strip()
        if not new_name:
            raise ValueError("Enter a faction name.")
        if len(new_name) > c.FACTION_NAME_MAX_LENGTH:
            raise ValueError(f"Faction names can be at most {c.FACTION_NAME_MAX_LENGTH} characters.")
        if new_name != old_name and self.faction_record(new_name) is not None:
            raise ValueError(f"A faction named '{new_name}' already exists.")
        record["name"] = new_name
        self._project_factions()

    def disband_faction(self, faction_name):
        for fid, record in list(self.factions.items()):
            if record["name"] == faction_name:
                del self.factions[fid]
                break
        self._project_factions()

    # --- Subjects ------------------------------------------------------------

    def set_overlord(self, puppet, master, puppet_type=c.PUPPET_TYPE_AUTONOMOUS):
        self._require_playable(puppet)
        if not master:
            self.clear_overlord(puppet)
            return
        self._require_playable(master)
        if puppet_type not in PUPPET_TYPES:
            raise ValueError(f"Invalid subject type: {puppet_type}.")
        if puppet_actions.would_create_puppet_cycle(master, puppet, self.nations):
            raise ValueError("That overlord assignment would create a subject cycle.")

        old_master = self.nations[puppet]["master"]
        if old_master and old_master in self.nations:
            puppets = self.nations[old_master]["puppets"]
            if puppet in puppets:
                puppets.remove(puppet)

        self.nations[puppet]["master"] = master
        self.nations[puppet]["puppet_type"] = puppet_type
        if puppet not in self.nations[master]["puppets"]:
            self.nations[master]["puppets"].append(puppet)

        # Follow the overlord's faction and clear any conflicting ties.
        group = [puppet] + self._recursive_puppets(puppet)
        self._remove_from_factions(group)
        master_faction = self.nations[master]["faction"]
        if master_faction:
            record = self.faction_record(master_faction)
            if record is not None:
                self._settle_group_with_faction(group, record["members"])
                order = {name: index for index, name in enumerate(self.nations)}
                for member in group:
                    if member not in record["members"]:
                        record["members"].append(member)
                record["members"].sort(key=order.__getitem__)
        self._project_factions()

        for member in group:
            self._clear_war_pair(master, member)
            self._sever_bilateral_peace_ties(master, member)

        for enemy in list(self.nations[master]["at_war_with"]):
            for member in group:
                if member != enemy and not self._are_in_same_faction(member, enemy):
                    if enemy not in self.nations[member]["at_war_with"]:
                        self.nations[member]["at_war_with"].append(enemy)
                        self.nations[member]["war_durations"][enemy] = 0
                    if member not in self.nations[enemy]["at_war_with"]:
                        self.nations[enemy]["at_war_with"].append(member)
                        self.nations[enemy]["war_durations"][member] = 0
                    self._sever_bilateral_peace_ties(member, enemy)

        guarantees.reconcile(self.nations)

    def set_puppet_type(self, puppet, puppet_type):
        self._require_playable(puppet)
        if not self.nations[puppet]["master"]:
            raise ValueError(f"{puppet} has no overlord.")
        if puppet_type not in PUPPET_TYPES:
            raise ValueError(f"Invalid subject type: {puppet_type}.")
        self.nations[puppet]["puppet_type"] = puppet_type

    def clear_overlord(self, puppet):
        self._require_playable(puppet)
        master = self.nations[puppet]["master"]
        if master and master in self.nations:
            puppets = self.nations[master]["puppets"]
            if puppet in puppets:
                puppets.remove(puppet)
        self.nations[puppet]["master"] = ""
        self.nations[puppet]["puppet_type"] = ""

    # --- Agreements ----------------------------------------------------------

    def grant_military_access(self, grantor, grantee):
        self._require_playable(grantor, grantee)
        if grantor == grantee:
            raise ValueError("A country already has access to its own territory.")
        if grantee in self.nations[grantor]["at_war_with"]:
            raise ValueError("Countries at war cannot have military access.")
        access = self.nations[grantor]["military_access"]
        if grantee in access:
            raise ValueError(f"{grantor} already grants military access to {grantee}.")
        access.append(grantee)

    def revoke_military_access(self, grantor, grantee):
        self._require_playable(grantor, grantee)
        access = self.nations[grantor]["military_access"]
        if grantee in access:
            access.remove(grantee)

    def add_guarantee(self, guarantor, target):
        self._require_playable(guarantor, target)
        eligible, reason = guarantees.is_eligible(guarantor, target, self.nations)
        if not eligible:
            raise ValueError(reason)
        items = self.nations[guarantor].setdefault("guarantees", [])
        if target in items:
            raise ValueError(f"{guarantor} already guarantees {target}.")
        items.append(target)

    def remove_guarantee(self, guarantor, target):
        self._require_playable(guarantor, target)
        items = self.nations[guarantor].get("guarantees", [])
        if target in items:
            items.remove(target)

    def set_truce(self, country, other, days):
        self._require_playable(country, other)
        if country == other:
            raise ValueError("A country cannot have a truce with itself.")
        if days < 1:
            raise ValueError("Truce days must be at least 1.")
        if other in self.nations[country]["at_war_with"]:
            raise ValueError("Countries at war cannot have a truce.")
        if self._are_in_same_faction(country, other):
            raise ValueError("Countries in the same faction cannot have a truce.")
        self.nations[country]["truces"][other] = days
        self.nations[other]["truces"][country] = days

    def remove_truce(self, country, other):
        self._require_playable(country, other)
        self.nations[country]["truces"].pop(other, None)
        self.nations[other]["truces"].pop(country, None)

    def set_wargoal(self, country, target, days_left):
        self._require_playable(country, target)
        if country == target:
            raise ValueError("A country cannot have a war goal against itself.")
        if days_left < 0:
            raise ValueError("War goal days remaining cannot be negative.")
        if target in self.nations[country]["at_war_with"]:
            raise ValueError("Countries already at war cannot hold a war goal.")
        if self._are_in_same_faction(country, target):
            raise ValueError("Countries in the same faction cannot hold a war goal.")
        self.nations[country]["wargoals"][target] = days_left

    def remove_wargoal(self, country, target):
        self._require_playable(country, target)
        self.nations[country]["wargoals"].pop(target, None)

    # --- Opinion Modifiers ---------------------------------------------------

    def set_opinion_modifier(self, country, target, key, value, *, decay=queries.MODIFIER_DECAY, days=None, reason=""):
        self._require_playable(country, target)
        if country == target:
            raise ValueError("A country cannot hold an opinion modifier toward itself.")
        key = key.strip()
        if not key:
            raise ValueError("Enter a modifier name.")
        if value == 0:
            raise ValueError("Modifier value cannot be 0.")
        if decay < 0:
            raise ValueError("Decay per month cannot be negative.")
        if days is not None and days < 1:
            raise ValueError("Expiry days must be at least 1 (or 0 for permanent).")
        mods = self.nations[country]["temp_modifiers"].setdefault(target, {})
        reason = reason.strip()
        if decay == queries.MODIFIER_DECAY and days is None and not reason:
            mods[key] = int(value)
        else:
            mods[key] = {"value": int(value), "decay": int(decay), "days": days, "reason": reason}

    def remove_opinion_modifier(self, country, target, key):
        self._require_playable(country)
        all_mods = self.nations[country]["temp_modifiers"]
        target_mods = all_mods.get(target)
        if not target_mods or key not in target_mods:
            return
        del target_mods[key]
        if not target_mods:
            del all_mods[target]

    # --- Export to MapFolder.apply ------------------------------------------

    def changes_for(self, world):
        changes = []
        for name, draft_record in self.nations.items():
            target = world.nations.get(name)
            if target is None:
                continue
            for field in DIPLO_FIELDS:
                if field in DIPLO_LIST_FIELDS:
                    value = draft_record.get(field) or []
                    new_val = list(value) if value else ([] if field in target else DELETE)
                elif field in DIPLO_DICT_FIELDS:
                    value = draft_record.get(field) or {}
                    new_val = copy.deepcopy(value) if value else ({} if field in target else DELETE)
                elif field in DIPLO_STR_FIELDS:
                    value = draft_record.get(field) or ""
                    new_val = value if value else ("" if field in target else DELETE)
                else:
                    value = bool(draft_record.get(field, False))
                    new_val = True if value else (False if field in target else DELETE)
                changes.append((target, field, new_val))
        changes.append((world.meta, "factions", copy.deepcopy(self.factions)))
        return changes


class DiplomacyWindow(tk.Toplevel):
    """Edit a country's wars, faction, subjects, agreements, and opinion modifiers."""

    def __init__(self, app, country):
        super().__init__(app.root)
        self.app = app
        self.draft = DiplomacyDraft.from_world(app.world)
        countries = self.draft.countries()
        self.country = country if country in countries else (countries[0] if countries else None)
        self.title(f"Diplomacy - {self.country}" if self.country else "Diplomacy")
        self.transient(app.root)
        app.windows.append(self)
        self.bind("<Destroy>", lambda e: e.widget is self and self in app.windows and app.windows.remove(self))
        self.geometry(f"{round(740 * app.scale)}x{round(640 * app.scale)}")

        bottom = _buttons(self, ("Apply", self._apply), ("Close", self.destroy))
        bottom.pack(side="bottom", fill="x", padx=8, pady=8)

        header = ttk.Frame(self, padding=(8, 8, 8, 4))
        header.pack(fill="x")
        ttk.Label(header, text="Country", font=("Segoe UI", 9, "bold")).pack(side="left")
        self.country_box = ChoiceBox(header, values=countries, width=26)
        if self.country:
            self.country_box.set(self.country)
        self.country_box.pack(side="left", padx=(6, 12))
        self.country_box.bind("<<ComboboxSelected>>", lambda _e: self._select_country())
        self.summary_label = ttk.Label(header, foreground="#444")
        self.summary_label.pack(side="left", fill="x", expand=True)

        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=8, pady=4)
        self._build_wars_tab(notebook)
        self._build_faction_tab(notebook)
        self._build_subjects_tab(notebook)
        self._build_agreements_tab(notebook)
        self._build_opinions_tab(notebook)
        self._refresh()

    # --- Tab builders --------------------------------------------------------

    def _build_wars_tab(self, notebook):
        tab = ttk.Frame(notebook, padding=8)
        notebook.add(tab, text="Wars")
        ttk.Label(tab, text="Active wars (mutual with the other country):", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        frame, self.war_list = _list_box(tab, 12)
        frame.pack(fill="both", expand=True, pady=6)
        controls = ttk.Frame(tab)
        controls.pack(fill="x")
        ttk.Label(controls, text="Enemy").pack(side="left")
        self.war_target = ChoiceBox(controls, width=26)
        self.war_target.pack(side="left", padx=(6, 6))
        ttk.Button(controls, text="Declare war", command=self._add_war).pack(side="left", padx=(0, 4))
        ttk.Button(controls, text="Make peace", command=self._remove_war).pack(side="left")
        ttk.Label(tab, foreground="#555",
                  text="Countries in the same faction or in an overlord/puppet relationship cannot be at war."
                  ).pack(anchor="w", pady=(8, 0))

    def _build_faction_tab(self, notebook):
        tab = ttk.Frame(notebook, padding=8)
        notebook.add(tab, text="Faction")
        tab.columnconfigure(1, weight=1)

        info = ttk.Frame(tab)
        info.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        self.faction_status = ttk.Label(info, font=("Segoe UI", 9, "bold"))
        self.faction_status.pack(anchor="w")
        self.faction_note = ttk.Label(info, foreground="#555")
        self.faction_note.pack(anchor="w")

        ttk.Label(tab, text="Join existing").grid(row=1, column=0, sticky="w", pady=2)
        self.join_faction_box = ChoiceBox(tab, width=28)
        self.join_faction_box.grid(row=1, column=1, sticky="ew", padx=6, pady=2)
        ttk.Button(tab, text="Join", command=self._join_faction).grid(row=1, column=2, sticky="ew", pady=2)

        ttk.Label(tab, text="Create new").grid(row=2, column=0, sticky="w", pady=2)
        self.new_faction_name = ttk.Entry(tab)
        self.new_faction_name.grid(row=2, column=1, sticky="ew", padx=6, pady=2)
        ttk.Button(tab, text="Create", command=self._create_faction).grid(row=2, column=2, sticky="ew", pady=2)

        ttk.Button(tab, text="Leave faction", command=self._leave_faction).grid(
            row=3, column=0, sticky="w", pady=(6, 10))

        ttk.Label(tab, text="Current faction members", font=("Segoe UI", 9, "bold")).grid(
            row=4, column=0, columnspan=3, sticky="w")
        frame, self.faction_members = _list_box(tab, 9)
        frame.grid(row=5, column=0, columnspan=3, sticky="nsew", pady=4)
        tab.rowconfigure(5, weight=1)

        add_row = ttk.Frame(tab)
        add_row.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(2, 4))
        ttk.Label(add_row, text="Member").pack(side="left")
        self.faction_add_box = ChoiceBox(add_row, width=26)
        self.faction_add_box.pack(side="left", padx=6)
        ttk.Button(add_row, text="Add member", command=self._add_faction_member).pack(side="left", padx=(0, 4))
        ttk.Button(add_row, text="Remove member", command=self._remove_faction_member).pack(side="left")

        leader_row = _buttons(
            tab,
            ("Make leader", self._make_faction_leader),
            ("Clear leader", self._clear_faction_leader),
            ("Rename...", self._rename_faction),
            ("Disband faction", self._disband_faction),
        )
        leader_row.grid(row=7, column=0, columnspan=3, sticky="w", pady=(2, 0))

    def _build_subjects_tab(self, notebook):
        tab = ttk.Frame(notebook, padding=8)
        notebook.add(tab, text="Subjects")

        overlord_box = ttk.LabelFrame(tab, text="Overlord (this country is a subject of)", padding=8)
        overlord_box.pack(fill="x", pady=(0, 10))
        overlord_box.columnconfigure(1, weight=1)
        ttk.Label(overlord_box, text="Overlord").grid(row=0, column=0, sticky="w", pady=2)
        self.overlord_box = ChoiceBox(overlord_box, width=26)
        self.overlord_box.grid(row=0, column=1, sticky="ew", padx=6, pady=2)
        self.overlord_type = ChoiceBox(overlord_box, values=PUPPET_TYPES, width=12)
        self.overlord_type.set(c.PUPPET_TYPE_AUTONOMOUS)
        self.overlord_type.grid(row=0, column=2, padx=(0, 6), pady=2)
        ttk.Button(overlord_box, text="Set overlord", command=self._set_overlord).grid(row=0, column=3, padx=(0, 4))
        ttk.Button(overlord_box, text="Release", command=self._clear_overlord).grid(row=0, column=4)

        puppets_box = ttk.LabelFrame(tab, text="Puppets (subjects of this country)", padding=8)
        puppets_box.pack(fill="both", expand=True)
        frame, self.puppet_list = _list_box(puppets_box, 10)
        frame.pack(fill="both", expand=True, pady=(0, 6))
        controls = ttk.Frame(puppets_box)
        controls.pack(fill="x")
        ttk.Label(controls, text="Country").pack(side="left")
        self.puppet_target = ChoiceBox(controls, width=24)
        self.puppet_target.pack(side="left", padx=6)
        self.puppet_type = ChoiceBox(controls, values=PUPPET_TYPES, width=12)
        self.puppet_type.set(c.PUPPET_TYPE_AUTONOMOUS)
        self.puppet_type.pack(side="left", padx=(0, 6))
        ttk.Button(controls, text="Add puppet", command=self._add_puppet).pack(side="left", padx=(0, 4))
        ttk.Button(controls, text="Set type", command=self._set_puppet_type).pack(side="left", padx=(0, 4))
        ttk.Button(controls, text="Release", command=self._release_puppet).pack(side="left")

    def _build_agreements_tab(self, notebook):
        tab = ttk.Frame(notebook, padding=8)
        notebook.add(tab, text="Agreements")
        tab.columnconfigure((0, 1), weight=1)
        tab.rowconfigure((0, 1, 2), weight=1)

        # Military access: granted by country & granted to country
        self.access_out_list, self.access_out_box = self._agreement_pair_frame(
            tab, 0, 0, "Military access granted to", "Grant", self._grant_access, "Revoke", self._revoke_access)
        self.access_in_list, self.access_in_box = self._agreement_pair_frame(
            tab, 0, 1, "Has military access through", "Add", self._add_access_through, "Remove",
            self._remove_access_through)

        # Guarantees: guaranteeing & guaranteed by
        self.guar_out_list, self.guar_out_box = self._agreement_pair_frame(
            tab, 1, 0, "Guaranteeing independence of", "Guarantee", self._add_guarantee, "Revoke",
            self._remove_guarantee)
        self.guar_in_list, self.guar_in_box = self._agreement_pair_frame(
            tab, 1, 1, "Guaranteed by", "Add", self._add_guarantor, "Remove", self._remove_guarantor)

        # Truces
        truce_frame = ttk.LabelFrame(tab, text="Truces (Non-Aggression Pacts)", padding=6)
        truce_frame.grid(row=2, column=0, sticky="nsew", padx=(0, 4), pady=(4, 0))
        frame, self.truce_list = _list_box(truce_frame, 4)
        frame.pack(fill="both", expand=True, pady=(0, 4))
        self.truce_list.bind("<<ListboxSelect>>", lambda _e: self._load_truce())
        row = ttk.Frame(truce_frame)
        row.pack(fill="x")
        self.truce_box = ChoiceBox(row, width=16)
        self.truce_box.pack(side="left", fill="x", expand=True)
        ttk.Label(row, text="Days").pack(side="left", padx=(4, 2))
        self.truce_days = ttk.Spinbox(row, from_=1, to=999, width=4)
        self.truce_days.set(max(1, c.TRUCE_DAYS))
        self.truce_days.pack(side="left", padx=(0, 4))
        ttk.Button(row, text="Set", width=5, command=self._set_truce).pack(side="left", padx=(0, 2))
        ttk.Button(row, text="Remove", width=7, command=self._remove_truce).pack(side="left")

        # War goals
        wg_frame = ttk.LabelFrame(tab, text="War goals against", padding=6)
        wg_frame.grid(row=2, column=1, sticky="nsew", padx=(4, 0), pady=(4, 0))
        frame, self.wargoal_list = _list_box(wg_frame, 4)
        frame.pack(fill="both", expand=True, pady=(0, 4))
        self.wargoal_list.bind("<<ListboxSelect>>", lambda _e: self._load_wargoal())
        row = ttk.Frame(wg_frame)
        row.pack(fill="x")
        self.wargoal_box = ChoiceBox(row, width=16)
        self.wargoal_box.pack(side="left", fill="x", expand=True)
        ttk.Label(row, text="Days").pack(side="left", padx=(4, 2))
        self.wargoal_days = ttk.Spinbox(row, from_=0, to=365, width=4)
        self.wargoal_days.set(0)
        self.wargoal_days.pack(side="left", padx=(0, 4))
        ttk.Button(row, text="Set", width=5, command=self._set_wargoal).pack(side="left", padx=(0, 2))
        ttk.Button(row, text="Remove", width=7, command=self._remove_wargoal).pack(side="left")

    @staticmethod
    def _agreement_pair_frame(parent, r, col, title, add_label, add_cmd, rem_label, rem_cmd):
        box_frame = ttk.LabelFrame(parent, text=title, padding=6)
        box_frame.grid(row=r, column=col, sticky="nsew", padx=(0 if col == 0 else 4, 4 if col == 0 else 0),
                       pady=(0, 4))
        list_frame, listbox = _list_box(box_frame, 4)
        list_frame.pack(fill="both", expand=True, pady=(0, 4))
        controls = ttk.Frame(box_frame)
        controls.pack(fill="x")
        choice = ChoiceBox(controls, width=18)
        choice.pack(side="left", fill="x", expand=True, padx=(0, 4))
        ttk.Button(controls, text=add_label, command=add_cmd).pack(side="left", padx=(0, 2))
        ttk.Button(controls, text=rem_label, command=rem_cmd).pack(side="left")
        return listbox, choice

    def _build_opinions_tab(self, notebook):
        tab = ttk.Frame(notebook, padding=8)
        notebook.add(tab, text="Opinions")
        tab.columnconfigure(1, weight=1)

        preview = ttk.LabelFrame(tab, text="Computed relation score toward", padding=6)
        preview.pack(fill="x", pady=(0, 8))
        self.opinion_target_preview = ChoiceBox(preview, width=26)
        self.opinion_target_preview.pack(side="left", padx=(0, 8))
        self.opinion_target_preview.bind("<<ComboboxSelected>>", lambda _e: self._refresh_opinion_preview())
        self.opinion_score_label = ttk.Label(preview, foreground="#444")
        self.opinion_score_label.pack(side="left", fill="x", expand=True)

        ttk.Label(tab, text="Opinion modifiers from this country", font=("Segoe UI", 9, "bold")).pack(anchor="w")
        frame, self.opinion_list = _list_box(tab, 8)
        frame.pack(fill="both", expand=True, pady=4)
        self.opinion_list.bind("<<ListboxSelect>>", lambda _e: self._load_opinion_modifier())

        form = ttk.Frame(tab)
        form.pack(fill="x", pady=(4, 0))
        form.columnconfigure(1, weight=1)
        form.columnconfigure(3, weight=1)
        ttk.Label(form, text="Target").grid(row=0, column=0, sticky="w", pady=2)
        self.mod_target = ChoiceBox(form, width=22)
        self.mod_target.grid(row=0, column=1, sticky="ew", padx=(4, 10), pady=2)
        ttk.Label(form, text="Modifier key").grid(row=0, column=2, sticky="w", pady=2)
        self.mod_key = ttk.Entry(form, width=18)
        self.mod_key.insert(0, "general")
        self.mod_key.grid(row=0, column=3, sticky="ew", padx=(4, 0), pady=2)

        ttk.Label(form, text="Value").grid(row=1, column=0, sticky="w", pady=2)
        self.mod_value = ttk.Spinbox(form, from_=-200, to=200, width=8)
        self.mod_value.set(25)
        self.mod_value.grid(row=1, column=1, sticky="w", padx=(4, 10), pady=2)
        ttk.Label(form, text="Decay/30d").grid(row=1, column=2, sticky="w", pady=2)
        self.mod_decay = ttk.Spinbox(form, from_=0, to=100, width=8)
        self.mod_decay.set(queries.MODIFIER_DECAY)
        self.mod_decay.grid(row=1, column=3, sticky="w", padx=(4, 0), pady=2)

        ttk.Label(form, text="Expires (days, 0=never)").grid(row=2, column=0, sticky="w", pady=2)
        self.mod_days = ttk.Spinbox(form, from_=0, to=9999, width=8)
        self.mod_days.set(0)
        self.mod_days.grid(row=2, column=1, sticky="w", padx=(4, 10), pady=2)
        ttk.Label(form, text="Reason").grid(row=2, column=2, sticky="w", pady=2)
        self.mod_reason = ttk.Entry(form, width=18)
        self.mod_reason.grid(row=2, column=3, sticky="ew", padx=(4, 0), pady=2)

        _buttons(tab, ("Add / Update", self._set_opinion_modifier), ("Remove", self._remove_opinion_modifier)).pack(
            anchor="w", pady=(6, 0))

    # --- Refresh -------------------------------------------------------------

    def _select_country(self):
        chosen = self.country_box.get()
        if chosen in self.draft.nations:
            self.country = chosen
            self.title(f"Diplomacy - {self.country}")
            self._refresh()

    def _run(self, func, *args, **kwargs):
        try:
            func(*args, **kwargs)
        except ValueError as error:
            messagebox.showerror(self.title(), str(error), parent=self)
            return False
        self._refresh()
        return True

    def _refresh(self):
        if self.country is None or self.country not in self.draft.nations:
            return
        record = self.draft.nations[self.country]
        others = self.draft._other_countries(self.country)
        fac = record["faction"]
        master = record["master"]
        wars = record["at_war_with"]
        self.summary_label.configure(
            text=f"Faction: {fac or 'None'}  |  Overlord: {master or 'None'}  |  At war: {len(wars)}"
        )

        # Wars
        self._war_items = sorted(wars, key=str.lower)
        _fill(self.war_list, self._war_items)
        self.war_target.configure(values=others)

        # Faction
        fac_record = self.draft.faction_record(fac)
        leader = fac_record.get("leader") if fac_record else None
        self.faction_status.configure(
            text=f"Current faction: {fac}   (Leader: {leader or 'None'})" if fac else "Current faction: None"
        )
        self.faction_note.configure(
            text=f"Subject of {master}: faction membership follows its overlord." if master else ""
        )
        self.join_faction_box.configure(values=self.draft.faction_names())
        if fac_record:
            self._faction_member_items = list(fac_record["members"])
            _fill(self.faction_members, [
                f"{m}  (Leader)" if m == leader else m for m in self._faction_member_items
            ])
        else:
            self._faction_member_items = []
            _fill(self.faction_members, [])
        self.faction_add_box.configure(values=others)

        # Subjects
        self.overlord_box.configure(values=[""] + others)
        self.overlord_box.set(master)
        self.overlord_type.set(record["puppet_type"] or c.PUPPET_TYPE_AUTONOMOUS)
        self._puppet_items = sorted(record["puppets"], key=str.lower)
        _fill(self.puppet_list, [
            f"{p}  ({self.draft.nations.get(p, {}).get('puppet_type') or c.PUPPET_TYPE_AUTONOMOUS})"
            for p in self._puppet_items
        ])
        self.puppet_target.configure(values=others)

        # Agreements
        self._access_out_items = sorted(record["military_access"], key=str.lower)
        _fill(self.access_out_list, self._access_out_items)
        self.access_out_box.configure(values=others)

        self._access_in_items = queries.get_military_access_granted_to(self.country, self.draft.nations)
        _fill(self.access_in_list, self._access_in_items)
        self.access_in_box.configure(values=others)

        self._guar_out_items = sorted(record.get("guarantees", []), key=str.lower)
        _fill(self.guar_out_list, self._guar_out_items)
        self.guar_out_box.configure(values=others)

        self._guar_in_items = sorted(guarantees.guarantors_of(self.country, self.draft.nations), key=str.lower)
        _fill(self.guar_in_list, self._guar_in_items)
        self.guar_in_box.configure(values=others)

        truces = record["truces"]
        self._truce_items = sorted((other for other, days in truces.items() if days > 0), key=str.lower)
        _fill(self.truce_list, [f"{other}  ({truces[other]} days)" for other in self._truce_items])
        self.truce_box.configure(values=others)

        wargoals = record["wargoals"]
        self._wargoal_items = sorted(wargoals, key=str.lower)
        _fill(self.wargoal_list, [
            f"{target}  ({'justified' if wargoals[target] <= 0 else f'{wargoals[target]}d left'})"
            for target in self._wargoal_items
        ])
        self.wargoal_box.configure(values=others)

        # Opinions
        self.opinion_target_preview.configure(values=others)
        if not self.opinion_target_preview.get() or self.opinion_target_preview.get() == self.country:
            if others:
                self.opinion_target_preview.set(others[0])
        self.mod_target.configure(values=others)
        self._mod_items = [
            (target, key, entry)
            for target in sorted(record["temp_modifiers"], key=str.lower)
            for key, entry in sorted(record["temp_modifiers"][target].items())
        ]
        _fill(self.opinion_list, [
            f"{target} | {key}: {_format_modifier_entry(entry)}"
            for target, key, entry in self._mod_items
        ])
        self._refresh_opinion_preview()

    def _refresh_opinion_preview(self):
        target = self.opinion_target_preview.get()
        if not target or target not in self.draft.nations or target == self.country:
            self.opinion_score_label.configure(text="")
            return
        id_to_prov = getattr(self.app.world, "by_id", None)
        a_factors, _ = queries.get_mutual_relation_breakdowns(
            self.country, target, self.draft.nations, id_to_prov)
        total = sum(val for _, val, _ in a_factors)
        self.opinion_score_label.configure(text=f"Score: {total:+d}")

    # --- Actions -------------------------------------------------------------

    def _add_war(self):
        target = self.war_target.get()
        if target:
            self._run(self.draft.add_war, self.country, target)

    def _remove_war(self):
        index = _selected(self.war_list)
        if index is not None:
            self._run(self.draft.remove_war, self.country, self._war_items[index])

    def _join_faction(self):
        fac = self.join_faction_box.get()
        if fac:
            self._run(self.draft.join_faction, self.country, fac)

    def _create_faction(self):
        if self._run(self.draft.create_faction, self.country, self.new_faction_name.get()):
            self.new_faction_name.delete(0, "end")

    def _leave_faction(self):
        self._run(self.draft.leave_faction, self.country)

    def _add_faction_member(self):
        fac = self.draft.nations[self.country]["faction"]
        target = self.faction_add_box.get()
        if not fac:
            messagebox.showinfo(self.title(), "This country is not in a faction.", parent=self)
            return
        if target:
            self._run(self.draft.join_faction, target, fac)

    def _remove_faction_member(self):
        index = _selected(self.faction_members)
        if index is not None:
            self._run(self.draft.leave_faction, self._faction_member_items[index])

    def _make_faction_leader(self):
        fac = self.draft.nations[self.country]["faction"]
        index = _selected(self.faction_members)
        if fac and index is not None:
            self._run(self.draft.set_faction_leader, fac, self._faction_member_items[index])

    def _clear_faction_leader(self):
        fac = self.draft.nations[self.country]["faction"]
        if fac:
            self._run(self.draft.set_faction_leader, fac, None)

    def _rename_faction(self):
        fac = self.draft.nations[self.country]["faction"]
        if not fac:
            return
        new_name = simpledialog.askstring("Rename faction", f"New name for {fac}:", initialvalue=fac, parent=self)
        if new_name is not None:
            self._run(self.draft.rename_faction, fac, new_name)

    def _disband_faction(self):
        fac = self.draft.nations[self.country]["faction"]
        if fac:
            self._run(self.draft.disband_faction, fac)

    def _set_overlord(self):
        self._run(self.draft.set_overlord, self.country, self.overlord_box.get(), self.overlord_type.get())

    def _clear_overlord(self):
        self._run(self.draft.clear_overlord, self.country)

    def _add_puppet(self):
        target = self.puppet_target.get()
        if target:
            self._run(self.draft.set_overlord, target, self.country, self.puppet_type.get())

    def _set_puppet_type(self):
        index = _selected(self.puppet_list)
        if index is not None:
            self._run(self.draft.set_puppet_type, self._puppet_items[index], self.puppet_type.get())

    def _release_puppet(self):
        index = _selected(self.puppet_list)
        if index is not None:
            self._run(self.draft.clear_overlord, self._puppet_items[index])

    def _grant_access(self):
        target = self.access_out_box.get()
        if target:
            self._run(self.draft.grant_military_access, self.country, target)

    def _revoke_access(self):
        index = _selected(self.access_out_list)
        if index is not None:
            self._run(self.draft.revoke_military_access, self.country, self._access_out_items[index])

    def _add_access_through(self):
        target = self.access_in_box.get()
        if target:
            self._run(self.draft.grant_military_access, target, self.country)

    def _remove_access_through(self):
        index = _selected(self.access_in_list)
        if index is not None:
            self._run(self.draft.revoke_military_access, self._access_in_items[index], self.country)

    def _add_guarantee(self):
        target = self.guar_out_box.get()
        if target:
            self._run(self.draft.add_guarantee, self.country, target)

    def _remove_guarantee(self):
        index = _selected(self.guar_out_list)
        if index is not None:
            self._run(self.draft.remove_guarantee, self.country, self._guar_out_items[index])

    def _add_guarantor(self):
        target = self.guar_in_box.get()
        if target:
            self._run(self.draft.add_guarantee, target, self.country)

    def _remove_guarantor(self):
        index = _selected(self.guar_in_list)
        if index is not None:
            self._run(self.draft.remove_guarantee, self._guar_in_items[index], self.country)

    def _load_truce(self):
        index = _selected(self.truce_list)
        if index is None:
            return
        other = self._truce_items[index]
        self.truce_box.set(other)
        self.truce_days.set(self.draft.nations[self.country]["truces"].get(other, 1))

    def _set_truce(self):
        other = self.truce_box.get()
        if not other:
            return
        try:
            days = int(self.truce_days.get())
        except ValueError:
            messagebox.showerror(self.title(), "Truce days must be a whole number.", parent=self)
            return
        self._run(self.draft.set_truce, self.country, other, days)

    def _remove_truce(self):
        index = _selected(self.truce_list)
        if index is not None:
            self._run(self.draft.remove_truce, self.country, self._truce_items[index])

    def _load_wargoal(self):
        index = _selected(self.wargoal_list)
        if index is None:
            return
        target = self._wargoal_items[index]
        self.wargoal_box.set(target)
        self.wargoal_days.set(self.draft.nations[self.country]["wargoals"].get(target, 0))

    def _set_wargoal(self):
        target = self.wargoal_box.get()
        if not target:
            return
        try:
            days = int(self.wargoal_days.get())
        except ValueError:
            messagebox.showerror(self.title(), "War goal days must be a whole number.", parent=self)
            return
        self._run(self.draft.set_wargoal, self.country, target, days)

    def _remove_wargoal(self):
        index = _selected(self.wargoal_list)
        if index is not None:
            self._run(self.draft.remove_wargoal, self.country, self._wargoal_items[index])

    def _load_opinion_modifier(self):
        index = _selected(self.opinion_list)
        if index is None:
            return
        target, key, entry = self._mod_items[index]
        self.mod_target.set(target)
        self.mod_key.delete(0, "end")
        self.mod_key.insert(0, key)
        self.mod_value.set(queries.modifier_value(entry))
        self.mod_decay.set(queries.modifier_decay(entry))
        days = queries.modifier_days(entry)
        self.mod_days.set(0 if days is None else days)
        self.mod_reason.delete(0, "end")
        if isinstance(entry, dict) and entry.get("reason"):
            self.mod_reason.insert(0, entry["reason"])

    def _set_opinion_modifier(self):
        target = self.mod_target.get()
        if not target:
            return
        try:
            value = int(self.mod_value.get())
            decay = int(self.mod_decay.get())
            raw_days = int(self.mod_days.get())
        except ValueError:
            messagebox.showerror(self.title(), "Value, decay, and days must be whole numbers.", parent=self)
            return
        days = None if raw_days == 0 else raw_days
        self._run(self.draft.set_opinion_modifier, self.country, target, self.mod_key.get(), value,
                  decay=decay, days=days, reason=self.mod_reason.get())

    def _remove_opinion_modifier(self):
        index = _selected(self.opinion_list)
        if index is not None:
            target, key, _entry = self._mod_items[index]
            self._run(self.draft.remove_opinion_modifier, self.country, target, key)

    def _apply(self):
        self.app.edit(self.draft.changes_for(self.app.world), reload_forms=True)
