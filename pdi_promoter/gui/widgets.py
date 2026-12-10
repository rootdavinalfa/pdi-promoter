from __future__ import annotations

import re
import time
import tkinter as tk
from tkinter import ttk

# Anything after "password=" or "Encrypted" is a credential; the value itself
# must never reach a widget, a clipboard, or state.log.
_PASSWORD = re.compile(r"password=\S*", re.IGNORECASE)
_ENCRYPTED = re.compile(r"Encrypted\s+\S+", re.IGNORECASE)


def scrub(text: str) -> str:
    text = _PASSWORD.sub("password=***", text)
    return _ENCRYPTED.sub("Encrypted ***", text)


class LogPane(ttk.Frame):
    """Timestamped, credential-scrubbed rolling log."""

    def __init__(self, master, height: int = 10) -> None:
        super().__init__(master)
        self.text = tk.Text(self, height=height, wrap="none")
        scroll = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        self.text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

    def append(self, line: str) -> None:
        stamped = "%s %s\n" % (time.strftime("%H:%M:%S"), scrub(line))
        self.text.insert("end", stamped)
        self.text.see("end")

    def copy(self) -> str:
        text = self.text.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(text)
        return text
