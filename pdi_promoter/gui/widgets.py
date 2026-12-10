from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk

from ..report import now_iso

# A password value can itself be "Encrypted <token>", so the token's payload
# must be destroyed BEFORE the password rule eats the word "Encrypted" and
# leaves the payload behind. Order is the security property here.
_ENCRYPTED = re.compile(r"Encrypted\s+\S+", re.IGNORECASE)
# password=, password =, Password:, Password =, with a quoted or bare value.
# A bare value stops at whitespace, &, ; or a quote (per the log contract).
_PASSWORD = re.compile(
    r"(?P<key>password\s*[=:]\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|Encrypted \*\*\*|[^\s&;\"]+)",
    re.IGNORECASE)
# JSON-shaped password (a profile or target dictionary logged as JSON): quoted
# key, colon, quoted value with escaped quotes allowed. Runs after _ENCRYPTED,
# which can consume the value's closing quote along with the token, so the
# closing quote is optional here.
_JSON_PASSWORD = re.compile(
    r'(?P<key>"password"\s*:\s*)"(?:[^"\\]|\\.)*"?',
    re.IGNORECASE)


def scrub(text: str) -> str:
    text = _ENCRYPTED.sub("Encrypted ***", text)
    text = _PASSWORD.sub(r"\g<key>***", text)
    return _JSON_PASSWORD.sub(r'\g<key>"***"', text)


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
        stamped = "%s %s\n" % (now_iso(), scrub(line))
        self.text.insert("end", stamped)
        self.text.see("end")

    def copy(self) -> str:
        text = self.text.get("1.0", "end-1c")
        self.clipboard_clear()
        self.clipboard_append(text)
        return text
