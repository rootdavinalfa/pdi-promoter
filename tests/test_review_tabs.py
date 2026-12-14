from __future__ import annotations

import unittest

from pdi_promoter import diff, flow, introspection, profiles
from pdi_promoter.gui import changes_tab, diff_pane, inventory_tab, viewmodels
from pdi_promoter.model import ArtifactKey
from tests import fixtures, helpers


def _diff_model(tmp):
    """A real repository DiffModel: T1 is rewritten, T2 is untouched."""
    data = fixtures.repo_xml(transformations=[
        fixtures.trans_xml(name="T1",
                           connections=[("DB_Cinnamon_Dev", "10.23.30.74")]),
        fixtures.trans_xml(name="T2"),
    ])
    source = fixtures.write(tmp, "two_artifacts.xml", data)
    target = helpers.make_target(tmp)
    profile = profiles.Profile(name="dev2uat",
                               connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
    run = flow.prepare_run(flow.load_inputs(
        "repository", source, target.path, profile))
    return run, run.diff


def _inventory(tmp):
    source = helpers.make_doc(
        tmp, name="WOOD_RED0_UPLOAD", steps=[("SQL", "TableInput", "")],
        sql="SELECT * FROM conv_wood_red0_reject JOIN conv_log_job")
    return introspection.build_inventory(source)


class RowBuildersTest(helpers.TempDirTest):
    def test_artifact_rows_group_and_counts(self):
        _run, model = _diff_model(self.tmp)
        rows = viewmodels.artifact_rows(model)
        labels = [(row[0].rsplit("/", 1)[-1], row[1]) for row in rows]
        self.assertIn(("T1", "changed"), labels)
        self.assertIn(("T2", "unchanged"), labels)
        self.assertEqual([row[1] for row in rows], ["changed", "unchanged"])
        self.assertEqual(rows[1][2], "0 defs / 0 refs")

    def test_inventory_rows_shape(self):
        rows = viewmodels.inventory_rows(_inventory(self.tmp))
        self.assertEqual(len(rows[0]), 6)
        self.assertEqual(rows[0][0], "WOOD_RED0_UPLOAD")
        self.assertEqual(rows[0][1], "transformation")
        self.assertEqual(rows[0][3], "conv_wood_red0_reject\nconv_log_job")

    def test_changes_rows_group_by_connection(self):
        _run, model = _diff_model(self.tmp)
        rows = viewmodels.changes_rows(model.changed(), by="connection")
        self.assertIn("DB_Cinnamon_Dev", [row[0] for row in rows])
        self.assertEqual(rows[0][1], "transformation:/d/T1")
        self.assertEqual(rows[0][3], "1")

    def test_changes_rows_group_by_artifact(self):
        _run, model = _diff_model(self.tmp)
        rows = viewmodels.changes_rows(model.changed())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "transformation:/d/T1")

    def test_diff_file_names_are_capped_and_unique(self):
        label = "transformation:/" + "x" * 400
        first = diff_pane._file_name(label, 1)
        second = diff_pane._file_name(label, 2)
        self.assertLessEqual(len(first.encode("utf-8")), 245)
        self.assertLessEqual(len(second.encode("utf-8")), 245)
        self.assertNotEqual(first, second)


class DiffTabTest(helpers.TempDirTest):
    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_show_renders_a_helpers_make_run_model(self):
        import tkinter as tk

        run = helpers.make_run(self.tmp, mode="repository")
        root = tk.Tk()
        root.withdraw()
        try:
            tab = diff_pane.DiffTab(root)
            tab.show(run.diff, run.inputs.source, run.plan)
            self.assertIn("group:changed", tab.tree.get_children())
            self.assertEqual(tab.badge.cget("text"), "1 changed of 1 artifacts")
            tab.show_artifact(run.diff.artifacts[0].key.label())
            root.update_idletasks()
            self.assertIn("DB_Cinnamon", tab.text.get("1.0", "end-1c"))
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_selection_renders_each_artifact_once(self):
        import tkinter as tk
        from unittest import mock

        run, model = _diff_model(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            tab = diff_pane.DiffTab(root)
            rendered = []
            real_render = tab._render_artifact

            def counting(label):
                rendered.append(label)
                real_render(label)

            with mock.patch.object(tab, "_render_artifact", side_effect=counting):
                tab.show(model, run.inputs.source, run.plan)
                root.update()
                self.assertEqual(rendered, ["transformation:/d/T1"])
                self.assertEqual(str(tab.text.cget("state")), "disabled")

                rendered.clear()
                tab.show_artifact("transformation:/d/T2")
                root.update()
                self.assertEqual(rendered, ["transformation:/d/T2"])

                rendered.clear()
                tab.show_artifact("transformation:/d/T2")
                root.update()
                self.assertEqual(rendered, [])

                rendered.clear()
                tab.search_var.set("T2")
                tab._populate()
                root.update()
                self.assertEqual(rendered, [])
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_save_reports_write_errors_without_raising(self):
        import tkinter as tk
        from unittest import mock

        run, model = _diff_model(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            tab = diff_pane.DiffTab(root)
            tab.show(model, run.inputs.source, run.plan)
            with mock.patch.object(diff_pane.filedialog, "askdirectory",
                                   return_value=str(self.tmp)), \
                    mock.patch.object(diff_pane.messagebox, "askyesno",
                                      return_value=False), \
                    mock.patch.object(diff_pane.messagebox, "showerror") as error, \
                    mock.patch.object(tab, "save_diff",
                                      side_effect=OSError("read-only folder")):
                tab._save()
            error.assert_called_once()
            self.assertIn("read-only folder", error.call_args[0][1])
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_tree_groups_badge_and_empty_unchanged_diff(self):
        import tkinter as tk
        from types import SimpleNamespace

        run, model = _diff_model(self.tmp)
        app = SimpleNamespace(state=SimpleNamespace(diff_viewed=False))
        root = tk.Tk()
        root.withdraw()
        try:
            tab = diff_pane.DiffTab(root, app=app)
            tab.show(model, run.inputs.source, run.plan)
            self.assertTrue(app.state.diff_viewed)
            self.assertIn("group:changed", tab.tree.get_children())
            self.assertEqual(tab.badge.cget("text"), "1 changed of 2 artifacts")
            tab.show_artifact("transformation:/d/T2")
            root.update_idletasks()
            self.assertEqual(tab.text.get("1.0", "end-1c"), "")
            self.assertEqual(tab.connection.get(), diff_pane.ALL_CONNECTIONS)
            self.assertEqual(tuple(tab.connection.cget("values")),
                             (diff_pane.ALL_CONNECTIONS, "DB_Cinnamon_Dev"))
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_show_artifact_renders_changed_and_save_writes_files(self):
        import tkinter as tk

        run, model = _diff_model(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            tab = diff_pane.DiffTab(root)
            tab.show(model, run.inputs.source, run.plan)
            tab.show_artifact("transformation:/d/T1")
            root.update_idletasks()
            self.assertIn("DB_Cinnamon", tab.text.get("1.0", "end-1c"))
            folder = self.tmp / "diffs"
            per_artifact = tab.save_diff(folder, combined=False)
            self.assertEqual([path.name for path in per_artifact],
                             ["transformation__d_T1.diff.txt"])
            self.assertIn("DB_Cinnamon", per_artifact[0].read_text(encoding="utf-8"))
            combined = tab.save_diff(folder, combined=True)
            self.assertEqual([path.name for path in combined], ["diff_report.txt"])
            self.assertIn("=== transformation:/d/T1 ===",
                          combined[0].read_text(encoding="utf-8"))
            self.assertEqual(len(model.changed()), 1)
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_errored_artifact_shows_its_error_text(self):
        import tkinter as tk

        run, model = _diff_model(self.tmp)
        span = run.inputs.source.scan.artifacts[0]
        model.artifacts.append(diff.ArtifactDiff(
            key=ArtifactKey("transformation", "/d", "T3"),
            status="errored", definitions=1, references=0, connections=(),
            start=span.start, end=span.end, error="rendering failed: boom"))
        root = tk.Tk()
        root.withdraw()
        try:
            tab = diff_pane.DiffTab(root)
            tab.show(model, run.inputs.source, run.plan)
            self.assertIn("group:errored", tab.tree.get_children())
            tab.show_artifact("transformation:/d/T3")
            root.update_idletasks()
            self.assertIn("rendering failed: boom", tab.text.get("1.0", "end-1c"))
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_copy_and_save_redact_both_password_values(self):
        import tkinter as tk

        source_data = fixtures.trans_xml(
            name="T1", connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))
        target_data = fixtures.trans_xml(
            connections=(("DB_Cinnamon", "10.23.20.230"),)).replace(
                b"Encrypted 2be98afc", b"Encrypted TARGETONLYSECRET")
        target_path = fixtures.write(self.tmp, "redact-target.xml", target_data)
        profile = profiles.Profile(
            name="p", connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
        run = flow.prepare_run(flow.load_inputs(
            "single", fixtures.write(self.tmp, "redact-source.xml", source_data),
            target_path, profile))
        secrets = ("2be98afc", "TARGETONLYSECRET", "Encrypted")
        root = tk.Tk()
        root.withdraw()
        try:
            tab = diff_pane.DiffTab(root)
            tab.show(run.diff, run.inputs.source, run.plan)
            root.update_idletasks()
            pane = tab.text.get("1.0", "end-1c")
            # FR-8: the pane keeps the block verbatim, both sides of the swap.
            self.assertIn("Encrypted 2be98afc", pane)
            self.assertIn("Encrypted TARGETONLYSECRET", pane)

            copied = tab._copy()
            for secret in secrets:
                self.assertNotIn(secret, copied)
            self.assertEqual(len(copied.splitlines()), len(pane.splitlines()))
            self.assertIn("-    <password>***</password>", copied)
            self.assertIn("+    <password>***</password>", copied)

            folder = self.tmp / "redacted"
            written = tab.save_diff(folder, combined=False)
            written += tab.save_diff(folder, combined=True)
            self.assertEqual(len(written), 2)
            for path in written:
                text = path.read_text(encoding="utf-8")
                for secret in secrets:
                    self.assertNotIn(secret, text)
                self.assertIn("<password>***</password>", text)
        finally:
            root.destroy()


class InventoryTabTest(helpers.TempDirTest):
    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_table_and_csv_export_match_rows(self):
        import csv
        import tkinter as tk

        inventory = _inventory(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            tab = inventory_tab.InventoryTab(root)
            tab.show(inventory)
            self.assertEqual(len(tab.tree.get_children()), 1)
            self.assertIn("Artifacts scanned: 1", tab.summary.cget("text"))
            path = tab.export(self.tmp, "csv")
            self.assertEqual(path.suffix, ".csv")
            with open(path, newline="", encoding="utf-8-sig") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(len(rows), len(viewmodels.inventory_rows(inventory)) + 1)
            self.assertIn("Termination Name", rows[0])
            # A multi-table cell keeps its embedded newline inside the quoted cell.
            self.assertEqual(rows[1][3], "conv_wood_red0_reject\nconv_log_job")
            self.assertEqual(path.name, "artifact_inventory_export.csv")
            workbook = tab.export(self.tmp, "xlsx")
            self.assertEqual(workbook.suffix, ".xlsx")
            self.assertEqual(workbook.name, "artifact_inventory_export.xlsx")
            self.assertTrue(workbook.read_bytes().startswith(b"PK"))
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_selection_shows_the_full_table_lists(self):
        import tkinter as tk

        inventory = _inventory(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            tab = inventory_tab.InventoryTab(root)
            tab.show(inventory)
            iid = tab.tree.get_children()[0]
            tab.tree.selection_set(iid)
            tab.tree.event_generate("<<TreeviewSelect>>")
            root.update()
            detail = tab.detail.get("1.0", "end-1c")
            self.assertIn("conv_wood_red0_reject", detail)
            self.assertIn("conv_log_job", detail)
            self.assertEqual(str(tab.detail.cget("state")), "disabled")
        finally:
            root.destroy()


class ChangesTabTest(helpers.TempDirTest):
    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_changed_and_unchanged_reconcile(self):
        import tkinter as tk

        _run, model = _diff_model(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            tab = changes_tab.ChangesTab(root)
            tab.show(model.artifacts)
            self.assertEqual(len(tab.tree.get_children()), 1)
            self.assertIn("1 changed", tab.summary.cget("text"))
            self.assertIn("1 unchanged", tab.summary.cget("text"))
            tab.grouping.set("connection")
            tab._rebuild()
            self.assertEqual(tab.tree.item(tab.tree.get_children()[0], "values")[0],
                             "DB_Cinnamon_Dev")
        finally:
            root.destroy()


class ReviewFrameTabsTest(helpers.TempDirTest):
    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_five_tabs_and_diff_selection_marks_viewed(self):
        import tkinter as tk
        from types import SimpleNamespace

        from pdi_promoter.gui import review

        run, _model = _diff_model(self.tmp)
        state = SimpleNamespace(profile=run.inputs.profile, mode="single",
                                inputs=run.inputs, run=run, confirmed=True,
                                diff_viewed=False, findings=list(run.findings),
                                profiles=[])
        root = tk.Tk()
        root.withdraw()
        try:
            frame = review.ReviewFrame(
                root, SimpleNamespace(state=state, show=lambda name: None))
            frame.refresh()
            self.assertEqual(len(frame.notebook.tabs()), 5)
            self.assertFalse(state.diff_viewed)
            frame.notebook.select(frame.diff_tab)
            root.update()
            self.assertTrue(state.diff_viewed)
            frame.notebook.select(frame.inventory_tab)
            root.update()
            iid = frame.inventory_tab.tree.get_children()[0]
            frame.inventory_tab.tree.selection_set(iid)
            frame.inventory_tab.tree.event_generate("<<TreeviewSelect>>")
            root.update()
            self.assertEqual(frame.notebook.select(), str(frame.diff_tab))
            self.assertEqual(frame.diff_tab._current,
                             frame.inventory_tab._iid_labels[iid])
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_back_to_inputs_leaves_the_wizard_re_enterable(self):
        import tkinter as tk
        from types import SimpleNamespace

        from pdi_promoter.gui import review

        run, _model = _diff_model(self.tmp)
        shown = []
        state = SimpleNamespace(profile=run.inputs.profile, mode="single",
                                inputs=run.inputs, run=run, confirmed=True,
                                diff_viewed=True, findings=list(run.findings),
                                profiles=[])
        root = tk.Tk()
        root.withdraw()
        try:
            frame = review.ReviewFrame(
                root, SimpleNamespace(state=state, show=shown.append))
            frame.refresh()
            self.assertEqual(str(frame.back_button.cget("state")), "normal")
            frame.back_button.invoke()
            self.assertEqual(shown, ["inputs"])
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
