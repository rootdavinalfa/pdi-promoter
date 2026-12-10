from __future__ import annotations

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pdi_promoter import settings
from pdi_promoter.model import Finding
from pdi_promoter.gui import write as write_view
from tests import helpers


def _state(run, **overrides):
    values = dict(
        settings=settings.Settings(),
        profiles=[],
        profile=run.inputs.profile if run is not None else None,
        mode=run.inputs.mode if run is not None else "single",
        inputs=run.inputs if run is not None else None,
        run=run,
        confirmed=True,
        diff_viewed=True,
        findings=list(run.findings) if run is not None else [],
        product_dir=None,
        output_name="",
        log=[],
    )
    values.update(overrides)
    return SimpleNamespace(**values)


class _FakeApp:
    """Synchronous stand-in for gui.app.App."""

    def __init__(self, state, home=None):
        self.state = state
        self.home = home
        self.log_pane = None
        self.log_lines = []
        self.shown = []

    def run_worker(self, fn, on_done, on_error=None):
        try:
            result = fn(cancel=lambda: False)
        except Exception as exc:  # noqa: BLE001 - mirrors App.run_worker
            if on_error is None:
                raise
            on_error(exc)
        else:
            on_done(result)

    def log(self, line):
        self.log_lines.append(line)
        self.state.log.append(line)
        if self.log_pane is not None:
            self.log_pane.append(line)

    def show(self, name):
        self.shown.append(name)


class ProductPlanTest(helpers.TempDirTest):
    def test_single_mode_writes_two_files(self):
        run = helpers.make_run(self.tmp)
        self.assertEqual(
            write_view.product_plan(run, self.tmp / "build", "ready_for_target.ktr"),
            ["ready_for_target.ktr", "promotion_report.json"])

    def test_repository_mode_order(self):
        run = helpers.make_run(self.tmp, mode="repository")
        names = write_view.product_plan(
            run, self.tmp / "build", "ready_for_target_repository.xml")
        self.assertEqual(
            names,
            ["ready_for_target_repository.xml", "artifact_inventory.xlsx",
             "changes.xlsx", "promotion_report.json"])

    def test_checklist_is_the_pinned_four_steps(self):
        self.assertEqual(write_view.pre_import_checklist(), [
            "In PUC, pause every NORMAL schedule whose Source File is under "
            "the imported path.",
            "Import the artifact into Target Spoon.",
            "Test each connection (Connection > Test).",
            "Mark the job's schedule NORMAL again. Schedules you paused stay "
            "paused unless you resume them.",
        ])

    def test_checklist_mentions_pause_and_resume(self):
        text = " ".join(write_view.pre_import_checklist()).lower()
        for word in ("pause", "import", "test", "resume"):
            self.assertIn(word, text)


@unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
class WriteFrameTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        import tkinter as tk

        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)

    def make_frame(self, run, **overrides):
        state = _state(run, **overrides)
        app = _FakeApp(state, self.tmp)
        frame = write_view.WriteFrame(self.root, app)
        frame.show(run)
        return frame, app, state

    def test_show_defaults_plan_and_blocked_promote(self):
        run = helpers.make_run(self.tmp)
        folder = self.tmp / "products"
        frame, app, state = self.make_frame(
            run, settings=settings.Settings(product_dir=str(folder), operator="alice"),
            confirmed=False, diff_viewed=False)

        self.assertEqual(frame.folder_var.get(), str(folder))
        self.assertEqual(frame.name_var.get(), "ready_for_target.ktr")
        self.assertEqual(frame.operator_var.get(), "alice")
        self.assertEqual(frame.file_list.get(0, "end"),
                         ("ready_for_target.ktr", "promotion_report.json"))
        self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
        self.assertEqual(frame.promote_button.cget("text"), "confirm the inputs")
        self.assertIn("In PUC", frame.checklist_label.cget("text"))
        self.assertIn("resume them", frame.checklist_label.cget("text"))

    def test_error_finding_blocks_promote_with_its_reason(self):
        run = helpers.make_run(self.tmp)
        run.findings = list(run.findings) + [
            Finding("leak", "error", "residual dev host", artifact="job:/d/J1")]
        frame, app, state = self.make_frame(run, findings=list(run.findings))
        self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
        self.assertEqual(frame.promote_button.cget("text"),
                         "leak: residual dev host")

    def test_repository_enables_only_after_diff_viewed(self):
        run = helpers.make_run(self.tmp, mode="repository")
        frame, app, state = self.make_frame(run, diff_viewed=False)
        self.assertEqual(frame.file_list.get(0, "end"),
                         ("ready_for_target_repository.xml", "artifact_inventory.xlsx",
                          "changes.xlsx", "promotion_report.json"))
        self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
        self.assertEqual(frame.promote_button.cget("text"),
                         "open the Diff tab before promoting")

        state.diff_viewed = True
        frame.refresh()
        self.assertEqual(str(frame.promote_button.cget("state")), "normal")
        self.assertEqual(frame.promote_button.cget("text"), "Promote")

    def test_refresh_without_a_run_stays_blocked(self):
        state = _state(None)
        app = _FakeApp(state, self.tmp)
        frame = write_view.WriteFrame(self.root, app)
        frame.refresh()
        self.assertEqual(frame.file_list.get(0, "end"), ())
        self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
        self.assertIn("load the inputs", frame.promote_button.cget("text"))

    def test_promote_single_writes_both_files_and_remembers(self):
        run = helpers.make_run(self.tmp)
        folder = self.tmp / "out"
        frame, app, state = self.make_frame(run, product_dir=folder)
        with mock.patch.object(write_view.shutil, "which", return_value="/usr/bin/opener"):
            frame._on_promote()

        self.assertEqual(sorted(path.name for path in folder.iterdir()),
                         ["promotion_report.json", "ready_for_target.ktr"])
        report = json.loads((folder / "promotion_report.json").read_text("utf-8"))
        self.assertEqual(report["mode"], "single")
        self.assertEqual(report["output"]["filename"], "ready_for_target.ktr")
        self.assertEqual(report["operator"], frame.operator_var.get())
        self.assertGreater(report["output"]["size"], 0)

        for path in folder.iterdir():
            self.assertTrue(any(str(path) in line for line in app.log_lines))
        self.assertIn("ready_for_target.ktr", frame.result_label.cget("text"))
        self.assertEqual(str(frame.open_button.cget("state")), "normal")

        self.assertEqual(state.settings.product_dir, str(folder))
        self.assertEqual(state.settings.operator, frame.operator_var.get())
        saved = json.loads((self.tmp / "settings.json").read_text("utf-8"))
        self.assertEqual(saved["product_dir"], str(folder))
        self.assertEqual(saved["operator"], frame.operator_var.get())

    def test_promote_repository_writes_four_files(self):
        run = helpers.make_run(self.tmp, mode="repository")
        folder = self.tmp / "repo-out"
        frame, app, state = self.make_frame(run, product_dir=folder)
        with mock.patch.object(write_view.shutil, "which", return_value="/usr/bin/opener"):
            frame._on_promote()

        self.assertEqual(sorted(path.name for path in folder.iterdir()),
                         ["artifact_inventory.xlsx", "changes.xlsx",
                          "promotion_report.json", "ready_for_target_repository.xml"])
        self.assertEqual(len(app.log_lines), 4)

    def test_changed_input_shows_error_and_reload(self):
        run = helpers.make_run(self.tmp)
        frame, app, state = self.make_frame(run, product_dir=self.tmp / "out")
        Path(run.inputs.source.path).write_bytes(
            Path(run.inputs.source.path).read_bytes() + b"\n")

        frame._on_promote()
        self.assertIn("changed on disk", frame.error_label.cget("text"))
        self.assertEqual(str(frame.reload_button.cget("state")), "normal")
        self.assertFalse((self.tmp / "out").exists())

        frame.reload_button.invoke()
        self.assertEqual(app.shown, ["inputs"])

    def test_conflict_dialog_is_asked_once_for_the_batch(self):
        run = helpers.make_run(self.tmp)
        folder = self.tmp / "out"
        folder.mkdir()
        (folder / "ready_for_target.ktr").write_bytes(b"old artifact")
        (folder / "promotion_report.json").write_bytes(b"old report")
        frame, app, state = self.make_frame(run, product_dir=folder)
        with mock.patch.object(write_view.messagebox, "askyesnocancel",
                               return_value=False) as ask:
            frame._on_promote()

        ask.assert_called_once()
        self.assertEqual((folder / "ready_for_target.ktr").read_bytes(), b"old artifact")
        self.assertEqual((folder / "promotion_report.json").read_bytes(), b"old report")
        self.assertEqual(len(list(folder.iterdir())), 4)
        self.assertIn("Wrote 2 files", frame.status_label.cget("text"))

    def test_conflict_cancel_writes_nothing(self):
        run = helpers.make_run(self.tmp)
        folder = self.tmp / "out"
        folder.mkdir()
        (folder / "ready_for_target.ktr").write_bytes(b"old artifact")
        (folder / "promotion_report.json").write_bytes(b"old report")
        frame, app, state = self.make_frame(run, product_dir=folder)
        with mock.patch.object(write_view.messagebox, "askyesnocancel",
                               return_value=None):
            frame._on_promote()

        self.assertEqual(frame.status_label.cget("text"),
                         "cancelled, no files written")
        self.assertEqual(sorted(path.name for path in folder.iterdir()),
                         ["promotion_report.json", "ready_for_target.ktr"])
        self.assertEqual((folder / "ready_for_target.ktr").read_bytes(), b"old artifact")

    def test_log_pane_receives_app_log_and_copy_button(self):
        run = helpers.make_run(self.tmp)
        frame, app, state = self.make_frame(run)
        self.assertIs(app.log_pane, frame.log_pane)
        app.log("loaded 5 of 787 artifacts")
        self.assertIn("loaded 5 of 787 artifacts",
                      frame.log_pane.text.get("1.0", "end"))
        with mock.patch.object(frame.log_pane, "copy", return_value="log") as copier:
            frame.copy_log_button.invoke()
        copier.assert_called_once_with()

    def test_browse_remembers_the_folder(self):
        run = helpers.make_run(self.tmp)
        chosen = self.tmp / "elsewhere"
        frame, app, state = self.make_frame(run)
        with mock.patch.object(write_view.filedialog, "askdirectory",
                               return_value=str(chosen)):
            frame.browse_button.invoke()
        self.assertEqual(frame.folder_var.get(), str(chosen))
        self.assertEqual(state.settings.product_dir, str(chosen))
        saved = json.loads((self.tmp / "settings.json").read_text("utf-8"))
        self.assertEqual(saved["product_dir"], str(chosen))

    def test_open_folder_uses_the_platform_opener_path(self):
        run = helpers.make_run(self.tmp)
        frame, app, state = self.make_frame(run, product_dir=self.tmp / "out")
        with mock.patch.object(write_view.shutil, "which",
                               return_value="/usr/bin/opener") as which, \
                mock.patch.object(write_view.subprocess, "Popen") as opener:
            frame._open_folder()
        which.assert_called_once()
        opener.assert_called_once_with(["/usr/bin/opener", str(self.tmp / "out")])

    def test_open_folder_is_disabled_when_no_opener_exists(self):
        run = helpers.make_run(self.tmp)
        frame, app, state = self.make_frame(run, product_dir=self.tmp / "out")
        with mock.patch.object(write_view.shutil, "which", return_value=None), \
                mock.patch.object(write_view.subprocess, "Popen") as opener:
            frame._open_folder()
        opener.assert_not_called()
        self.assertIn("no folder opener", frame.status_label.cget("text").lower())


if __name__ == "__main__":
    unittest.main()
