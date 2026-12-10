from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from .. import flow, paths, profiles
from ..document import InputError
from . import mapping_table, viewmodels

_NO_INPUTS = "Source: (none)    Target: (none)    [environment: ?]"


def _short_hash(text: str) -> str:
    return text[:12] if text else ""


class ReviewFrame(ttk.Frame):
    """Mapping, validation and (later) diff/introspection/changes tabs."""

    def __init__(self, master, app):
        super().__init__(master)
        self.app = app

        header = ttk.Frame(self)
        header.pack(side="top", fill="x", padx=4, pady=4)
        self.profile_label = ttk.Label(header, text="Profile: (none)",
                                       font=("TkDefaultFont", 11, "bold"))
        self.profile_label.pack(side="left")
        self.promote_button = ttk.Button(header, text="Promote (blocked: load the inputs)",
                                         command=self._on_promote)
        self.promote_button.pack(side="right")
        self.promote_button.configure(state="disabled")
        self.strip_label = ttk.Label(self, text=_NO_INPUTS)
        self.strip_label.pack(side="top", fill="x", padx=4)

        self.notebook = ttk.Notebook(self)
        self.notebook.pack(side="top", fill="both", expand=True, padx=4, pady=4)
        self._build_mapping_tab()
        self._build_validation_tab()
        self.notebook.add(self._placeholder("Diff"), text="Diff")
        self.notebook.add(self._placeholder("Introspection"), text="Introspection")
        self.notebook.add(self._placeholder("Changes"), text="Changes")

    # -- construction -----------------------------------------------------

    def _build_mapping_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.mapping_tab = tab
        controls = ttk.Frame(tab)
        controls.pack(side="top", fill="x")
        ttk.Button(controls, text="Accept all exact matches",
                   command=self._accept_exact).pack(side="left")
        ttk.Button(controls, text="Accept all suggestions",
                   command=self._accept_suggestions).pack(side="left")
        ttk.Button(controls, text="Clear selections",
                   command=self._clear).pack(side="left")
        self.save_button = ttk.Button(controls, text="Save mappings",
                                      command=self._save_mappings)
        self.save_button.pack(side="right")
        self.save_button.configure(state="disabled")

        panes = ttk.PanedWindow(tab, orient="horizontal")
        panes.pack(side="top", fill="both", expand=True)
        self.table = mapping_table.MappingTable(panes)
        self.targets = mapping_table.TargetPanel(panes, on_select=self._fill_from_target)
        panes.add(self.table, weight=3)
        panes.add(self.targets, weight=1)
        self.mapping_status = ttk.Label(tab, text="")
        self.mapping_status.pack(side="bottom", fill="x")
        self.notebook.add(tab, text="Mapping")

    def _build_validation_tab(self) -> None:
        tab = ttk.Frame(self.notebook)
        self.validation_tab = tab
        self.validation_text = tk.Text(tab, height=12, wrap="none",
                                       state="disabled")
        scroll = ttk.Scrollbar(tab, orient="vertical",
                               command=self.validation_text.yview)
        self.validation_text.configure(yscrollcommand=scroll.set)
        self.validation_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.notebook.add(tab, text="Validation")

    def _placeholder(self, title: str) -> ttk.Frame:
        frame = ttk.Frame(self.notebook)
        ttk.Label(frame, text="%s tab is filled in by the review-tabs task."
                  % title).pack(anchor="nw", padx=8, pady=8)
        return frame

    # -- state ------------------------------------------------------------

    def refresh(self) -> None:
        state = getattr(self.app, "state", None)
        profile = getattr(state, "profile", None) if state is not None else None
        inputs = getattr(state, "inputs", None) if state is not None else None
        self.profile_label.configure(text=self._profile_text(profile))
        self.strip_label.configure(text=self._strip_text(inputs, profile))
        self.table.load(getattr(inputs, "mapping", None),
                        self._usage(inputs))
        self.targets.show(getattr(inputs, "target", None))
        self._refresh_validation(state)
        self._refresh_save(profile)
        self._refresh_promote(state)

    def _profile_text(self, profile) -> str:
        if profile is None:
            return "Profile: (none)"
        if not profile.name:
            return "Profile: (unnamed legacy map)"
        return "Profile: %s" % profile.name

    def _strip_text(self, inputs, profile) -> str:
        if inputs is None:
            return _NO_INPUTS
        source = getattr(inputs, "source", None)
        target = getattr(inputs, "target", None)
        source_name = getattr(getattr(source, "path", None), "name", "(none)")
        target_name = getattr(getattr(target, "path", None), "name", "(none)")
        source_hash = _short_hash(getattr(source, "sha256", ""))
        target_hash = _short_hash(getattr(target, "sha256", ""))
        source_env = (getattr(profile, "source_env", "") or "?") if profile else "?"
        target_env = (getattr(profile, "target_env", "") or "?") if profile else "?"
        return ("Source: %s  %s  [%s]        Target: %s  %s  [%s]"
                % (source_name, source_hash, source_env,
                   target_name, target_hash, target_env))

    def _usage(self, inputs) -> dict[str, int]:
        if inputs is None or getattr(inputs, "mode", "single") != "repository":
            return {}
        seen = set()
        usage: dict[str, int] = {}
        for reference in inputs.source.references():
            key = (reference.name, reference.artifact)
            if key in seen:
                continue
            seen.add(key)
            usage[reference.name] = usage.get(reference.name, 0) + 1
        return usage

    def _findings(self, state) -> list:
        if state is None:
            return []
        found = list(getattr(state, "findings", None) or [])
        if found:
            return found
        for subject in (getattr(state, "run", None), getattr(state, "inputs", None)):
            found = list(getattr(subject, "findings", None) or [])
            if found:
                return found
        return []

    def _refresh_validation(self, state) -> None:
        lines = viewmodels.validation_lines(self._findings(state))
        self.validation_text.configure(state="normal")
        self.validation_text.delete("1.0", "end")
        self.validation_text.insert("1.0", "\n".join(lines) if lines else "No findings.")
        self.validation_text.configure(state="disabled")

    def _refresh_save(self, profile) -> None:
        if self.table.model is None or profile is None:
            self.save_button.configure(text="Save mappings")
            self.save_button.configure(state="disabled")
        elif profile.name:
            self.save_button.configure(text="Save mappings")
            self.save_button.configure(state="normal")
        else:
            self.save_button.configure(text="Save as profile")
            self.save_button.configure(state="normal")

    def _refresh_promote(self, state) -> None:
        subject = None
        if state is not None:
            subject = getattr(state, "run", None) or getattr(state, "inputs", None)
        if subject is None:
            blockers = ["load the inputs"]
        else:
            blockers = flow.promote_blockers(
                subject,
                bool(getattr(state, "confirmed", False)),
                bool(getattr(state, "diff_viewed", False)))
        if blockers:
            self.promote_button.configure(
                text="Promote (blocked: %s)" % blockers[0])
            self.promote_button.configure(state="disabled")
        else:
            self.promote_button.configure(text="Promote")
            self.promote_button.configure(state="normal")

    # -- commands ---------------------------------------------------------

    def _accept_exact(self) -> None:
        self.table.accept_exact()
        self._after_mapping_change()

    def _accept_suggestions(self) -> None:
        self.table.accept_suggestions()
        self._after_mapping_change()

    def _clear(self) -> None:
        self.table.clear()
        self._after_mapping_change()

    def _fill_from_target(self, name: str) -> None:
        self.table.set_target_for_selected(name)
        self._after_mapping_change()

    def _after_mapping_change(self) -> None:
        state = getattr(self.app, "state", None)
        recompute = getattr(state, "recompute_blockers", None)
        if callable(recompute):
            recompute()
        self._refresh_validation(state)
        self._refresh_promote(state)

    def _save_mappings(self) -> None:
        state = getattr(self.app, "state", None)
        profile = getattr(state, "profile", None) if state is not None else None
        model = self.table.model
        if profile is None or model is None:
            return
        if not profile.name:
            name = simpledialog.askstring("Save as profile", "Profile name:",
                                          parent=self)
            if not name:
                return
            if not profiles.is_safe_name(name):
                messagebox.showerror(
                    "Save as profile",
                    "Profile name %r is not filesystem-safe; use letters, digits, "
                    "dots, underscores or dashes, with no leading dot." % name,
                    parent=self)
                return
            profile.name = name
        try:
            model.save(profile, paths.profiles_dir(getattr(self.app, "home", None)))
        except InputError as exc:
            messagebox.showerror("Save mappings", str(exc), parent=self)
            return
        self.mapping_status.configure(text="Mappings saved to profile %s."
                                      % profile.name)
        self._refresh_save(profile)

    def _on_promote(self) -> None:
        show = getattr(self.app, "show", None)
        if callable(show):
            show("write")
