from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import paths
from ..diff import DiffModel, redact
from ..document import SourceDocument
from ..rewrite import RewritePlan
from . import viewmodels

ALL_CONNECTIONS = "All connections"
CHUNK_LINES = 200

_GROUP_TITLES = {"changed": "Changed", "unchanged": "Unchanged",
                 "errored": "Errored"}


def _file_name(label: str, counter: int = 1) -> str:
    safe = "".join(char if char.isalnum() or char in "-_." else "_"
                   for char in label)
    suffix = ".diff.txt" if counter < 2 else "-%d.diff.txt" % counter
    # Filesystems cap a name at 255 bytes; leave room for the counter suffix.
    limit = 245 - len(suffix)
    encoded = safe.encode("utf-8")
    if len(encoded) > limit:
        safe = encoded[:limit].decode("utf-8", "ignore")
    return safe + suffix


class DiffTab(ttk.Frame):
    """The artifact diff: status-grouped tree on the left, unified diff right.

    Rendering is chunked so a 10 MB artifact never freezes the window: the
    first CHUNK_LINES lines are inserted synchronously, the rest on idle.
    """

    def __init__(self, master, app=None, **kw):
        super().__init__(master, **kw)
        self.app = app
        self.model: DiffModel | None = None
        self.document: SourceDocument | None = None
        self.plan: RewritePlan | None = None
        self._current: str | None = None
        self._chunks: list[str] = []
        self._chunk_index = 0
        self._pending: str | None = None
        self._text_value = ""

        panes = ttk.PanedWindow(self, orient="horizontal")
        panes.pack(side="top", fill="both", expand=True)
        left = ttk.Frame(panes)
        right = ttk.Frame(panes)
        panes.add(left, weight=2)
        panes.add(right, weight=3)

        self.badge = ttk.Label(left, text="No run prepared.")
        self.badge.pack(side="top", anchor="w", padx=4, pady=(2, 0))
        search = ttk.Frame(left)
        search.pack(side="top", fill="x", padx=4)
        ttk.Label(search, text="Search:").pack(side="left")
        self.search_var = tk.StringVar()
        entry = ttk.Entry(search, textvariable=self.search_var)
        entry.pack(side="left", fill="x", expand=True)
        entry.bind("<KeyRelease>", lambda _event: self._populate())

        self.tree = ttk.Treeview(left, columns=("counts", "connections"),
                                 show="tree headings", selectmode="browse",
                                 takefocus=True)
        self.tree.heading("#0", text="Artifact")
        self.tree.column("#0", width=220, anchor="w")
        self.tree.heading("counts", text="Changes")
        self.tree.column("counts", width=110, anchor="w")
        self.tree.heading("connections", text="Connections")
        self.tree.column("connections", width=150, anchor="w")
        scroll = ttk.Scrollbar(left, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        bar = ttk.Frame(right)
        bar.pack(side="top", fill="x")
        self.changes_only = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Changes only", variable=self.changes_only,
                        command=self._rerender).pack(side="left")
        ttk.Label(bar, text="Filter by connection:").pack(side="left",
                                                        padx=(8, 2))
        self.connection = ttk.Combobox(bar, state="readonly", width=20,
                                       values=(ALL_CONNECTIONS,))
        self.connection.set(ALL_CONNECTIONS)
        self.connection.pack(side="left")
        self.connection.bind("<<ComboboxSelected>>",
                             lambda _event: self._populate())
        ttk.Button(bar, text="Previous changed",
                   command=lambda: self._step_changed(-1)).pack(side="left",
                                                               padx=(8, 0))
        ttk.Button(bar, text="Next changed",
                   command=lambda: self._step_changed(1)).pack(side="left")
        ttk.Button(bar, text="Copy diff",
                   command=self._copy).pack(side="right")
        ttk.Button(bar, text="Save diff",
                   command=self._save).pack(side="right", padx=(0, 4))

        body = ttk.Frame(right)
        body.pack(side="top", fill="both", expand=True)
        self.text = tk.Text(body, wrap="none", height=20)
        yscroll = ttk.Scrollbar(body, orient="vertical",
                                command=self.text.yview)
        xscroll = ttk.Scrollbar(body, orient="horizontal",
                                command=self.text.xview)
        self.text.configure(yscrollcommand=yscroll.set,
                            xscrollcommand=xscroll.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll.grid(row=1, column=0, sticky="ew")
        body.rowconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        self.text.tag_configure("add", foreground="#0a7d0a")
        self.text.tag_configure("remove", foreground="#b00020")
        self.text.tag_configure("hunk", foreground="#1f4fd8")
        self.text.configure(state="disabled")

        self.bind("<Destroy>", self._on_destroy)

    # -- public interface -------------------------------------------------

    def show(self, model: DiffModel | None,
             document: SourceDocument | None = None,
             plan: RewritePlan | None = None) -> None:
        self.model = model
        self.document = document
        self.plan = plan
        if model is None:
            self._current = None
            self.tree.delete(*self.tree.get_children())
            self.badge.configure(text="No run prepared.")
            self._set_connections(())
            self._show_text("")
            return

        counts = model.counts()
        self.badge.configure(
            text="%d changed of %d artifacts"
                 % (counts["changed"], counts["total"]))
        self._set_connections(sorted({name for artifact in model.artifacts
                                      for name in artifact.connections}))
        previous = self._current
        self._populate()
        # _populate only selects an existing artifact; the new plan still needs
        # one render so the pane is not left showing the previous run's text.
        if previous is not None and previous == self._current:
            self._render_artifact(previous)
        if self._is_active_tab():
            self.mark_viewed()

    def show_artifact(self, label: str) -> None:
        if self.model is None or not label:
            return
        if not self.tree.exists(label):
            # A cross-link may point at an artifact the current search hid.
            self.search_var.set("")
            self.connection.set(ALL_CONNECTIONS)
            self._populate()
        if not self.tree.exists(label):
            return
        parent = self.tree.parent(label)
        if parent:
            self.tree.item(parent, open=True)
        self.tree.selection_set(label)
        self.tree.focus(label)
        self.tree.see(label)
        if label == self._current:
            return          # already displayed; the queued select event is a no-op
        self._render_artifact(label)

    def save_diff(self, folder: Path, combined: bool = False) -> list[Path]:
        if self.model is None or self.document is None or self.plan is None:
            return []
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        if combined:
            path = folder / "diff_report.txt"
            path.write_text(
                redact(self.model.combined_report(self.document.data, self.plan)),
                encoding="utf-8")
            return [path]
        written = []
        used = set()
        for artifact in self.model.changed():
            counter = 1
            name = _file_name(artifact.key.label(), counter)
            while name in used:      # two labels can sanitize or truncate alike
                counter += 1
                name = _file_name(artifact.key.label(), counter)
            used.add(name)
            path = folder / name
            path.write_text(
                redact(artifact.unified(self.document.data, self.plan)),
                encoding="utf-8")
            written.append(path)
        return written

    def mark_viewed(self) -> None:
        state = getattr(self.app, "state", None)
        if state is not None and not getattr(state, "diff_viewed", False):
            state.diff_viewed = True

    # -- rendering --------------------------------------------------------

    def _set_connections(self, names) -> None:
        values = (ALL_CONNECTIONS,) + tuple(names)
        self.connection.configure(values=values)
        if self.connection.get() not in values:
            self.connection.set(ALL_CONNECTIONS)

    def _visible_artifacts(self):
        needle = self.search_var.get().strip().casefold()
        choice = self.connection.get()
        visible = []
        for artifact in self.model.artifacts:
            if (choice and choice != ALL_CONNECTIONS
                    and choice not in artifact.connections):
                continue
            if needle:
                hay = " ".join((artifact.key.label(), artifact.key.directory,
                                artifact.key.name) + artifact.connections)
                if needle not in hay.casefold():
                    continue
            visible.append(artifact)
        return visible

    def _populate(self) -> None:
        self.tree.delete(*self.tree.get_children())
        if self.model is None:
            return
        labels = {artifact.key.label()
                  for artifact in self._visible_artifacts()}
        rows = [row for row in viewmodels.artifact_rows(self.model)
                if row[0] in labels]
        groups: dict[str, list] = {}
        for row in rows:
            groups.setdefault(row[1], []).append(row)
        order = ["changed", "unchanged", "errored"]
        order += sorted(set(groups) - set(order))
        for status in order:
            group = groups.get(status)
            if not group:
                continue
            self.tree.insert(
                "", "end", iid="group:" + status,
                text="%s (%d)" % (_GROUP_TITLES.get(status, status.title()),
                                  len(group)),
                open=status == "changed")
            for label, _status, counts, connections in group:
                self.tree.insert("group:" + status, "end", iid=label,
                                 text=label, values=(counts, connections))
        self._select_default(rows)

    def _select_default(self, rows) -> None:
        labels = [row[0] for row in rows]
        if self._current in labels:
            self.show_artifact(self._current)
            return
        changed = [row[0] for row in rows if row[1] == "changed"]
        if changed:
            self.show_artifact(changed[0])
        elif rows:
            self.show_artifact(rows[0][0])
        else:
            self._current = None
            self._show_text("")

    def _render_artifact(self, label: str) -> None:
        artifact = next((item for item in self.model.artifacts
                         if item.key.label() == label), None) if self.model else None
        if artifact is None:
            return
        self._current = label
        if artifact.status == "errored":
            text = ("--- %s\n+++ %s:target\n@@ errored @@\n%s"
                    % (label, label, artifact.error or "rendering failed"))
        elif self.document is None or self.plan is None:
            text = ""
        else:
            text = artifact.unified(self.document.data, self.plan,
                                    changes_only=self.changes_only.get())
        self._show_text(text)

    def _rerender(self) -> None:
        if self._current is not None:
            self._render_artifact(self._current)

    def _step_changed(self, delta: int) -> None:
        if self.model is None:
            return
        changed = [artifact.key.label() for artifact in self.model.changed()]
        if not changed:
            return
        if self._current in changed:
            index = (changed.index(self._current) + delta) % len(changed)
        else:
            index = 0 if delta > 0 else len(changed) - 1
        self.show_artifact(changed[index])

    def _show_text(self, text: str) -> None:
        self._text_value = text
        self._cancel_pending()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self._chunks = text.splitlines()
        self._chunk_index = 0
        if not self._chunks:
            self.text.configure(state="disabled")
            return
        self._insert_chunk()

    def _insert_chunk(self) -> None:
        self._pending = None
        end = min(len(self._chunks), self._chunk_index + CHUNK_LINES)
        self.text.configure(state="normal")
        for index in range(self._chunk_index, end):
            line = self._chunks[index]
            tag = _line_tag(line)
            if tag:
                self.text.insert("end", line, tag)
            else:
                self.text.insert("end", line)
            self.text.insert("end", "\n")
        self.text.configure(state="disabled")
        self._chunk_index = end
        if end < len(self._chunks):
            self._pending = self.after_idle(self._insert_chunk)
        else:
            self.text.yview_moveto(0.0)

    # -- events -----------------------------------------------------------

    def _on_select(self, _event) -> None:
        selected = self.tree.selection()
        if not selected:
            return
        item = selected[0]
        if not self.tree.parent(item):
            return
        if item == self._current:
            return          # show()/show_artifact() already rendered it
        self._render_artifact(item)

    def _copy(self) -> str:
        text = redact(self._text_value)
        self.clipboard_clear()
        self.clipboard_append(text)
        return text

    def _save(self) -> None:
        folder = filedialog.askdirectory(parent=self, title="Save diff",
                                         initialdir=str(self._default_folder()))
        if not folder:
            return
        combined = messagebox.askyesno(
            "Save diff",
            "Write one combined diff_report.txt?\n"
            "Choose No to write one file per changed artifact.", parent=self)
        try:
            written = self.save_diff(Path(folder), combined)
        except (OSError, ValueError) as exc:
            messagebox.showerror("Save diff", str(exc), parent=self)
            return
        messagebox.showinfo(
            "Save diff", "%d file(s) written to %s." % (len(written), folder),
            parent=self)

    def _default_folder(self) -> Path:
        state = getattr(self.app, "state", None)
        folder = getattr(state, "product_dir", None) if state is not None else None
        return Path(folder) if folder else paths.default_build_dir()

    def _is_active_tab(self) -> bool:
        master = self.master
        if not isinstance(master, ttk.Notebook):
            return True
        try:
            return str(master.select()) == str(self)
        except tk.TclError:
            return True

    def _cancel_pending(self) -> None:
        if self._pending is not None:
            try:
                self.after_cancel(self._pending)
            except tk.TclError:
                pass
            self._pending = None

    def _on_destroy(self, event) -> None:
        if str(event.widget) == str(self):
            self._cancel_pending()


def _line_tag(line: str) -> str:
    if line.startswith("@@"):
        return "hunk"
    if line.startswith("+"):
        return "add"
    if line.startswith("-"):
        return "remove"
    return ""
