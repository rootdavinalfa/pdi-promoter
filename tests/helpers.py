from __future__ import annotations

import platform
import shutil
import tempfile
import unittest
from pathlib import Path


class TempDirTest(unittest.TestCase):
    """Base for every test class in this plan; provides a fresh self.tmp."""

    tmp: Path

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pdi-promoter-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)


_tk_cached = []


def _tk_reason():
    """None when Tk can create a root here, else a short explanation."""
    if _tk_cached:
        return _tk_cached[0]
    try:
        import tkinter
    except ImportError:
        reason = "tkinter is not importable"
    else:
        try:
            root = tkinter.Tk()
        except Exception as exc:
            reason = "Tk root failed: %s" % exc
        else:
            root.withdraw()
            root.destroy()
            reason = None
    _tk_cached.append(reason)
    return reason


def have_tk() -> bool:
    return _tk_reason() is None


def _install_hint() -> str:
    if platform.system() == "Darwin":
        return "brew install python-tk@3.15 (Homebrew python omits tkinter)"
    return "sudo apt install python3-tk"


def require_tk() -> None:
    if have_tk():
        return
    raise unittest.SkipTest("%s; fix: %s" % (_tk_reason() or "Tk unavailable", _install_hint()))
