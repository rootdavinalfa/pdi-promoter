from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Sequence

from ..diff import ArtifactDiff
from . import viewmodels

_COLUMNS = ("group", "artifact", "connections", "definitions", "references")
_HEADINGS = ("Group", "Artifact", "Connections", "Definitions", "References")
_GROUPINGS = ("artifact", "connection", "directory")


class ChangesTab(ttk.Frame):
    """Changed artifacts, grouped by artifact, connection or directory."""

    def __init__(self, master, app=None, on_focus_artifact=None, **kw):
        super().__init__(master, **kw)
        self.app = app
        self.on_focus_artifact = on_focus_artifact
        self.artifacts: list[ArtifactDiff] = []
        self.changed: list[ArtifactDiff] = []

        controls = ttk.Frame(self)
        controls.pack(side="top", fill="x")
        ttk.Label(controls, text="Group by:").pack(side="left", padx=(2, 2))
        self.grouping = tk.StringVar(value=_GROUPINGS[0])
        box = ttk.Combobox(controls, state="readonly", width=14,
                            values=_GROUPINGS, textvariable=self.grouping)
        box.pack(side="left")
        box.bind("<<ComboboxSelected>>", lambda _event: self._rebuild())
        self.summary = ttk.Label(controls, text="No changed artifacts.")
        self.summary.pack(side="left", padx=12)

        self.tree = ttk.Treeview(self, columns=_COLUMNS, show="headings",
                                 selectmode="browse", takefocus=True)
        for column, heading, width in zip(
                _COLUMNS, _HEADINGS, (180, 220, 220, 90, 90)):
            self.tree.heading(column, text=heading)
            self.tree.column(column, width=width, anchor="w")
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

    # -- public interface -------------------------------------------------

    def show(self, changes: Sequence[ArtifactDiff] | None) -> None:
        self.artifacts = list(changes or ())
        self.changed = [artifact for artifact in self.artifacts
                        if artifact.status == "changed"]
        unchanged = sum(1 for artifact in self.artifacts
                        if artifact.status == "unchanged")
        errored = sum(1 for artifact in self.artifacts
                      if artifact.status == "errored")
        self.summary.configure(
            text="%d changed, %d unchanged, %d errored of %d artifacts"
                 % (len(self.changed), unchanged, errored,
                    len(self.artifacts)))
        self._rebuild()

    # -- rendering --------------------------------------------------------

    def _rebuild(self) -> None:
        self.tree.delete(*self.tree.get_children())
        rows = viewmodels.changes_rows(self.changed, by=self.grouping.get())
        for row in rows:
            self.tree.insert("", "end", values=row)

    def _on_select(self, _event) -> None:
        if self.on_focus_artifact is None:
            return
        selected = self.tree.selection()
        if not selected:
            return
        values = self.tree.item(selected[0], "values")
        if len(values) > 1 and values[1]:
            self.on_focus_artifact(values[1])
