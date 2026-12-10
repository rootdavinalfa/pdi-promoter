from __future__ import annotations

import copy
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import matching, paths, profiles
from ..document import InputError
from ..profiles import Profile
from . import mapping_table

_TITLES = {"new": "New profile", "duplicate": "Duplicate profile",
           "edit": "Edit profile"}


def _split(text: str) -> list[str]:
    return [part.strip() for part in (text or "").split(",") if part.strip()]


def _text_or_none(text: str) -> str | None:
    text = (text or "").strip()
    return text or None


class ProfileDialog(tk.Toplevel):
    """Edit one promotion route; the mapping rules use the Review table."""

    def __init__(self, master, app, profile: Profile | None = None,
                 mode: str = "new") -> None:
        if mode not in _TITLES:
            raise ValueError("unknown profile dialog mode %r; choose one of %s"
                             % (mode, ", ".join(_TITLES)))
        super().__init__(master)
        self.app = app
        self.mode = mode
        self.result: Profile | None = None
        self._original = copy.deepcopy(profile) if profile is not None else Profile(name="")
        self.base = (Profile(name="") if mode == "new"
                     else copy.deepcopy(profile or Profile(name="")))
        if mode == "duplicate":
            self.base.name = self._copy_name(self.base.name)
        self.title(_TITLES[mode])
        self.minsize(760, 620)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _event: self._cancel())

        self.name_var = tk.StringVar(master=self, value=self.base.name)
        self.description_var = tk.StringVar(master=self, value=self.base.description)
        self.source_env_var = tk.StringVar(master=self, value=self.base.source_env)
        self.target_env_var = tk.StringVar(master=self, value=self.base.target_env)
        self.source_hosts_var = tk.StringVar(
            master=self, value=", ".join(self.base.expected_source_hosts))
        self.target_hosts_var = tk.StringVar(
            master=self, value=", ".join(self.base.expected_target_hosts))
        self.default_patterns_var = tk.BooleanVar(
            master=self, value=self.base.forbid_patterns is None)
        self.patterns_var = tk.StringVar(
            master=self, value=", ".join(self.base.forbid_patterns or ()))
        self.source_dir_var = tk.StringVar(master=self, value=self.base.default_source_dir or "")
        self.target_dir_var = tk.StringVar(master=self, value=self.base.default_target_dir or "")

        self._build()
        self.focus_set()

    # -- construction -----------------------------------------------------

    def _build(self) -> None:
        body = ttk.Frame(self, padding=8)
        body.pack(side="top", fill="both", expand=True)

        form = ttk.Frame(body)
        form.pack(side="top", fill="x")
        form.columnconfigure(1, weight=1)
        row = 0
        self.name_entry = self._entry_row(
            form, row, "Name", self.name_var,
            state="readonly" if self.mode == "edit" else "normal")
        row += 1
        self._entry_row(form, row, "Description", self.description_var)
        row += 1
        self._entry_row(form, row, "Source environment", self.source_env_var)
        row += 1
        self._entry_row(form, row, "Target environment", self.target_env_var)
        row += 1
        self._entry_row(form, row, "Expected source hosts (comma-separated)",
                        self.source_hosts_var)
        row += 1
        self._entry_row(form, row, "Expected target hosts (comma-separated)",
                        self.target_hosts_var)
        row += 1

        ttk.Checkbutton(form, text="Use the global forbidden patterns",
                        variable=self.default_patterns_var,
                        command=self._toggle_patterns).grid(
                            row=row, column=0, columnspan=2, sticky="w", pady=2)
        row += 1
        ttk.Label(form, text="Forbidden patterns").grid(row=row, column=0, sticky="w",
                                                      pady=2)
        self.patterns_entry = ttk.Entry(form, textvariable=self.patterns_var)
        self.patterns_entry.grid(row=row, column=1, sticky="ew", pady=2)
        row += 1
        self.source_dir_entry = self._dir_row(
            form, row, "Default source folder", self.source_dir_var, source=True)
        row += 1
        self.target_dir_entry = self._dir_row(
            form, row, "Default target folder", self.target_dir_var, source=False)
        row += 1
        self._toggle_patterns()

        rules = ttk.Frame(body)
        rules.pack(side="top", fill="both", expand=True, pady=(6, 0))
        ttk.Label(rules, text="Connection rules (same table as Review)").pack(
            side="top", anchor="w")
        self.table = mapping_table.MappingTable(rules)
        self.table.pack(side="top", fill="both", expand=True)
        self._load_table()

        buttons = ttk.Frame(self, padding=(8, 0, 8, 8))
        buttons.pack(side="bottom", fill="x")
        ttk.Button(buttons, text="Save", command=self._save).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=self._cancel).pack(
            side="right", padx=(0, 4))

    def _entry_row(self, master, row: int, label: str, var: tk.StringVar,
                   state: str = "normal") -> ttk.Entry:
        ttk.Label(master, text=label).grid(row=row, column=0, sticky="w", pady=2)
        entry = ttk.Entry(master, textvariable=var, state=state)
        entry.grid(row=row, column=1, columnspan=2, sticky="ew", pady=2)
        return entry

    def _dir_row(self, master, row: int, label: str, var: tk.StringVar,
                 source: bool) -> ttk.Entry:
        ttk.Label(master, text=label).grid(row=row, column=0, sticky="w", pady=2)
        entry = ttk.Entry(master, textvariable=var)
        entry.grid(row=row, column=1, sticky="ew", pady=2)
        ttk.Button(master, text="Browse…",
                   command=lambda: self._browse(var, source)).grid(
                       row=row, column=2, padx=2)
        return entry

    def _load_table(self) -> None:
        state = getattr(self.app, "state", None)
        inputs = getattr(state, "inputs", None) if state is not None else None
        rules = dict(self.base.connection_map)
        if inputs is not None:
            sources = inputs.source.names_defined()
            targets = inputs.target.names()
        else:
            # No inventory loaded: still show the stored rules so they can be
            # edited; new source names arrive with the inputs on the next run.
            sources = sorted(rules)
            targets = sorted(set(rules.values()))
        self.table.load(matching.MappingModel(sources, targets, rules))

    # -- commands ---------------------------------------------------------

    def _toggle_patterns(self) -> None:
        self.patterns_entry.configure(
            state="disabled" if self.default_patterns_var.get() else "normal")

    def _browse(self, var: tk.StringVar, source: bool) -> None:
        start = var.get().strip() or str(
            paths.work_source_dir() if source else paths.work_target_dir())
        chosen = filedialog.askdirectory(parent=self, initialdir=start)
        if chosen:
            var.set(chosen)

    def _copy_name(self, name: str) -> str:
        # Never resolve a collision behind the operator's back: an existing
        # name is refused by validate_profile with a visible message.
        return "%s_copy" % (name or "profile")

    def _directory(self) -> Path:
        return paths.profiles_dir(getattr(self.app, "home", None))

    def _known_profiles(self) -> list[Profile]:
        return profiles.list_profiles(self._directory())

    def _collect(self) -> Profile:
        edited = copy.deepcopy(self.base)
        edited.name = (self._original.name if self.mode == "edit"
                       else self.name_var.get().strip())
        edited.description = self.description_var.get().strip()
        edited.source_env = self.source_env_var.get().strip()
        edited.target_env = self.target_env_var.get().strip()
        edited.expected_source_hosts = _split(self.source_hosts_var.get())
        edited.expected_target_hosts = _split(self.target_hosts_var.get())
        edited.forbid_patterns = (
            None if self.default_patterns_var.get() else _split(self.patterns_var.get()))
        edited.default_source_dir = _text_or_none(self.source_dir_var.get())
        edited.default_target_dir = _text_or_none(self.target_dir_var.get())
        if self.table.model is not None:
            edited.connection_map = dict(self.table.model.rules)
        return edited

    def _save(self) -> None:
        edited = self._collect()
        if not edited.name:
            messagebox.showerror("Save profile",
                                 "A saved profile needs a name; give the route a name "
                                 "before saving.", parent=self)
            return
        try:
            known = self._known_profiles()
        except InputError as exc:
            messagebox.showerror("Save profile", str(exc), parent=self)
            return
        existing = [profile for profile in known
                    if not (self.mode == "edit"
                            and profile.name == self._original.name)]
        problems = profiles.validate_profile(edited, existing)
        if problems:
            messagebox.showerror("Save profile", problems[0], parent=self)
            return
        try:
            profiles.save_profile(edited, self._directory())
        except InputError as exc:
            messagebox.showerror("Save profile", str(exc), parent=self)
            return
        self.result = edited
        self._publish(edited)
        self.destroy()

    def _publish(self, edited: Profile) -> None:
        state = getattr(self.app, "state", None)
        if state is None:
            return
        try:
            state.profiles = profiles.list_profiles(self._directory())
        except InputError:
            pass
        current = getattr(state, "profile", None)
        # Editing the selected route keeps it selected; a new or duplicated
        # route is selected by the caller after the dialog closes.
        if self.mode == "edit" and current is not None and current.name == self._original.name:
            state.profile = edited

    def _cancel(self) -> None:
        self.destroy()
