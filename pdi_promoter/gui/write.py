from __future__ import annotations

import getpass
import os
import shutil
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import flow, products, settings
from ..document import InputError
from ..model import Finding
from .widgets import LogPane

INVENTORY_NAME = "artifact_inventory.xlsx"
CHANGES_NAME = "changes.xlsx"
REPORT_NAME = "promotion_report.json"

# write_products() proved the loaded run invalid: inputs changed, the folder
# would clobber an input, or the output name is also a product name.
_RUN_INVALID = (
    "changed on disk since it was loaded",
    "would overwrite the input file",
    "is also written by the promotion itself",
)

_CHECKLIST = (
    "In PUC, pause every NORMAL schedule whose Source File is under the imported path.",
    "Import the artifact into Target Spoon.",
    "Test each connection (Connection > Test).",
    "Mark the job's schedule NORMAL again. Schedules you paused stay paused unless "
    "you resume them.",
)


def product_plan(run, folder, output_name) -> list[str]:
    """The exact filenames write_products() will publish, in write order."""
    names = [str(output_name)]
    if getattr(getattr(run, "inputs", None), "mode", "single") == "repository":
        names += [INVENTORY_NAME, CHANGES_NAME]
    names.append(REPORT_NAME)
    return names


def pre_import_checklist() -> list[str]:
    return list(_CHECKLIST)


def _default_operator() -> str:
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return "unknown"


class WriteFrame(ttk.Frame):
    """Product folder, exact file list, PUC checklist and Promote."""

    def __init__(self, master, app=None):
        super().__init__(master)
        self.app = app
        self._run = None
        self._conflict_answer = None
        self._conflict_batch = frozenset()
        self._active_folder = None
        self._busy = False

        self.folder_var = tk.StringVar()
        self.name_var = tk.StringVar()
        self.operator_var = tk.StringVar()

        top = ttk.Frame(self, padding=8)
        top.pack(side="top", fill="x")
        top.grid_columnconfigure(1, weight=1)
        ttk.Label(top, text="Product folder").grid(row=0, column=0, sticky="w")
        self.folder_entry = ttk.Entry(top, textvariable=self.folder_var)
        self.folder_entry.grid(row=0, column=1, sticky="ew", padx=4)
        self.browse_button = ttk.Button(top, text="Browse…", command=self._browse)
        self.browse_button.grid(row=0, column=2)
        ttk.Label(top, text="Output name").grid(row=1, column=0, sticky="w")
        self.name_entry = ttk.Entry(top, textvariable=self.name_var)
        self.name_entry.grid(row=1, column=1, sticky="ew", padx=4, pady=(4, 0))
        ttk.Label(top, text="Operator").grid(row=2, column=0, sticky="w")
        self.operator_entry = ttk.Entry(top, textvariable=self.operator_var)
        self.operator_entry.grid(row=2, column=1, sticky="ew", padx=4, pady=(4, 0))

        files = ttk.Frame(self, padding=(8, 0))
        files.pack(side="top", fill="x")
        ttk.Label(files, text="Files written by this run:").pack(anchor="w")
        self.file_list = tk.Listbox(files, height=5, exportselection=False)
        self.file_list.pack(fill="x")

        self.checklist_label = ttk.Label(
            self, padding=(8, 4), justify="left", wraplength=760,
            text="\n".join(pre_import_checklist()))
        self.checklist_label.pack(side="top", fill="x")

        controls = ttk.Frame(self, padding=8)
        controls.pack(side="top", fill="x")
        self.promote_button = ttk.Button(controls, text="Promote",
                                         command=self._on_promote)
        self.promote_button.pack(side="left")
        self.reload_button = ttk.Button(controls, text="Reload inputs",
                                        command=self._reload)
        self.reload_button.pack(side="left", padx=(8, 0))
        self.reload_button.configure(state="disabled")
        self.open_button = ttk.Button(controls, text="Open folder",
                                      command=self._open_folder)
        self.open_button.pack(side="left", padx=(8, 0))
        self.open_button.configure(state="disabled")
        self.copy_log_button = ttk.Button(controls, text="Copy log",
                                          command=self._copy_log)
        self.copy_log_button.pack(side="right")

        self.error_label = ttk.Label(self, padding=(8, 0), wraplength=760,
                                     foreground="#b00020")
        self.error_label.pack(side="top", fill="x")
        self.status_label = ttk.Label(self, padding=(8, 0), wraplength=760)
        self.status_label.pack(side="top", fill="x")
        self.result_label = ttk.Label(self, padding=(8, 0), justify="left",
                                      wraplength=760)
        self.result_label.pack(side="top", fill="x")

        self.log_pane = LogPane(self, height=8)
        self.log_pane.pack(side="bottom", fill="both", expand=True,
                           padx=8, pady=8)
        self._attach_log()

        self.folder_var.trace_add("write", lambda *_args: self._refresh_plan())
        self.name_var.trace_add("write", lambda *_args: self._refresh_plan())
        self._refresh_promote()

    # -- state ------------------------------------------------------------

    def _attach_log(self) -> None:
        app = getattr(self, "app", None)
        if app is not None:
            app.log_pane = self.log_pane

    def show(self, run) -> None:
        self._run = run
        self._conflict_answer = None
        self._conflict_batch = frozenset()
        self._active_folder = None
        self._attach_log()
        state = getattr(self.app, "state", None)
        configured = getattr(getattr(state, "settings", None), "product_dir", None)
        if configured:
            folder = Path(configured)
        else:
            folder = getattr(state, "product_dir", None) or Path("build")
        self.folder_var.set(str(folder))
        self.name_var.set(flow.default_output_name(
            getattr(run.inputs, "mode", "single"), run.inputs.source))
        self.operator_var.set(
            getattr(getattr(state, "settings", None), "operator", "")
            or _default_operator())
        self.error_label.configure(text="")
        self.status_label.configure(text="")
        self.result_label.configure(text="")
        self.reload_button.configure(state="disabled")
        self.open_button.configure(state="disabled")
        if state is not None:
            state.product_dir = Path(folder)
            state.output_name = self.name_var.get()
        self._refresh_plan()
        self._refresh_promote()

    def refresh(self) -> None:
        self._attach_log()
        state = getattr(self.app, "state", None)
        run = getattr(state, "run", None) if state is not None else None
        if run is not None:
            if run is not self._run:
                self.show(run)
                return
        elif self._run is not None:
            # Inputs were reloaded; a stale run must not stay promotable.
            self._run = None
            self._active_folder = None
            self.file_list.delete(0, "end")
            self.error_label.configure(text="")
            self.status_label.configure(text="")
            self.result_label.configure(text="")
            self.reload_button.configure(state="disabled")
            self.open_button.configure(state="disabled")
        self._refresh_plan()
        self._refresh_promote()

    def _refresh_plan(self) -> None:
        self.file_list.configure(state="normal")
        self.file_list.delete(0, "end")
        if self._run is None:
            self.file_list.configure(state="disabled")
            return
        for name in product_plan(self._run, Path(self.folder_var.get() or "."),
                                 self.name_var.get()):
            self.file_list.insert("end", name)

    def _refresh_promote(self) -> None:
        if self._busy:
            self.promote_button.configure(text="Writing…", state="disabled")
            return
        state = getattr(self.app, "state", None)
        if self._run is None:
            blockers = []
            if state is not None and getattr(state, "findings", None):
                blockers = flow.promote_blockers(
                    state, bool(getattr(state, "confirmed", False)),
                    bool(getattr(state, "diff_viewed", False)))
            if not blockers:
                blockers = ["load the inputs"]
        else:
            blockers = flow.promote_blockers(
                self._run,
                bool(getattr(state, "confirmed", False)),
                bool(getattr(state, "diff_viewed", False)))
        if blockers:
            self.promote_button.configure(text=blockers[0], state="disabled")
        else:
            self.promote_button.configure(text="Promote", state="normal")

    # -- commands ---------------------------------------------------------

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=self.folder_var.get() or None,
                                          parent=self)
        if not chosen:
            return
        self.folder_var.set(chosen)
        self._remember_settings()

    def _remember_settings(self) -> None:
        state = getattr(self.app, "state", None)
        folder = Path(self.folder_var.get())
        if state is not None:
            state.product_dir = folder
        configured = getattr(state, "settings", None)
        if configured is None:
            return
        configured.product_dir = str(folder)
        try:
            settings.save_settings(configured, getattr(self.app, "home", None))
        except InputError as exc:
            self.status_label.configure(text="settings were not saved: %s" % exc)

    def _on_promote(self) -> None:
        run = self._run
        if run is None or self._busy:
            return
        state = getattr(self.app, "state", None)
        blockers = flow.promote_blockers(
            run, bool(getattr(state, "confirmed", False)),
            bool(getattr(state, "diff_viewed", False)))
        if blockers:
            self.promote_button.configure(text=blockers[0], state="disabled")
            return
        folder_text = self.folder_var.get().strip()
        name = self.name_var.get().strip()
        operator = self.operator_var.get().strip() or _default_operator()
        self.error_label.configure(text="")
        self.status_label.configure(text="")
        self.result_label.configure(text="")
        self.open_button.configure(state="disabled")
        if not folder_text:
            self.error_label.configure(text="Enter a product folder.")
            return
        if not name:
            self.error_label.configure(text="Enter an output name.")
            return
        folder = Path(folder_text)
        self._active_folder = folder

        if state is not None:
            state.product_dir = folder
            state.output_name = name
        configured = getattr(state, "settings", None)
        if configured is not None:
            configured.product_dir = str(folder)
            configured.operator = operator
            try:
                settings.save_settings(configured, getattr(self.app, "home", None))
            except InputError as exc:
                self.app.log("settings were not saved: %s" % exc)

        # One dialog for the whole batch, on the UI thread. _ask_conflict then
        # replays that answer for the worker without touching Tk again.
        self._conflict_answer = None
        self._conflict_batch = frozenset()
        existing = [item for item in product_plan(run, folder, name)
                    if (folder / item).exists()]
        if existing:
            try:
                self._ask_conflict(existing[0])
            except products.ConflictCancelled:
                self.status_label.configure(text="cancelled, no files written")
                return

        self._busy = True
        self._refresh_promote()
        self.status_label.configure(text="Writing to %s…" % folder)
        task = lambda cancel: flow.write_products(
            run, folder, name, operator, on_conflict=self._ask_conflict)
        worker = getattr(self.app, "run_worker", None)
        if callable(worker):
            worker(task, self._written, self._failed)
        else:
            try:
                self._written(task(lambda: False))
            except Exception as exc:  # noqa: BLE001 - surface every write failure
                self._failed(exc)

    def _ask_conflict(self, name: str) -> str:
        if self._conflict_answer is not None:
            if name in self._conflict_batch:
                return self._conflict_answer
            # The dialog never listed this product: it appeared after the batch
            # was shown, so it must not inherit the batch's answer.
            raise products.ConflictCancelled("cancelled, no files written")
        if self._busy:
            # This screen asked once before the worker started; a product that
            # appeared since then is cancelled rather than touched from a thread.
            raise products.ConflictCancelled("cancelled, no files written")
        folder = Path(self.folder_var.get())
        batch = [item for item in product_plan(self._run, folder,
                                               self.name_var.get())
                 if (folder / item).exists()]
        answer = messagebox.askyesnocancel(
            "Product already exists",
            "%s already exists in %s.\n\nYes: overwrite\nNo: keep both\n"
            "Cancel: write nothing\n\nThis answer applies to every existing "
            "file in this run:\n%s" % (name, folder, "\n".join(batch)),
            parent=self)
        if answer is None:
            raise products.ConflictCancelled("cancelled, no files written")
        self._conflict_answer = "overwrite" if answer else "keep"
        self._conflict_batch = frozenset(batch)
        return self._conflict_answer

    def _written(self, paths) -> None:
        self._busy = False
        written = [Path(path) for path in paths]
        for path in written:
            self.app.log("wrote %s" % path)
        folder = self._active_folder or Path(self.folder_var.get())
        self.result_label.configure(
            text="Wrote:\n" + "\n".join(str(path) for path in written))
        self.status_label.configure(
            text="Wrote %d file%s to %s."
            % (len(written), "" if len(written) == 1 else "s", folder))
        # The successful run is over: this is how the operator starts the next one.
        self.reload_button.configure(state="normal")
        if self._can_open():
            self.open_button.configure(state="normal")
        self._refresh_promote()

    def _failed(self, exc) -> None:
        self._busy = False
        state = getattr(self.app, "state", None)
        if isinstance(exc, products.ConflictCancelled):
            self.status_label.configure(text="cancelled, no files written")
        elif isinstance(exc, InputError):
            self.error_label.configure(text=str(exc))
            self.reload_button.configure(state="normal")
            self.app.log("write refused: %s" % exc)
            if any(marker in str(exc) for marker in _RUN_INVALID):
                # The loaded run itself is invalid; it must not stay promotable.
                self._run = None
                if state is not None:
                    state.run = None
                    state.findings = list(getattr(state, "findings", ()) or ()) + [
                        Finding(code="write_error", severity="error",
                                message=str(exc))]
                self.open_button.configure(state="disabled")
                self.result_label.configure(text="")
                self._refresh_plan()
        else:
            self.error_label.configure(text="write failed: %s" % exc)
            self.app.log("write failed: %s" % exc)
        self._refresh_promote()

    def _reload(self) -> None:
        self.app.show("inputs")

    def _can_open(self) -> bool:
        if sys.platform == "win32":
            return True
        return shutil.which("open" if sys.platform == "darwin" else "xdg-open") is not None

    def _open_folder(self) -> None:
        folder = self._active_folder or Path(self.folder_var.get())
        try:
            if sys.platform == "win32":
                os.startfile(str(folder))  # type: ignore[attr-defined]
                return
            opener = shutil.which("open" if sys.platform == "darwin" else "xdg-open")
            if opener is None:
                self.status_label.configure(
                    text="no folder opener found; open %s manually." % folder)
                return
            subprocess.Popen([opener, str(folder)])
        except OSError as exc:
            self.status_label.configure(text="could not open %s: %s" % (folder, exc))

    def _copy_log(self) -> None:
        self.log_pane.copy()
