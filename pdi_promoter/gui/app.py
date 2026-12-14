from __future__ import annotations

import importlib
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import font, ttk

from .. import paths, profiles, settings
from ..document import InputError
from ..profiles import Profile
from .state import AppState
from .widgets import LogPane, scrub


class _Placeholder(ttk.Frame):
    """Stands in until a screen module from a parallel task is merged."""

    def __init__(self, master, name: str, spec: str) -> None:
        super().__init__(master, padding=24)
        ttk.Label(self, anchor="center", justify="center",
                  text="The %s screen is not installed yet.\n%s" % (name, spec),
                  ).place(relx=0.5, rely=0.5, anchor="center")

    def refresh(self) -> None:
        pass


class App(tk.Tk):
    SCREENS = {"inputs": "pdi_promoter.gui.inputs:InputsFrame",
               "inventory": "pdi_promoter.gui.inventory_screen:InventoryScreen",
               "review": "pdi_promoter.gui.review:ReviewFrame",
               "write": "pdi_promoter.gui.write:WriteFrame"}

    _DRAIN_MS = 100

    def __init__(self, home: Path | None = None) -> None:
        super().__init__()
        self.home = home
        self.title("PDI Promoter")
        self.minsize(900, 600)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.bind("<Escape>", lambda _event: self.cancel_worker())

        # A broken settings file or profile must not kill the window before it
        # exists: start from defaults and keep the message visible in the header.
        self._startup_warnings: list[str] = []
        try:
            loaded = settings.load_settings(home)
        except InputError as exc:
            loaded = settings.Settings()
            self._startup_warnings.append(str(exc))
        try:
            known = profiles.list_profiles(paths.profiles_dir(home))
        except InputError as exc:
            known = []
            self._startup_warnings.append(str(exc))
        chosen = next((item for item in known if item.name == loaded.last_profile), None)
        if chosen is None and known:
            chosen = known[0]
        if chosen is None:
            chosen = Profile(name="")
        if chosen.name:
            loaded.last_profile = chosen.name
        self.state = AppState(settings=loaded, profiles=known, profile=chosen,
                              mode=loaded.mode,
                              product_dir=(Path(loaded.product_dir) if loaded.product_dir
                                           else paths.default_build_dir()))

        self.header_var = tk.StringVar()
        header = ttk.Frame(self, padding=(8, 4))
        header.pack(side="top", fill="x")
        title_font = font.nametofont("TkDefaultFont").copy()
        title_font.configure(size=13, weight="bold")
        ttk.Label(header, text="PDI Promoter", font=title_font).pack(side="left")
        ttk.Label(header, textvariable=self.header_var).pack(side="right")
        ttk.Button(header, text="Inventory",
                   command=lambda: self.show("inventory")).pack(side="right", padx=(0, 12))
        ttk.Separator(self).pack(side="top", fill="x")

        self.container = ttk.Frame(self)
        self.container.pack(side="top", fill="both", expand=True)
        self.container.grid_rowconfigure(0, weight=1)
        self.container.grid_columnconfigure(0, weight=1)

        self.screens: dict[str, ttk.Frame] = {}
        self.log_pane: LogPane | None = None

        self._queue: queue.Queue = queue.Queue()
        self._cancel_event: threading.Event | None = None
        self._drain_id: str | None = None
        self._closing = False
        self._drain_id = self.after(self._DRAIN_MS, self._drain)
        self.show("inputs")

    # -- screens ---------------------------------------------------------

    def _build_screen(self, name: str) -> ttk.Frame:
        spec = self.SCREENS[name]
        module_name, _, class_name = spec.partition(":")
        try:
            cls = getattr(importlib.import_module(module_name), class_name)
        except (ImportError, AttributeError):
            return _Placeholder(self.container, name, spec)
        try:
            # Accept screens of either shape while Tasks 15-18 land in parallel.
            screen = cls(self.container, self)
        except TypeError:
            screen = cls(self.container)
        if not hasattr(screen, "app"):
            screen.app = self
        screen.grid(row=0, column=0, sticky="nsew")
        return screen

    def show(self, name: str) -> None:
        if name not in self.SCREENS:
            raise ValueError("unknown screen %r; choose one of %s"
                             % (name, ", ".join(self.SCREENS)))
        screen = self.screens.get(name)
        if screen is None:
            screen = self.screens[name] = self._build_screen(name)
        refresh = getattr(screen, "refresh", None)
        if callable(refresh):
            refresh()
        screen.tkraise()
        self.refresh_header()

    def refresh_header(self) -> None:
        name = self.state.profile.name or "(no profile)"
        text = "Profile: %s    Mode: %s" % (name, self.state.mode)
        if self._startup_warnings:
            text += "    Setup: %s" % "; ".join(self._startup_warnings)
        self.header_var.set(text)

    # -- worker ----------------------------------------------------------

    def run_worker(self, fn, on_done, on_error=None) -> None:
        event = threading.Event()
        self._cancel_event = event

        def target() -> None:
            try:
                value = fn(cancel=event.is_set)
            except Exception as exc:       # handed to on_error on the UI thread
                self._queue.put((on_error, exc))
            else:
                self._queue.put((on_done, value))

        threading.Thread(target=target, daemon=True).start()

    def cancel_worker(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()

    def _drain(self) -> None:
        self._drain_id = None
        while True:
            try:
                callback, value = self._queue.get_nowait()
            except queue.Empty:
                break
            if callback is None:
                self.log("worker error: %s" % value)
                continue
            try:
                callback(value)
            except Exception as exc:       # a broken screen must not kill the loop
                self.log("worker callback failed: %s" % exc)
        if self._closing:
            return
        try:
            self._drain_id = self.after(self._DRAIN_MS, self._drain)
        except tk.TclError:
            pass

    def log(self, line: str) -> None:
        self.state.log.append(scrub(line))
        if self.log_pane is not None:
            self.log_pane.append(line)

    # -- shutdown --------------------------------------------------------

    def _on_close(self) -> None:
        try:
            settings.save_settings(self.state.settings, self.home)
        except InputError as exc:
            self.log("settings were not saved: %s" % exc)
        self.destroy()

    def destroy(self) -> None:
        self._closing = True
        self.cancel_worker()
        if self._drain_id is not None:
            try:
                self.after_cancel(self._drain_id)
            except tk.TclError:
                pass
            self._drain_id = None
        super().destroy()


def main(argv: list[str] | None = None) -> int:
    app = App()
    app.mainloop()
    try:
        settings.save_settings(app.state.settings, app.home)
    except InputError:
        pass
    return 0
