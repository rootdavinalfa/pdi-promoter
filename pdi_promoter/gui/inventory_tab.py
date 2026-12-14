from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from .. import paths, xlsx
from ..introspection import Inventory
from . import viewmodels

_COLUMNS = ("termination", "kind", "schedule", "inputs", "outputs", "directory")
_HEADINGS = ("Termination Name", "Kind", "Job / Schedule Name", "Table Input",
             "Table Output", "Path")
_WIDTHS = (40, 16, 40, 50, 50, 60)
_CSV_NAME = "artifact_inventory_export.csv"
_XLSX_NAME = "artifact_inventory_export.xlsx"


class InventoryTab(ttk.Frame):
    """The FR-7 inventory table with a search box, sorting and export."""

    def __init__(self, master, app=None, on_focus_artifact=None, **kw):
        super().__init__(master, **kw)
        self.app = app
        self.on_focus_artifact = on_focus_artifact
        # The standalone inventory screen swaps the one-sheet "as displayed"
        # workbook for the four-sheet product workbook; Review keeps the default.
        self.xlsx_builder = None
        self.inventory: Inventory | None = None
        self._records: list[tuple[tuple[str, ...], str]] = []
        self._display: list[tuple[str, ...]] = []
        self._iid_labels: dict[str, str] = {}
        self._sort_column: str | None = None
        self._sort_reverse = False

        controls = ttk.Frame(self)
        controls.pack(side="top", fill="x")
        ttk.Label(controls, text="Search:").pack(side="left", padx=(2, 2))
        self.search_var = tk.StringVar()
        entry = ttk.Entry(controls, textvariable=self.search_var)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<KeyRelease>", lambda _event: self._rebuild())
        ttk.Button(controls, text="Export XLSX",
                   command=lambda: self._export("xlsx")).pack(side="right",
                                                              padx=2)
        ttk.Button(controls, text="Export CSV",
                   command=lambda: self._export("csv")).pack(side="right",
                                                             padx=2)

        self.summary = ttk.Label(self, text="No repository inventory.")
        self.summary.pack(side="bottom", fill="x", padx=2, pady=2)

        # A Treeview renders only the first line of a newline-joined cell, so
        # the selected row's full list lives here (FR-7).
        self.detail = tk.Text(self, height=4, wrap="word", state="disabled")
        self.detail.pack(side="bottom", fill="x", padx=2)

        self.tree = ttk.Treeview(self, columns=_COLUMNS, show="headings",
                                 selectmode="browse", takefocus=True)
        for column, heading in zip(_COLUMNS, _HEADINGS):
            self.tree.heading(column, text=heading,
                              command=lambda name=column: self._sort_by(name))
            self.tree.column(column, width=140, anchor="w")
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

    # -- public interface -------------------------------------------------

    def show(self, inventory: Inventory | None,
             empty_text: str = "No repository inventory (single-file mode).") -> None:
        self.inventory = inventory
        self._sort_column = None
        self._sort_reverse = False
        if inventory is None:
            self._records = []
            self.summary.configure(text=empty_text)
        else:
            rows = viewmodels.inventory_rows(inventory)
            labels = [row.key.label() for row in inventory.rows]
            self._records = list(zip(rows, labels))
            self.summary.configure(
                text="Artifacts scanned: %d   Steps scanned: %d   "
                     "Distinct tables: %d (inputs %d, outputs %d)   Dynamic: %d"
                     % (len(inventory.rows), inventory.steps_scanned,
                        inventory.distinct_tables, inventory.distinct_inputs,
                        inventory.distinct_outputs, inventory.dynamic_count))
        self._rebuild()

    def export(self, folder: Path, fmt: str) -> Path:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        rows = [list(row) for row in self._display]
        if fmt == "csv":
            path = folder / _CSV_NAME
            xlsx.write_csv(path, list(_HEADINGS), rows)
            return path
        if fmt == "xlsx":
            path = folder / _XLSX_NAME
            xlsx.write_workbook(path, [xlsx.Sheet(
                "Inventory", list(_HEADINGS), rows, list(_WIDTHS),
                freeze=True, autofilter=True)])
            return path
        raise ValueError("unknown export format %r; choose xlsx or csv" % fmt)

    # -- rendering --------------------------------------------------------

    def _rebuild(self) -> None:
        needle = self.search_var.get().strip().casefold()
        records = [record for record in self._records
                   if not needle or needle in "\n".join(record[0]).casefold()]
        if self._sort_column is not None:
            index = _COLUMNS.index(self._sort_column)
            records.sort(key=lambda record: record[0][index].casefold(),
                         reverse=self._sort_reverse)
        self.tree.delete(*self.tree.get_children())
        self._show_detail(None)
        self._display = [record[0] for record in records]
        self._iid_labels = {}
        for index, (row, label) in enumerate(records):
            iid = "row:%d" % index
            self._iid_labels[iid] = label
            self.tree.insert("", "end", iid=iid, values=row)

    def _show_detail(self, values) -> None:
        self.detail.configure(state="normal")
        self.detail.delete("1.0", "end")
        if values is not None:
            self.detail.insert("1.0", "Table Input:\n%s\n\nTable Output:\n%s"
                               % (values[3] or "(none)", values[4] or "(none)"))
        self.detail.configure(state="disabled")

    def _sort_by(self, column: str) -> None:
        if self._sort_column == column:
            self._sort_reverse = not self._sort_reverse
        else:
            self._sort_column = column
            self._sort_reverse = False
        self._rebuild()

    def _on_select(self, _event) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        # values keeps the cell's embedded newlines even though the row
        # renders only its first line.
        self._show_detail(self.tree.item(selected[0], "values"))
        if self.on_focus_artifact is None:
            return
        label = self._iid_labels.get(selected[0])
        if label:
            self.on_focus_artifact(label)

    # -- export buttons ---------------------------------------------------

    def _export(self, fmt: str) -> None:
        try:
            if fmt == "xlsx" and self.xlsx_builder is not None:
                path = self.xlsx_builder(self._default_folder())
            else:
                path = self.export(self._default_folder(), fmt)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Export inventory", str(exc), parent=self)
            return
        messagebox.showinfo("Export inventory", "Wrote %s." % path,
                            parent=self)

    def _default_folder(self) -> Path:
        state = getattr(self.app, "state", None)
        folder = getattr(state, "product_dir", None) if state is not None else None
        return Path(folder) if folder else paths.default_build_dir()
