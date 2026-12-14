from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from .. import flow, paths
from . import inventory_tab

_EMPTY = "No repository export scanned yet."


class InventoryScreen(ttk.Frame):
    """Source-only repository inventory: scan one export and send its XLSX.

    No target, no profile, no promotion. The table, search, sorting, detail
    pane and CSV export are the review screen's widgets, reused as-is.
    """

    def __init__(self, master, app) -> None:
        super().__init__(master, padding=8)
        self.app = app
        self._ticket = 0
        self.last_scan: flow.SourceInventory | None = None
        self.path_var = tk.StringVar(master=self)
        self.status_var = tk.StringVar(
            master=self, value="Choose a repository export.")

        controls = ttk.Frame(self)
        controls.pack(side="top", fill="x")
        ttk.Button(controls, text="Back to inputs",
                   command=lambda: self.app.show("inputs")).pack(side="left")
        ttk.Label(controls, text="Repository export:").pack(side="left", padx=(12, 4))
        ttk.Entry(controls, textvariable=self.path_var).pack(
            side="left", fill="x", expand=True)
        ttk.Button(controls, text="Browse…", command=self._browse).pack(
            side="left", padx=(4, 0))
        self.scan_button = ttk.Button(controls, text="Scan", command=self._scan)
        self.scan_button.pack(side="left", padx=(4, 0))

        self.tab = inventory_tab.InventoryTab(self, app=app)
        # The standalone export is the four-sheet product workbook, not the
        # review tab's one-sheet "as displayed" workbook.
        self.tab.xlsx_builder = self._write_xlsx
        self.tab.show(None, empty_text=_EMPTY)
        self.tab.pack(side="top", fill="both", expand=True, pady=(8, 0))
        ttk.Label(self, textvariable=self.status_var, anchor="w").pack(
            fill="x", pady=(4, 0))

    # App.show() calls refresh() on every visit; a scan owns its own result.
    def refresh(self) -> None:
        pass

    # -- picking ----------------------------------------------------------

    def _browse(self) -> None:
        chosen = filedialog.askopenfilename(
            parent=self, title="Choose a repository export",
            initialdir=self._start_dir(),
            filetypes=(("Repository export", "*.xml"), ("All files", "*")))
        if not chosen:
            return
        self.path_var.set(chosen)
        self._scan()

    def _start_dir(self) -> str:
        state = getattr(self.app, "state", None)
        settings = getattr(state, "settings", None)
        for candidate in (getattr(settings, "last_source_dir", None),
                          str(paths.work_source_dir())):
            if not candidate:
                continue
            path = Path(candidate)
            if not path.is_absolute():
                path = paths.workspace_root() / path
            if path.is_dir():
                return str(path)
        return str(paths.work_source_dir())

    # -- scanning ---------------------------------------------------------

    def _scan(self) -> None:
        text = self.path_var.get().strip()
        self._ticket += 1
        # The previous file's rows must not stay one click away while this one
        # loads: Export would attribute A's workbook to B's filename.
        self.last_scan = None
        self.tab.show(None, empty_text=_EMPTY)
        if not text:
            self.scan_button.configure(state="normal")
            self.status_var.set("Choose a repository export first.")
            return
        path = Path(text)
        ticket = self._ticket
        self.scan_button.configure(state="disabled")
        self.status_var.set("Scanning %s…" % path.name)

        def done(scan) -> None:
            if ticket != self._ticket:
                return          # a newer scan owns the screen
            self.scan_button.configure(state="normal")
            self.last_scan = scan
            self.tab.show(scan.inventory)
            self.status_var.set(
                "Scanned %s: %d artifacts, %d steps, %d distinct tables."
                % (path.name, len(scan.inventory.rows),
                   scan.inventory.steps_scanned, scan.inventory.distinct_tables))

        def failed(exc) -> None:
            if ticket != self._ticket:
                return
            self.scan_button.configure(state="normal")
            self.last_scan = None
            self.tab.show(None, empty_text=_EMPTY)
            self.status_var.set("Could not scan %s: %s" % (path.name, exc))
            log = getattr(self.app, "log", None)
            if callable(log):
                log(str(exc))

        worker = getattr(self.app, "run_worker", None)
        if callable(worker):
            worker(lambda cancel: flow.load_inventory(path), done, failed)
            return
        try:
            done(flow.load_inventory(path))
        except Exception as exc:  # noqa: BLE001 - same contract as App.run_worker
            failed(exc)

    # -- export -----------------------------------------------------------

    def _write_xlsx(self, folder: Path) -> Path:
        if self.last_scan is None:
            raise ValueError("scan a repository export before exporting it")
        if self.last_scan.source.path != Path(self.path_var.get().strip()):
            raise ValueError("the path changed since the scan; scan it again")
        return flow.write_inventory(self.last_scan, folder)
