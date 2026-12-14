from __future__ import annotations

import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tests import fixtures, helpers
from tests.helpers import require_tk

from pdi_promoter import flow
from pdi_promoter.gui import app as gui_app, inventory_screen, inventory_tab


class _FakeApp:
    """Synchronous (or deferred) stand-in for App, no threads."""

    def __init__(self, state, defer: bool = False) -> None:
        self.state = state
        self.defer = defer
        self.shown: list[str] = []
        self.logged: list[str] = []
        self.pending: list[tuple] = []

    def run_worker(self, fn, on_done, on_error=None) -> None:
        if self.defer:
            self.pending.append((fn, on_done, on_error))
            return
        try:
            on_done(fn(lambda: False))
        except Exception as exc:  # noqa: BLE001 - mirrors App.run_worker
            if on_error is None:
                raise
            on_error(exc)

    def deliver(self, index: int = 0) -> None:
        fn, on_done, on_error = self.pending.pop(index)
        try:
            on_done(fn(lambda: False))
        except Exception as exc:  # noqa: BLE001 - mirrors App.run_worker
            on_error(exc)

    def show(self, name: str) -> None:
        self.shown.append(name)

    def log(self, line: str) -> None:
        self.logged.append(line)


class InventoryScreenTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        require_tk()
        import tkinter as tk
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self._destroy)
        self.state = SimpleNamespace(product_dir=self.tmp / "build", settings=None)

    def _destroy(self):
        try:
            self.root.destroy()
        except Exception:
            pass

    def _screen(self, app=None):
        app = app or _FakeApp(self.state)
        screen = inventory_screen.InventoryScreen(self.root, app)
        self.addCleanup(screen.destroy)
        return screen, app

    def _repo(self, name: str, transformations: int, jobs: int = 0) -> Path:
        return fixtures.write(self.tmp, name, fixtures.repo_xml(
            transformations=[fixtures.trans_xml(name="T%d" % i, directory="/d")
                            for i in range(transformations)],
            jobs=[fixtures.job_xml(name="J%d" % i, directory="/d")
                  for i in range(jobs)]))

    # -- scanning ---------------------------------------------------------

    def test_scan_lists_every_artifact_without_a_target(self):
        screen, _app = self._screen()
        screen.path_var.set(str(self._repo("repo.xml", transformations=2, jobs=1)))
        screen._scan()
        self.assertEqual(len(screen.tab.tree.get_children()), 3)
        self.assertEqual(str(screen.scan_button.cget("state")), "normal")
        self.assertIn("3 artifacts", screen.status_var.get())
        self.assertIsNotNone(screen.last_scan)

    def test_single_artifact_is_rejected_with_a_clear_message(self):
        path = fixtures.write(
            self.tmp, "one.ktr", fixtures.trans_xml(name="T1", directory="/d"))
        screen, _app = self._screen()
        screen.path_var.set(str(path))
        screen._scan()
        self.assertIn("not a repository export", screen.status_var.get())
        self.assertEqual(screen.tab.tree.get_children(), ())
        self.assertIsNone(screen.last_scan)
        self.assertEqual(len(screen.app.logged), 1)

    def test_an_older_scan_cannot_replace_a_newer_result(self):
        app = _FakeApp(self.state, defer=True)
        screen, _app = self._screen(app)
        first = self._repo("first.xml", transformations=1)
        second = self._repo("second.xml", transformations=2)

        screen.path_var.set(str(first))
        screen._scan()
        screen.path_var.set(str(second))
        screen._scan()
        self.assertEqual(len(app.pending), 2)

        app.deliver(index=1)          # the current scan lands first
        self.assertEqual(len(screen.tab.tree.get_children()), 2)
        current = screen.last_scan
        self.assertIsNotNone(current)

        app.deliver(index=0)          # the older success must change nothing
        self.assertEqual(len(screen.tab.tree.get_children()), 2)
        self.assertIs(screen.last_scan, current)
        self.assertEqual(str(screen.scan_button.cget("state")), "normal")

    def test_a_stale_failure_cannot_clear_a_newer_result(self):
        app = _FakeApp(self.state, defer=True)
        screen, _app = self._screen(app)
        missing = self.tmp / "gone.xml"
        second = self._repo("second.xml", transformations=2)

        screen.path_var.set(str(missing))
        screen._scan()
        screen.path_var.set(str(second))
        screen._scan()
        self.assertEqual(len(app.pending), 2)

        app.deliver(index=1)          # the current scan lands first
        self.assertEqual(len(screen.tab.tree.get_children()), 2)
        current = screen.last_scan

        app.deliver(index=0)          # the older failure must change nothing
        self.assertEqual(len(screen.tab.tree.get_children()), 2)
        self.assertIs(screen.last_scan, current)
        self.assertEqual(str(screen.scan_button.cget("state")), "normal")

    def test_a_pending_scan_clears_the_previous_exportable_result(self):
        screen, _app = self._screen()
        repo = self._repo("repo.xml", transformations=2)
        screen.path_var.set(str(repo))
        screen._scan()
        self.assertIsNotNone(screen.last_scan)

        screen.path_var.set("")
        screen._scan()
        self.assertIsNone(screen.last_scan)
        self.assertEqual(screen.tab.tree.get_children(), ())

    # -- export -----------------------------------------------------------

    def test_export_writes_the_four_sheet_product_workbook(self):
        screen, _app = self._screen()
        repo = fixtures.write(self.tmp, "repo.xml", fixtures.repo_xml(
            transformations=[
                fixtures.trans_xml(name="T1", directory="/d",
                                   connections=[("DB_Cinnamon_Dev", "10.23.30.74")]),
                fixtures.trans_xml(name="T2", directory="/d")],
            jobs=[fixtures.job_xml(name="J1", directory="/d")]))
        screen.path_var.set(str(repo))
        screen._scan()
        path = screen._write_xlsx(self.tmp / "out")
        self.assertEqual(path.name, "artifact_inventory_repository.xlsx")
        self.assertTrue(path.exists())

        with zipfile.ZipFile(path) as archive:
            workbook = ET.fromstring(archive.read("xl/workbook.xml"))
            ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            names = [sheet.get("name") for sheet in workbook.findall(".//m:sheet", ns)]
            sheets = [archive.read("xl/worksheets/sheet%d.xml" % index)
                      for index in (1, 2, 3, 4)]
            inventory_rows = sheets[0].count(b"<row ")
            connections_rows = sheets[2].count(b"<row ")
        self.assertEqual(names, ["Inventory", "Tables", "Connections", "Summary"])
        self.assertEqual(inventory_rows, 4)          # header + three artifacts
        # The fixture really carries a connection with Encrypted 2be98afc.
        self.assertEqual(connections_rows, 1)        # header only, no target
        for sheet in sheets:
            self.assertNotIn(b"10.23.30.74", sheet)
            self.assertNotIn(b"2be98afc", sheet)

    def test_export_after_editing_the_path_is_refused(self):
        screen, _app = self._screen()
        screen.path_var.set(str(self._repo("repo.xml", transformations=1)))
        screen._scan()
        screen.path_var.set(str(self.tmp / "other.xml"))
        with self.assertRaisesRegex(ValueError, "path changed"):
            screen._write_xlsx(self.tmp / "out")

    def test_empty_state_does_not_mention_single_file_mode(self):
        screen, _app = self._screen()
        self.assertEqual(screen.tab.summary.cget("text"),
                         "No repository export scanned yet.")

    def test_export_without_a_scan_is_refused(self):
        screen, _app = self._screen()
        with mock.patch.object(inventory_tab.messagebox, "showerror") as dialog:
            screen.tab._export("xlsx")
        self.assertIn("scan a repository export", str(dialog.call_args))

    # -- shell ------------------------------------------------------------

    def test_header_button_and_lazy_screen_are_wired(self):
        app = gui_app.App(home=self.tmp)
        self.addCleanup(app.destroy)
        self.assertIn("inventory", app.SCREENS)
        button = None
        labels = []

        def walk(widget):
            nonlocal button
            for child in widget.winfo_children():
                try:
                    text = child.cget("text")
                except Exception:
                    text = None
                if text is not None:
                    labels.append(text)
                    if text == "Inventory" and "Button" in child.winfo_class():
                        button = child
                walk(child)

        walk(app)
        self.assertIn("Inventory", labels)
        self.assertIsNotNone(button)
        button.invoke()
        app.update()
        self.assertIsInstance(app.screens["inventory"],
                              inventory_screen.InventoryScreen)
        self.assertTrue(app.screens["inventory"].winfo_ismapped())


class LoadInventoryTest(helpers.TempDirTest):
    """The facade's target-free scan, without Tk."""

    def test_load_inventory_returns_the_scanned_document(self):
        path = fixtures.write(self.tmp, "repo.xml", fixtures.repo_xml(
            transformations=[fixtures.trans_xml(name="T1", directory="/d")],
            jobs=[fixtures.job_xml(name="J1", directory="/d")]))
        scan = flow.load_inventory(path)
        self.assertEqual(len(scan.inventory.rows), 2)
        self.assertEqual(scan.source.kind, "repository")
        self.assertEqual(scan.source.sha256,
                         __import__("hashlib").sha256(path.read_bytes()).hexdigest())
