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


# These factories import their module inside the function, so importing this
# module never pulls one that a later task has not created yet.
# Target fixtures pass the prod host explicitly: connection_block's default is
# the dev host, which the leak gate forbids in anything built from a target.


def make_doc(tmp, mode="single", connections=(("DB_Cinnamon_Dev", "10.23.30.74"),),
             steps=(), name="T1", **kw):
    from pdi_promoter import document
    from tests import fixtures

    if mode == "repository":
        data = fixtures.repo_xml(transformations=[
            fixtures.trans_xml(name=name, connections=connections, steps=steps, **kw)])
        return document.load_source(fixtures.write(tmp, "repo.xml", data), mode)
    data = fixtures.trans_xml(name=name, connections=connections, steps=steps, **kw)
    return document.load_source(fixtures.write(tmp, "%s.xml" % name, data), mode)


def make_target(tmp, connections=(("DB_Cinnamon", "10.23.20.230"),), name="TT"):
    from pdi_promoter import targetdict

    return targetdict.load_target(make_target_file(tmp, connections=connections, name=name))


def make_target_file(tmp, connections=(("DB_Cinnamon", "10.23.20.230"),), name="TT", mode="single"):
    from tests import fixtures

    if mode == "repository":
        data = fixtures.repo_xml(transformations=[
            fixtures.trans_xml(name=name, connections=connections)])
    else:
        data = fixtures.trans_xml(name=name, connections=connections)
    return fixtures.write(tmp, "%s.xml" % name, data)


def make_run(tmp, mapping=None, mode="single"):
    from pdi_promoter import flow, profiles

    profile = profiles.Profile(
        name="dev2uat",
        connection_map=({"DB_Cinnamon_Dev": "DB_Cinnamon"} if mapping is None
                        else dict(mapping)))
    source = make_doc(tmp, mode=mode, connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))
    target = make_target(tmp)
    return flow.prepare_run(flow.load_inputs(mode, source.path, target.path, profile))
