from __future__ import annotations

from tkinter import ttk
from typing import Callable

from ..matching import MappingModel
from ..targetdict import TargetDictionary
from . import viewmodels

_COLUMNS = ("target", "status", "reason", "usage")
_HEADINGS = ("Target", "Status", "Reason", "Usage")


class MappingTable(ttk.Frame):
    """Editable connection mapping; status/reason are display-only."""

    def __init__(self, master, on_change: Callable[[], None] | None = None, **kw):
        super().__init__(master, **kw)
        self.model: MappingModel | None = None
        self.on_change = on_change
        self.last_warning = ""
        self._rows = {}
        self._usage: dict[str, int] = {}
        self._editor: ttk.Combobox | None = None

        self.tree = ttk.Treeview(self, columns=_COLUMNS, show="tree headings",
                                 selectmode="browse", takefocus=True)
        self.tree.heading("#0", text="Source")
        self.tree.column("#0", width=200, anchor="w")
        for column, heading in zip(_COLUMNS, _HEADINGS):
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=120 if column != "reason" else 160,
                             anchor="w")
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.tree.bind("<Double-1>", self._on_double_click)
        self.tree.bind("<Return>", self._on_return)

    # -- public interface -------------------------------------------------

    def load(self, model: MappingModel | None,
             usage: dict[str, int] | None = None) -> None:
        self.model = model
        self.last_warning = ""
        self._usage = dict(usage or {})
        self._render()

    def selected_source(self) -> str | None:
        selected = self.tree.selection()
        return selected[0] if selected else None

    def set_target_for_selected(self, target: str) -> None:
        source = self.selected_source()
        if self.model is None or source is None:
            return
        self._set(source, target)
        self._render()
        self._notify()

    def accept_exact(self) -> None:
        if self.model is not None:
            self.model.accept_all_exact()
            self.last_warning = ""
            self._render()
            self._notify()

    def accept_suggestions(self) -> None:
        if self.model is not None:
            self.model.accept_all_suggestions()
            self.last_warning = ""
            self._render()
            self._notify()

    def clear(self) -> None:
        if self.model is not None:
            self.model.clear()
            self.last_warning = ""
            self._render()
            self._notify()

    def _notify(self) -> None:
        if self.on_change is not None:
            self.on_change()

    def _set(self, source: str, target: str) -> None:
        warnings = self.model.set(source, target)
        self.last_warning = warnings[0] if warnings else ""

    # -- rendering --------------------------------------------------------

    def _render(self) -> None:
        selected = self.selected_source()
        self.tree.delete(*self.tree.get_children())
        self._rows = {}
        if self.model is not None:
            self._rows = {row.source: row for row in self.model.rows(self._usage)}
            for source, target, status, reason, usage in viewmodels.mapping_values(
                    self.model, self._usage):
                if not source:  # a nameless block cannot own a Treeview iid
                    continue
                self.tree.insert("", "end", iid=source,
                                 values=(target, status, reason, usage))
        if selected and self.tree.exists(selected):
            self.tree.selection_set(selected)
            self.tree.focus(selected)

    # -- inline target editor ---------------------------------------------

    def _on_double_click(self, event) -> None:
        item = self.tree.identify_row(event.y)
        bbox = self.tree.bbox(item, "target") if item else None
        if not bbox or not (bbox[0] <= event.x <= bbox[0] + bbox[2]
                             and bbox[1] <= event.y <= bbox[1] + bbox[3]):
            return  # only the target cell opens the editor
        self._open_editor(item)

    def _on_return(self, event) -> None:
        selected = self.selected_source()
        if selected is not None:
            self._open_editor(selected)

    def _open_editor(self, item: str | None) -> None:
        self._close_editor()
        if self.model is None or not item:
            return
        bbox = self.tree.bbox(item, "target")
        if not bbox:
            return
        row = self._rows.get(item)
        box = ttk.Combobox(self.tree, values=list(self.model.targets))
        box.place(x=bbox[0], y=bbox[1], width=bbox[2], height=bbox[3])
        if row is not None and row.target:
            box.set(row.target)
        self._editor = box
        box.focus_set()
        box.bind("<<ComboboxSelected>>", lambda _event: self._commit_editor(item))
        box.bind("<Return>", lambda _event: self._commit_editor(item))
        box.bind("<Escape>", lambda _event: self._close_editor())
        box.bind("<FocusOut>", lambda _event: self._close_editor())

    def _commit_editor(self, item: str) -> None:
        box = self._editor
        if box is None:
            return
        target = box.get().strip()
        self._close_editor()
        if not target or self.model is None:
            return
        self._set(item, target)
        self._render()
        self.tree.selection_set(item)
        self.tree.focus(item)
        self.tree.focus_set()
        self._notify()

    def _close_editor(self) -> None:
        box = self._editor
        self._editor = None
        if box is not None:
            box.destroy()


class TargetPanel(ttk.Frame):
    """Target connection details; deliberately never renders the credential block."""

    def __init__(self, master, on_select=None, **kw):
        super().__init__(master, **kw)
        self._on_select = on_select
        ttk.Label(self, text="Target connections").pack(anchor="w")
        self.tree = ttk.Treeview(self, columns=("host", "database", "type"),
                                 show="tree headings", selectmode="browse",
                                 takefocus=True)
        self.tree.heading("#0", text="Name")
        self.tree.column("#0", width=180, anchor="w")
        for column, heading, width in (("host", "Host", 120),
                                       ("database", "Database", 100),
                                       ("type", "Type", 90)):
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=width, anchor="w")
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._selected)

    def show(self, target: TargetDictionary | None) -> None:
        self.tree.delete(*self.tree.get_children())
        if target is None:
            return
        for name, connection in target.connections.items():
            self.tree.insert("", "end", iid=name,
                             values=(connection.host, connection.database,
                                     connection.type))

    def selected_name(self) -> str | None:
        selected = self.tree.selection()
        return selected[0] if selected else None

    def _selected(self, _event) -> None:
        name = self.selected_name()
        if name and self._on_select is not None:
            self._on_select(name)
