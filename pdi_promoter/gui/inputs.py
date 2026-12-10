from __future__ import annotations

import queue
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from types import SimpleNamespace

from .. import flow, formatting, gates, paths, profiles
from ..document import InputError, SourceDocument
from ..model import Finding
from ..profiles import Profile
from ..targetdict import TargetDictionary
from .profile_dialog import ProfileDialog

_MODES = (("single", "Single file"), ("repository", "Repository (all)"))


class DetailCard(ttk.LabelFrame):
    """One input's provenance card; the source and target shapes share it."""

    def __init__(self, master, title: str) -> None:
        super().__init__(master, text=title, padding=(8, 4))
        self.columnconfigure(1, weight=1)
        self.values: dict[str, str] = {}
        self._widgets: list[tk.Widget] = []
        self.show(None, None)

    def show(self, doc, profile: Profile | None, sha256: str = "",
             mtime_ns: int | None = None) -> None:
        for widget in self._widgets:
            widget.destroy()
        self._widgets = []
        self.values = {}
        if doc is None:
            empty = ttk.Label(self, text="No file loaded.", foreground="gray")
            empty.grid(row=0, column=0, columnspan=2, sticky="w")
            self._widgets.append(empty)
            return
        if isinstance(doc, TargetDictionary):
            source_document = doc.source_document
            rows = (formatting.card_rows(source_document) if source_document is not None
                    else formatting.target_card_rows(doc, sha256, mtime_ns))
        elif isinstance(doc, SourceDocument):
            rows = formatting.card_rows(doc)
        else:
            raise TypeError("a detail card renders a SourceDocument or a TargetDictionary")
        rows.append(("Environment", formatting.env_label(doc.hosts(), profile)))
        for row, (label, value) in enumerate(rows):
            self.values[label] = value
            name = ttk.Label(self, text="%s:" % label)
            name.grid(row=row, column=0, sticky="nw", padx=(0, 6))
            self._widgets.append(name)
            if label == "SHA-256" and value:
                # A read-only Entry rather than a Label: the full digest is selectable.
                widget = ttk.Entry(self)
                widget.insert(0, value)
                widget.configure(state="readonly")
            else:
                widget = ttk.Label(self, text=value, wraplength=330, justify="left")
            widget.grid(row=row, column=1, sticky="nw")
            self._widgets.append(widget)


class InputsFrame(ttk.Frame):
    """Mode/profile/file pickers, provenance cards and the promotion gate."""

    def __init__(self, master, app) -> None:
        super().__init__(master, padding=8)
        self.app = app
        self._load_ticket = 0
        self._prepare_ticket = 0
        self._progress_queue: queue.Queue = queue.Queue()
        self._progress_poll_id: str | None = None
        self._progress_active = False
        self.mode_buttons: dict[str, ttk.Radiobutton] = {}

        self.profile_var = tk.StringVar(master=self)
        self.mode_var = tk.StringVar(master=self, value="single")
        self.source_var = tk.StringVar(master=self)
        self.target_var = tk.StringVar(master=self)
        self.status_var = tk.StringVar(master=self)
        self.confirm_var = tk.BooleanVar(master=self, value=False)

        self._build_controls()
        self._build_cards()
        self._build_actions()
        self.refresh()

    # -- construction -----------------------------------------------------

    def _build_controls(self) -> None:
        controls = ttk.Frame(self)
        controls.pack(side="top", fill="x")

        profile_row = ttk.Frame(controls)
        profile_row.pack(side="top", fill="x", pady=(0, 3))
        ttk.Label(profile_row, text="Profile", width=8).pack(side="left")
        self.profile_box = ttk.Combobox(profile_row, textvariable=self.profile_var,
                                        state="readonly", width=24)
        self.profile_box.pack(side="left")
        self.profile_box.bind("<<ComboboxSelected>>", lambda _event: self._select_profile())
        for text, command in (("New", self._new_profile),
                              ("Duplicate", self._duplicate_profile),
                              ("Edit", self._edit_profile),
                              ("Delete", self._delete_profile),
                              ("Load ad-hoc map…", self._load_ad_hoc)):
            ttk.Button(profile_row, text=text, command=command).pack(side="left", padx=2)

        mode_row = ttk.Frame(controls)
        mode_row.pack(side="top", fill="x", pady=(0, 3))
        ttk.Label(mode_row, text="Mode", width=8).pack(side="left")
        for value, text in _MODES:
            button = ttk.Radiobutton(mode_row, text=text, value=value,
                                     variable=self.mode_var,
                                     command=self._mode_changed)
            button.pack(side="left")
            self.mode_buttons[value] = button
        ttk.Label(mode_row, text="(the mode decides which files the pickers accept)",
                  foreground="gray").pack(side="left", padx=8)

        self._picker_row(controls, "Source", self.source_var, self._pick_source)
        self._picker_row(controls, "Target", self.target_var, self._pick_target)

        self.status_label = ttk.Label(self, textvariable=self.status_var,
                                      wraplength=860, justify="left")
        self.status_label.pack(side="top", fill="x", pady=(2, 0))

    def _picker_row(self, master, label: str, var: tk.StringVar, command) -> None:
        row = ttk.Frame(master)
        row.pack(side="top", fill="x", pady=(0, 3))
        ttk.Label(row, text=label, width=8).pack(side="left")
        entry = ttk.Entry(row, textvariable=var, state="readonly")
        entry.pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="Choose…", command=command).pack(side="left", padx=2)

    def _build_cards(self) -> None:
        cards = ttk.Frame(self)
        cards.pack(side="top", fill="both", expand=True, pady=4)
        self.source_card = DetailCard(cards, "Source")
        self.source_card.pack(side="left", fill="both", expand=True, padx=(0, 4))
        self.target_card = DetailCard(cards, "Target")
        self.target_card.pack(side="left", fill="both", expand=True)

    def _build_actions(self) -> None:
        actions = ttk.Frame(self)
        actions.pack(side="bottom", fill="x", pady=(4, 0))
        self.confirm_button = ttk.Checkbutton(
            actions, text="Confirm inputs (load the source and target first)",
            variable=self.confirm_var, command=self._toggle_confirm)
        self.confirm_button.pack(side="left")
        self.promote_button = ttk.Button(actions, text="Promote (blocked)",
                                          command=self.on_promote)
        self.promote_button.pack(side="right")
        self.promote_button.configure(state="disabled")
        self.audit_button = ttk.Button(actions, text="Audit", command=self._audit)
        self.audit_button.pack(side="right", padx=4)
        self.audit_button.configure(state="disabled")

    # -- state ------------------------------------------------------------

    def refresh(self) -> None:
        state = getattr(self.app, "state", None)
        if state is None:
            return
        self._refresh_profiles(state)
        mode = getattr(state, "mode", "single") or "single"
        self.mode_var.set(mode)
        inputs = getattr(state, "inputs", None)
        if inputs is not None and inputs.mode != mode:
            inputs = None  # never display a summary from the other mode
        profile = getattr(state, "profile", None)
        if profile is None:
            profile = getattr(inputs, "profile", None)
        if inputs is not None:
            self.source_var.set(str(inputs.source.path))
            self.target_var.set(str(inputs.target.path))
            self.source_card.show(inputs.source, profile)
            self.target_card.show(inputs.target, profile,
                                  sha256=inputs.target_sha256,
                                  mtime_ns=inputs.target_mtime_ns)
        else:
            self.source_card.show(None, profile)
            self.target_card.show(None, profile)
        self._refresh_confirm(state, inputs)
        self._refresh_buttons(state, inputs)
        if not self.status_var.get():
            self.status_var.set("Choose a source and a target file.")

    def _refresh_profiles(self, state) -> None:
        known = list(getattr(state, "profiles", None) or ())
        names = [profile.name for profile in known if profile.name]
        profile = getattr(state, "profile", None)
        if profile is not None and not profile.name:
            values = ["(ad-hoc map)"] + names
            self.profile_box.configure(values=values)
            self.profile_var.set("(ad-hoc map)")
        elif profile is not None and profile.name not in names:
            self.profile_box.configure(values=[profile.name] + names)
            self.profile_var.set(profile.name)
        else:
            self.profile_box.configure(values=names)
            self.profile_var.set(profile.name if profile is not None else "")

    def _refresh_confirm(self, state, inputs) -> None:
        self.confirm_button.configure(
            text=self._confirm_text(inputs),
            state="normal" if inputs is not None else "disabled")
        self.confirm_var.set(bool(getattr(state, "confirmed", False)) and inputs is not None)

    def _confirm_text(self, inputs) -> str:
        if inputs is None:
            return "Confirm inputs (load the source and target first)"
        source = inputs.source
        source_count = source.counts()["connections"]
        target_count = len(inputs.target.connections)
        return ("Confirm inputs: %s (%s, %s, %d connection%s) -> %s (%s, %s, %d connection%s)"
                % (source.path.name, formatting.short_hash(source.sha256), source.kind,
                   source_count, "" if source_count == 1 else "s",
                   inputs.target.path.name,
                   formatting.short_hash(inputs.target_sha256), inputs.target.kind,
                   target_count, "" if target_count == 1 else "s"))

    def _refresh_buttons(self, state, inputs) -> None:
        self.audit_button.configure(state="normal" if inputs is not None else "disabled")
        subject = getattr(state, "run", None) or inputs
        findings = list(getattr(state, "findings", None) or ())
        if not findings and subject is not None:
            findings = list(getattr(subject, "findings", None) or ())
        # Mapping findings are what the Review screen exists to fix: this button
        # only navigates there, so they must never gate it. The input guards
        # (same_file, same_environment, profile_direction, stale_input) have no
        # downstream fix and stay here.
        findings = [finding for finding in findings
                    if finding.code not in flow._MAPPING_CODES]
        if subject is None:
            blockers = ["load the source and target"]
        else:
            mode = getattr(state, "mode", None)
            if mode is None:
                mode = getattr(getattr(subject, "inputs", None), "mode", "single")
            blockers = flow.promote_blockers(
                SimpleNamespace(findings=findings, mode=mode),
                bool(getattr(state, "confirmed", False)),
                # The diff gate belongs to Review: the run it gates is produced
                # by this very button, so applying it here makes a repository
                # promotion impossible.
                True)
        if blockers:
            self.promote_button.configure(
                text="Promote (blocked: %s)" % blockers[0], state="disabled")
        else:
            self.promote_button.configure(text="Promote", state="normal")

    # -- pickers ----------------------------------------------------------

    def _pick_source(self) -> None:
        self._pick("source")

    def _pick_target(self) -> None:
        self._pick("target")

    def _filetypes(self) -> tuple:
        if getattr(getattr(self.app, "state", None), "mode", "single") == "repository":
            return (("Repository export", "*.xml"), ("All files", "*"))
        return (("PDI artifacts", "*.kjb *.ktr *.xml"), ("All files", "*"))

    def _start_dir(self, profile_attr: str, settings_attr: str, source: bool) -> str:
        state = getattr(self.app, "state", None)
        settings = getattr(state, "settings", None)
        profile = getattr(state, "profile", None)
        fallback = paths.work_source_dir() if source else paths.work_target_dir()
        for candidate in (getattr(profile, profile_attr, None), str(fallback),
                          getattr(settings, settings_attr, None)):
            if not candidate:
                continue
            path = Path(candidate)
            if not path.is_absolute():
                path = paths.workspace_root() / path
            if path.is_dir():
                return str(path)
        return str(fallback)

    def _pick(self, side: str) -> None:
        source = side == "source"
        state = getattr(self.app, "state", None)
        title = "Choose the source file" if source else "Choose the target file"
        chosen = filedialog.askopenfilename(
            parent=self, title=title,
            initialdir=self._start_dir("default_source_dir" if source else "default_target_dir",
                                       "last_source_dir" if source else "last_target_dir",
                                       source),
            filetypes=self._filetypes())
        if not chosen:
            return
        (self.source_var if source else self.target_var).set(chosen)
        settings = getattr(state, "settings", None)
        if settings is not None:
            directory = str(Path(chosen).parent)
            if source:
                settings.last_source_dir = directory
            else:
                settings.last_target_dir = directory
        self._load_inputs()

    # -- loading ----------------------------------------------------------

    def _invalidate_workers(self) -> None:
        # A result from the previous mode/profile must never land on the new one.
        self._stop_progress()
        self._load_ticket += 1
        self._prepare_ticket += 1

    def _load_inputs(self) -> None:
        state = getattr(self.app, "state", None)
        if state is None:
            return
        source, target = self.source_var.get().strip(), self.target_var.get().strip()
        if not source or not target:
            self.status_var.set("Choose both a source and a target file.")
            return
        profile = getattr(state, "profile", None) or Profile(name="")
        self._invalidate_workers()
        ticket = self._load_ticket
        # The previous run described the previous files; it must not stay one
        # click away while the new summary is still loading.
        self.promote_button.configure(text="Promote (loading the inputs…)",
                                      state="disabled")
        self.audit_button.configure(state="disabled")
        self.status_var.set("Loading %s and %s…"
                             % (Path(source).name, Path(target).name))

        def done(inputs) -> None:
            if ticket != self._load_ticket:
                return
            state.set_inputs(inputs)
            self.refresh()
            self.status_var.set("Loaded %s and %s." % (Path(source).name,
                                                      Path(target).name))
            header = getattr(self.app, "refresh_header", None)
            if callable(header):
                header()

        def failed(exc) -> None:
            if ticket != self._load_ticket:
                return
            state.set_inputs(None)
            self.refresh()
            self.status_var.set(str(exc))
            log = getattr(self.app, "log", None)
            if callable(log):
                log(str(exc))

        self._run(lambda cancel: flow.load_inputs(
            getattr(state, "mode", "single"), Path(source), Path(target), profile,
            tuple(getattr(state, "profiles", None) or ())), done, failed)

    def _run(self, fn, on_done, on_error) -> None:
        worker = getattr(self.app, "run_worker", None)
        if callable(worker):
            worker(fn, on_done, on_error)
            return
        try:
            on_done(fn(lambda: False))
        except Exception as exc:  # noqa: BLE001 - same contract as App.run_worker
            on_error(exc)

    # -- profile selection ------------------------------------------------

    def _select_profile(self) -> None:
        state = getattr(self.app, "state", None)
        name = self.profile_var.get()
        if state is None or name == "(ad-hoc map)":
            return
        chosen = next((profile for profile in getattr(state, "profiles", None) or ()
                       if profile.name == name), None)
        if chosen is None:
            self.refresh()
            return
        current = getattr(state, "profile", None)
        if current is not None and current.name == chosen.name:
            return
        state.profile = chosen
        if hasattr(state, "settings"):
            state.settings.last_profile = chosen.name
        # A different route means different rules: the mapping edits belong to
        # the previous profile and the run must be prepared again.
        self._invalidate_workers()
        state.set_inputs(None)
        self.refresh()
        header = getattr(self.app, "refresh_header", None)
        if callable(header):
            header()
        if self.source_var.get().strip() and self.target_var.get().strip():
            self._load_inputs()
        else:
            self.status_var.set("Profile %s selected; choose the source and target."
                                 % chosen.name)

    def _reload_profiles(self, select: str | None = None) -> None:
        state = getattr(self.app, "state", None)
        if state is None:
            return
        known = profiles.list_profiles(paths.profiles_dir(getattr(self.app, "home", None)))
        state.profiles = known
        chosen = None
        if select:
            chosen = next((profile for profile in known if profile.name == select), None)
        if chosen is None:
            current = getattr(state, "profile", None)
            chosen = next((profile for profile in known
                           if current is not None and profile.name == current.name), None)
        if chosen is None:
            chosen = known[0] if known else Profile(name="")
        state.profile = chosen
        if hasattr(state, "settings"):
            state.settings.last_profile = chosen.name or None
        self._invalidate_workers()
        state.set_inputs(None)
        self.refresh()
        header = getattr(self.app, "refresh_header", None)
        if callable(header):
            header()
        if self.source_var.get().strip() and self.target_var.get().strip():
            self._load_inputs()

    def _open_profile_dialog(self, mode: str) -> None:
        state = getattr(self.app, "state", None)
        current = getattr(state, "profile", None)
        if mode in ("duplicate", "edit") and (current is None or not current.name):
            messagebox.showinfo("Profile", "Select a saved profile first.", parent=self)
            return
        dialog = ProfileDialog(self, self.app, current, mode)
        self.wait_window(dialog)
        if dialog.result is not None:
            self._reload_profiles(dialog.result.name)

    def _new_profile(self) -> None:
        self._open_profile_dialog("new")

    def _duplicate_profile(self) -> None:
        self._open_profile_dialog("duplicate")

    def _edit_profile(self) -> None:
        self._open_profile_dialog("edit")

    def _delete_profile(self) -> None:
        state = getattr(self.app, "state", None)
        profile = getattr(state, "profile", None)
        if profile is None or not profile.name:
            messagebox.showinfo("Delete profile", "Select a saved profile first.",
                                parent=self)
            return
        if not messagebox.askyesno(
                "Delete profile",
                "Delete the profile %r? Its rules are removed from disk." % profile.name,
                parent=self):
            return
        try:
            profiles.delete_profile(
                profile.name, paths.profiles_dir(getattr(self.app, "home", None)))
        except InputError as exc:
            messagebox.showerror("Delete profile", str(exc), parent=self)
            return
        self._reload_profiles()

    def _load_ad_hoc(self) -> None:
        state = getattr(self.app, "state", None)
        if state is None:
            return
        chosen = filedialog.askopenfilename(
            parent=self, title="Load an ad-hoc connection map",
            initialdir=str(paths.profiles_dir(getattr(self.app, "home", None))),
            filetypes=(("Connection map", "*.json"), ("All files", "*")))
        if not chosen:
            return
        try:
            legacy = profiles.profile_from_legacy(Path(chosen))
        except InputError as exc:
            self.status_var.set(str(exc))
            return
        state.profile = legacy
        if hasattr(state, "settings"):
            state.settings.last_profile = None
        self._invalidate_workers()
        state.set_inputs(None)
        self.refresh()
        header = getattr(self.app, "refresh_header", None)
        if callable(header):
            header()
        if self.source_var.get().strip() and self.target_var.get().strip():
            self._load_inputs()
        else:
            self.status_var.set("Loaded the ad-hoc map %s; choose the source and target."
                                 % Path(chosen).name)

    # -- mode -------------------------------------------------------------

    def _mode_changed(self) -> None:
        state = getattr(self.app, "state", None)
        mode = self.mode_var.get()
        if state is None or mode not in ("single", "repository"):
            return
        if mode == getattr(state, "mode", None):
            return  # a stray click on the selected radio must not wipe the run
        state.mode = mode
        if hasattr(state, "settings"):
            state.settings.mode = mode
        # The previous summary and files belong to the other mode.
        self._invalidate_workers()
        state.set_inputs(None)
        self.source_var.set("")
        self.target_var.set("")
        self.refresh()
        self.status_var.set("Choose a %s file." % ("repository export" if mode == "repository"
                                                  else "job or transformation"))
        header = getattr(self.app, "refresh_header", None)
        if callable(header):
            header()

    # -- actions ----------------------------------------------------------

    def _toggle_confirm(self) -> None:
        state = getattr(self.app, "state", None)
        if state is None:
            return
        inputs = getattr(state, "inputs", None)
        state.confirmed = bool(self.confirm_var.get()) and inputs is not None
        recompute = getattr(state, "recompute_blockers", None)
        if callable(recompute):
            recompute()
        self._refresh_buttons(state, inputs)

    def _audit(self) -> None:
        state = getattr(self.app, "state", None)
        inputs = getattr(state, "inputs", None)
        if state is None or inputs is None:
            return
        self.audit_button.configure(state="disabled")

        def done(rows) -> None:
            if getattr(state, "inputs", None) is not inputs:
                return  # the inputs changed while the audit ran: stay disabled
            self.audit_button.configure(state="normal")
            self._show_audit(rows)

        def failed(exc) -> None:
            if getattr(state, "inputs", None) is not inputs:
                return  # stale failure: the current state owns the button
            self.audit_button.configure(state="normal")
            self.status_var.set("Audit failed: %s" % exc)
            messagebox.showerror("Audit", str(exc), parent=self)

        self._run(lambda cancel: gates.audit(inputs.source, inputs.target,
                                             getattr(state, "profile", None)
                                             or inputs.profile), done, failed)

    def _show_audit(self, rows) -> None:
        lines = []
        for status in ("identical", "renamed", "unmapped"):
            group = [row for row in rows if row.status == status]
            if not group:
                continue
            lines.append("%s (%d)" % (status.capitalize(), len(group)))
            for row in group:
                lines.append("  %-24s %3d artifact(s)  %s"
                             % (row.connection, row.source_usage, row.note))
            lines.append("")
        text = "\n".join(lines).rstrip() or "No connections to audit."
        messagebox.showinfo("Audit", text, parent=self)

    # -- preparation progress ----------------------------------------------

    def _start_progress(self) -> None:
        self._stop_progress()
        self._progress_queue = queue.Queue()
        self._progress_active = True
        self._progress_poll_id = self.after(100, self._poll_progress)

    def _stop_progress(self) -> None:
        self._progress_active = False
        if self._progress_poll_id is not None:
            try:
                self.after_cancel(self._progress_poll_id)
            except tk.TclError:
                pass
            self._progress_poll_id = None

    def _post_progress(self, ticket: int, done: int, total: int, label: str) -> None:
        # Called on the worker thread: only queue, never touch a Tk variable.
        self._progress_queue.put((ticket, done, total, label))

    def _poll_progress(self) -> None:
        self._progress_poll_id = None
        latest = None
        while True:
            try:
                ticket, done, total, label = self._progress_queue.get_nowait()
            except queue.Empty:
                break
            if ticket == self._prepare_ticket:
                latest = (done, total, label)
        if latest is not None:
            self.status_var.set("Preparing %d/%d: %s"
                                 % (latest[0], latest[1], latest[2]))
        if self._progress_active:
            self._progress_poll_id = self.after(100, self._poll_progress)

    def on_promote(self) -> None:
        state = getattr(self.app, "state", None)
        inputs = getattr(state, "inputs", None)
        if state is None or inputs is None:
            return
        self._invalidate_workers()
        ticket = self._prepare_ticket
        self._start_progress()
        self.promote_button.configure(text="Promote (preparing the run…)",
                                      state="disabled")
        self.status_var.set("Preparing the run for %s…" % inputs.source.path.name)

        def done(run) -> None:
            if ticket != self._prepare_ticket:
                return
            self._stop_progress()
            state.run = run
            state.findings = list(run.findings)
            recompute = getattr(state, "recompute_blockers", None)
            if callable(recompute):
                recompute()
            self.refresh()
            errors = sum(1 for finding in run.findings if finding.severity == "error")
            warnings = sum(1 for finding in run.findings
                           if finding.severity == "warning")
            self.status_var.set("Run prepared: %d errors, %d warnings."
                                 % (errors, warnings))
            show = getattr(self.app, "show", None)
            if callable(show):
                show("review")

        def failed(exc) -> None:
            if ticket != self._prepare_ticket:
                return
            self._stop_progress()
            # A failed preparation must never leave an older run promotable.
            state.run = None
            state.findings = list(getattr(state, "findings", None) or ()) + [
                Finding(code="prepare_error", severity="error", message=str(exc))]
            recompute = getattr(state, "recompute_blockers", None)
            if callable(recompute):
                recompute()
            self.refresh()
            self.status_var.set("Promote failed: %s" % exc)
            log = getattr(self.app, "log", None)
            if callable(log):
                log(str(exc))

        self._run(lambda cancel: flow.prepare_run(
            inputs,
            progress=lambda done, total, label: self._post_progress(
                ticket, done, total, label),
            cancel=cancel), done, failed)
