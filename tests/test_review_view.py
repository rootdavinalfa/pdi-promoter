from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pdi_promoter import flow, matching, paths, profiles
from pdi_promoter.gui import viewmodels
from pdi_promoter.model import Finding
from pdi_promoter.paths import work_source_dir
from tests import fixtures, helpers

# The 19 real connection names from the sample export, verbatim.
REAL_NAMES = (
    "DB_Cinnamon",
    "MFGI",
    "MEDALLION_UAT",
    "MFGA",
    "MFGA DEV",
    "MEDALLION",
    "MFGA UAT",
    "MFGI UAT",
    "DWH - DEV",
    "Cinamon_Dev_Backup",
    "URS BAKCUP",
    "LOCAL",
    "CINNAMON_KIT",
    "MEDALLION_DUMMY",
    "NFS_DB",
    "CRS_DEV",
    "MEDALLION DEV",
    "SampleData",
    "AgileBI",
)

# The measured real run: 5 exact, 9 ambiguous, 2 variant, 1 fuzzy, 2 none.
# The target deliberately has no AgileBI / URS_Backup connection.
REAL_TARGETS = (
    "DB_Cinnamon",
    "MFGI",
    "MFGI_UAT",
    "MFGA",
    "MFGA_UAT",
    "MEDALLION",
    "MEDALLION_UAT",
    "DWH",
    "CINNAMON",
    "LOCAL",
    "CINNAMON_KIT",
    "NFS_DB",
    "CRS",
    "SampleData",
)

# A repository run on the real export measured 17 errors and 192 warnings, of
# which 184 were one start_timer_not_adopted warning per job.
REAL_WARNING_SHAPE = (
    [Finding("start_timer_not_adopted", "warning",
             "repository mode keeps job %d's own Start schedule" % i,
             artifact="job:/d/J%d" % i) for i in range(184)]
    + [Finding("duplicate_name", "warning",
                "the name 'GI_10P' exists as both a job and a transformation")
       for _ in range(8)]
)


class ValidationLinesTest(unittest.TestCase):
    def test_validation_lines(self):
        f = [Finding("unmapped", "error", "no rule for X", connection="X"),
             Finding("sql_schema", "warning", "cinnamon_dev.users")]
        self.assertEqual(viewmodels.validation_lines(f),
                         ["[ERROR] unmapped: no rule for X (X)",
                          "[WARNING] sql_schema: cinnamon_dev.users"])

    def test_one_line_per_code_with_count_errors_first(self):
        findings = list(REAL_WARNING_SHAPE)
        findings += [Finding("unmapped", "error", "no rule for %s" % name,
                             connection=name) for name in ("MFGA", "MFGI")]
        findings += [Finding("missing_target", "error", "target lacks %d" % i)
                     for i in range(15)]
        lines = viewmodels.validation_lines(findings)
        self.assertEqual(len(lines), 4)  # two error codes, two warning codes
        self.assertTrue(all(line.startswith("[ERROR]") for line in lines[:2]))
        self.assertTrue(all(line.startswith("[WARNING]") for line in lines[2:]))
        self.assertIn("[WARNING] start_timer_not_adopted ×184: repository mode "
                      "keeps job 0's own Start schedule (job:/d/J0)", lines)
        self.assertEqual(lines[3], "[WARNING] duplicate_name ×8: the name 'GI_10P' "
                         "exists as both a job and a transformation")
        # 184 + 8 warnings, never 192 rows.
        self.assertNotIn("job:/d/J183", "\n".join(lines))

    def test_detail_prefers_connection_then_artifact(self):
        both = Finding("unmapped", "error", "no rule", artifact="job:/d/J",
                       connection="X")
        artifact = Finding("leak", "error", "residual dev host", artifact="job:/d/J")
        self.assertEqual(viewmodels.validation_lines([both]),
                         ["[ERROR] unmapped: no rule (X)"])
        self.assertEqual(viewmodels.validation_lines([artifact]),
                         ["[ERROR] leak: residual dev host (job:/d/J)"])


class MappingValuesTest(unittest.TestCase):
    def test_mapping_values_include_reason(self):
        m = matching.MappingModel(["MEDALLION", "A"],
                                  ["MEDALLION", "MEDALLION_UAT", "A"])
        rows = viewmodels.mapping_values(m, {"MEDALLION": 3, "A": 1})
        self.assertIn(("MEDALLION", "", "ambiguous", "ambiguous", "3"), rows)
        self.assertIn(("A", "A", "exact", "exact", "1"), rows)

    def test_real_names_measured_breakdown(self):
        m = matching.MappingModel(REAL_NAMES, REAL_TARGETS)
        rows = viewmodels.mapping_values(m, {})
        statuses = [row[2] for row in rows]
        self.assertEqual(
            (statuses.count("exact"), statuses.count("ambiguous"),
             statuses.count("variant"), statuses.count("fuzzy"),
             statuses.count("unmapped")),
            (5, 9, 2, 1, 2))
        self.assertIn(("DWH - DEV", "DWH", "variant", "variant", "0"), rows)
        self.assertIn(("Cinamon_Dev_Backup", "CINNAMON", "fuzzy", "fuzzy 93%", "0"),
                      rows)
        self.assertIn(("MEDALLION", "", "ambiguous", "ambiguous", "0"), rows)


class MappingTableTest(unittest.TestCase):
    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_bulk_buttons_and_target_change_model(self):
        import tkinter as tk

        from pdi_promoter.gui import mapping_table

        m = matching.MappingModel(["A", "B"], ["A", "B2"])
        root = tk.Tk()
        root.withdraw()
        try:
            table = mapping_table.MappingTable(root)
            table.load(m, {"B": 4})
            self.assertIsNone(table.selected_source())
            table.accept_exact()
            self.assertEqual(m.effective()["A"], "A")
            table.tree.selection_set("B")
            self.assertEqual(table.selected_source(), "B")
            table.set_target_for_selected("B2")
            self.assertEqual(m.effective()["B"], "B2")
            self.assertEqual(table.tree.item("B", "values")[0], "B2")
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_nameless_source_is_skipped(self):
        import tkinter as tk

        from pdi_promoter.gui import mapping_table

        root = tk.Tk()
        root.withdraw()
        try:
            table = mapping_table.MappingTable(root)
            table.load(matching.MappingModel(["", "A"], ["A"]))
            self.assertEqual(table.tree.get_children(), ("A",))
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_double_click_target_opens_editor_and_status_does_not(self):
        import tkinter as tk

        from pdi_promoter.gui import mapping_table

        root = tk.Tk()
        try:
            table = mapping_table.MappingTable(root)
            table.pack(fill="both", expand=True)
            table.load(matching.MappingModel(["A", "B"], ["A", "B2"]))
            root.update()
            target = table.tree.bbox("A", "target")
            status = table.tree.bbox("A", "status")
            self.assertTrue(target and status)
            with mock.patch.object(table, "_open_editor") as opener:
                table._on_double_click(SimpleNamespace(
                    x=target[0] + target[2] // 2, y=target[1] + target[3] // 2))
                opener.assert_called_once_with("A")
                table._on_double_click(SimpleNamespace(
                    x=status[0] + status[2] // 2, y=status[1] + status[3] // 2))
                opener.assert_called_once_with("A")
        finally:
            root.destroy()


class TargetPanelTest(unittest.TestCase):
    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_show_never_renders_the_block(self):
        import tkinter as tk

        from pdi_promoter.gui import mapping_table
        from pdi_promoter.targetdict import TargetConnection, TargetDictionary

        canary = b"<connection><server>CANARY-BLOCK</server></connection>"
        target = TargetDictionary(Path("t.xml"), "transformation", {
            "DB_Cinnamon": TargetConnection(
                "DB_Cinnamon", "10.23.20.230", "cin", "JDBC", "Native", "5432",
                canary),
        })
        root = tk.Tk()
        root.withdraw()
        try:
            panel = mapping_table.TargetPanel(root)
            panel.show(target)
            panel.tree.selection_set("DB_Cinnamon")
            self.assertEqual(panel.selected_name(), "DB_Cinnamon")
            self.assertEqual(panel.tree.item("DB_Cinnamon", "values"),
                             ("10.23.20.230", "cin", "JDBC"))
            self.assertNotIn("CANARY", str(panel.tree.item("DB_Cinnamon", "values")))
        finally:
            root.destroy()


class ReviewFrameTest(unittest.TestCase):
    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_refresh_without_state_renders_placeholders(self):
        import tkinter as tk

        from pdi_promoter.gui import review

        root = tk.Tk()
        root.withdraw()
        try:
            frame = review.ReviewFrame(root, None)
            frame.refresh()
            self.assertIn("(none)", frame.profile_label.cget("text"))
            self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
            self.assertIn("load the inputs", frame.promote_button.cget("text"))
            self.assertEqual(frame.table.selected_source(), None)
        finally:
            root.destroy()


class RealExportValidationTest(helpers.TempDirTest):
    """The measured 17 errors and 192 warnings on the 67 MB export."""

    def test_groups_the_184_timer_warnings(self):
        source = work_source_dir() / "dev_export_repository.xml"
        if not source.is_file():
            self.skipTest("%s is not present" % source)
        target = fixtures.repo_xml(transformations=[fixtures.trans_xml(
            name="TT", connections=[("DB_Cinnamon", "10.23.20.230"),
                                    ("CINNAMON_KIT", "10.23.20.230")])])
        target_path = fixtures.write(self.tmp, "target.xml", target)
        run = flow.prepare_run(flow.load_inputs(
            "repository", source, target_path, profiles.Profile(name="dev2uat")))
        errors = [f for f in run.findings if f.severity == "error"]
        warnings = [f for f in run.findings if f.severity == "warning"]
        self.assertEqual((len(errors), len(warnings)), (17, 192))
        lines = viewmodels.validation_lines(run.findings)
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("[ERROR] unmapped ×17:"))
        self.assertTrue(lines[1].startswith(
            "[WARNING] start_timer_not_adopted ×184:"))
        self.assertTrue(lines[2].startswith("[WARNING] duplicate_name ×8:"))


class ReviewFrameStateTest(helpers.TempDirTest):
    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_target_panel_click_fills_the_selected_mapping_row(self):
        import tkinter as tk
        from types import SimpleNamespace

        from pdi_promoter.gui import review

        run = helpers.make_run(self.tmp)
        state = SimpleNamespace(profile=run.inputs.profile, mode="single",
                                inputs=run.inputs, run=run, confirmed=True,
                                diff_viewed=True, findings=run.findings)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = review.ReviewFrame(
                root, SimpleNamespace(state=state, show=lambda name: None))
            frame.refresh()
            self.assertEqual(frame.profile_label.cget("text"), "Profile: dev2uat")
            self.assertEqual(str(frame.promote_button.cget("state")), "normal")
            frame.table.tree.selection_set("DB_Cinnamon_Dev")
            frame.targets.tree.selection_set("DB_Cinnamon")
            frame.targets.tree.event_generate("<<TreeviewSelect>>")
            root.update_idletasks()
            self.assertEqual(run.inputs.mapping.effective(),
                             {"DB_Cinnamon_Dev": "DB_Cinnamon"})
            self.assertEqual(frame.table.tree.item("DB_Cinnamon_Dev", "values")[0],
                             "DB_Cinnamon")
        finally:
            root.destroy()


class SaveMappingsTest(helpers.TempDirTest):
    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_refused_save_as_keeps_the_existing_profile_byte_identical(self):
        import tkinter as tk

        from pdi_promoter.gui import review

        directory = paths.profiles_dir(self.tmp)
        profiles.save_profile(profiles.Profile(
            name="dev2uat", description="Development to UAT",
            expected_source_hosts=["10.23.30."]), directory)
        profiles.save_profile(profiles.Profile(name="uat2prod"), directory)
        seeded = (directory / "dev2uat.json").read_bytes()

        legacy = profiles.Profile(name="", connection_map={"A": "B"})
        state = SimpleNamespace(profile=legacy,
                                profiles=profiles.list_profiles(directory),
                                inputs=None)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = review.ReviewFrame(
                root, SimpleNamespace(state=state, home=self.tmp,
                                      show=lambda name: None))
            frame.refresh()
            frame.table.load(matching.MappingModel(["A"], ["B"], {"A": "B"}))
            frame._refresh_save(legacy)
            self.assertEqual(frame.save_button.cget("text"), "Save as profile")
            errors = []
            with mock.patch.object(review.simpledialog, "askstring",
                                   return_value="dev2uat"), \
                    mock.patch.object(review.messagebox, "showerror",
                                      side_effect=lambda _title, message, **_kw:
                                      errors.append(message)):
                frame._save_mappings()
            self.assertIn("already exists", errors[0])
            self.assertEqual((directory / "dev2uat.json").read_bytes(), seeded)
            self.assertEqual(legacy.name, "")
            self.assertIn("unnamed legacy map",
                          frame.profile_label.cget("text"))
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_successful_save_as_updates_profile_and_header(self):
        import tkinter as tk

        from pdi_promoter.gui import review

        directory = paths.profiles_dir(self.tmp)
        legacy = profiles.Profile(name="")
        state = SimpleNamespace(profile=legacy, profiles=[], inputs=None)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = review.ReviewFrame(
                root, SimpleNamespace(state=state, home=self.tmp,
                                      show=lambda name: None))
            frame.refresh()
            frame.table.load(matching.MappingModel(["A"], ["B"], {"A": "B"}))
            with mock.patch.object(review.simpledialog, "askstring",
                                   return_value="newroute"):
                frame._save_mappings()
            self.assertEqual(legacy.name, "newroute")
            self.assertEqual(legacy.connection_map, {"A": "B"})
            self.assertEqual(profiles.load_profile(
                directory / "newroute.json").connection_map, {"A": "B"})
            self.assertEqual(frame.profile_label.cget("text"), "Profile: newroute")
        finally:
            root.destroy()


class _WorkerApp:
    def __init__(self, state):
        self.state = state
        self.prepares = 0

    def run_worker(self, fn, on_done, on_error=None):
        self.prepares += 1
        try:
            result = fn(lambda: False)
        except Exception as exc:  # noqa: BLE001 - mirrors App.run_worker
            if on_error is None:
                raise
            on_error(exc)
        else:
            on_done(result)

    def show(self, name):
        pass


class MappingRevalidationTest(helpers.TempDirTest):
    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_edit_reprepares_run_and_clears_diff_review(self):
        import tkinter as tk

        from pdi_promoter.gui import review

        profile = profiles.Profile(name="dev2uat")
        source = helpers.make_doc(
            self.tmp, connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))
        target = helpers.make_target(self.tmp)
        inputs = flow.load_inputs("single", source.path, target.path, profile)
        state = SimpleNamespace(profile=profile, mode="single", inputs=inputs,
                                run=None, confirmed=True, diff_viewed=True,
                                findings=list(inputs.findings), profiles=[],
                                recompute_blockers=lambda: list(state.findings))
        app = _WorkerApp(state)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = review.ReviewFrame(root, app)
            frame.refresh()
            frame.table.accept_suggestions()
            self.assertEqual(app.prepares, 1)
            self.assertIsNotNone(state.run)
            self.assertFalse(state.diff_viewed)
            self.assertEqual(state.findings, list(state.run.findings))
            self.assertEqual(flow.promote_blockers(state.run, True, True), [])
            self.assertIn("Mapping re-validated",
                          frame.mapping_status.cget("text"))
            self.assertEqual(str(frame.promote_button.cget("state")), "normal")

            frame.table.tree.selection_set("DB_Cinnamon_Dev")
            frame.table.set_target_for_selected("MISSING")
            self.assertEqual(app.prepares, 2)
            self.assertIn("MISSING", frame.mapping_status.cget("text"))
            self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_failed_edit_stays_blocked_after_refresh(self):
        import tkinter as tk

        from pdi_promoter import document, flow
        from pdi_promoter.gui import review

        run = helpers.make_run(self.tmp)
        state = SimpleNamespace(profile=run.inputs.profile, mode="single",
                                inputs=run.inputs, run=run, confirmed=True,
                                diff_viewed=True, findings=list(run.findings),
                                profiles=[],
                                recompute_blockers=lambda: list(state.findings))
        app = _WorkerApp(state)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = review.ReviewFrame(root, app)
            frame.refresh()
            self.assertEqual(str(frame.promote_button.cget("state")), "normal")
            with mock.patch.object(
                    flow, "prepare_run",
                    side_effect=document.InputError(
                        "source changed on disk; reload it before promoting")):
                frame.table.accept_exact()
            self.assertIsNone(state.run)
            self.assertIn("source changed on disk",
                          frame.mapping_status.cget("text"))
            self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
            self.assertIn("source changed on disk",
                          frame.promote_button.cget("text"))

            frame.refresh()  # navigating away from Review and back
            self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
            self.assertIn("source changed on disk",
                          frame.promote_button.cget("text"))
            self.assertIn("mapping_error",
                          frame.validation_text.get("1.0", "end"))
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_stub_warning_is_shown_in_mapping_status(self):
        import tkinter as tk

        from pdi_promoter.gui import review

        profile = profiles.Profile(name="dev2uat")
        state = SimpleNamespace(profile=profile, inputs=None, findings=[],
                                run=None, confirmed=False, diff_viewed=False)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = review.ReviewFrame(
                root, SimpleNamespace(state=state, show=lambda name: None))
            frame.refresh()
            frame.table.load(matching.MappingModel(["A"], ["B"]))
            frame.table.tree.selection_set("A")
            frame.table.set_target_for_selected("MISSING")
            self.assertIn("is not defined in the target",
                          frame.mapping_status.cget("text"))
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
