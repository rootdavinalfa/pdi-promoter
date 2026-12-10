from __future__ import annotations

import unittest

from pdi_promoter import diff, document, rewrite, targetdict
from pdi_promoter.paths import work_source_dir
from tests import fixtures, helpers


class DiffModelTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        data = fixtures.repo_xml(transformations=[
            fixtures.trans_xml(name="T1", directory="/d",
                               connections=(("DB_Cinnamon_Dev", "10.23.30.74"),),
                               steps=(("Read", "TableInput", "DB_Cinnamon_Dev"),)),
            fixtures.trans_xml(name="T2", directory="/d",
                               connections=(("DB_OTHER", "10.0.0.7"),)),
        ])
        self.doc = document.load_source(fixtures.write(self.tmp, "repo.xml", data), "repository")
        self.target = helpers.make_target(self.tmp)
        self.plan = rewrite.plan_document(self.doc, self.target,
                                          {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        self.model = diff.DiffModel.build(self.doc, self.plan)

    def test_status_and_counts(self):
        self.assertEqual(self.model.counts(), {"total": 2, "changed": 1,
                                               "unchanged": 1, "errored": 0})
        self.assertEqual(self.model.artifacts[0].definitions,
                         len(self.plan.splices) - self.model.artifacts[0].references)
        self.assertEqual(self.model.artifacts[0].definitions, 1)
        self.assertEqual(self.model.artifacts[0].references, 1)
        self.assertEqual(self.model.artifacts[0].status, "changed")
        self.assertEqual(self.model.artifacts[1].status, "unchanged")
        self.assertEqual([a.key.name for a in self.model.changed()], ["T1"])

    def test_untouched_artifact_has_no_splices_and_no_connections(self):
        untouched = self.model.artifacts[1]
        self.assertEqual((untouched.definitions, untouched.references), (0, 0))
        self.assertEqual(untouched.connections, ())
        self.assertEqual(untouched.key.label(), "transformation:/d/T2")

    def test_connections_are_the_touched_source_names(self):
        self.assertEqual(self.model.artifacts[0].connections, ("DB_Cinnamon_Dev",))
        self.assertEqual([a.key.name for a in self.model.filter_connection("DB_Cinnamon_Dev")],
                         ["T1"])
        self.assertEqual(self.model.filter_connection("DB_OTHER"), [])
        self.assertEqual(self.model.filter_connection("db_cinnamon_dev"), [])

    def test_reference_only_change_names_the_source_connection(self):
        # The definition already carries the target name, so the only splice is
        # the reference; a definition-only attribution path would miss it.
        data = fixtures.trans_xml(
            name="RefOnly",
            connections=(("DB_Cinnamon", "10.23.30.74"),),
            steps=(("Read", "TableInput", "DB_Cinnamon_Dev"),))
        doc = document.load_source(fixtures.write(self.tmp, "ref.ktr", data), "single")
        plan = rewrite.plan_document(doc, self.target, {"DB_Cinnamon_Dev": "DB_Cinnamon"})
        self.assertEqual([s.kind for s in plan.splices], ["reference"])
        model = diff.DiffModel.build(doc, plan)
        artifact = model.artifacts[0]
        self.assertEqual((artifact.definitions, artifact.references), (0, 1))
        self.assertEqual(artifact.connections, ("DB_Cinnamon_Dev",))
        self.assertEqual([a.key.name for a in model.filter_connection("DB_Cinnamon_Dev")],
                         ["RefOnly"])
        self.assertEqual(artifact.status, "changed")

    def test_changes_only_hides_context(self):
        text = self.model.artifacts[0].unified(self.doc.data, self.plan, changes_only=True)
        for line in text.splitlines():
            self.assertFalse(line.startswith(" "), line)  # no context lines at all
            self.assertTrue(line.startswith(("-", "+", "@", "\\")), line)
        self.assertIn("-    <name>DB_Cinnamon_Dev</name>", text)
        self.assertIn("+    <name>DB_Cinnamon</name>", text)

    def test_changes_only_is_context_zero(self):
        artifact = self.model.artifacts[0]
        self.assertEqual(artifact.unified(self.doc.data, self.plan, changes_only=True),
                         artifact.unified(self.doc.data, self.plan, context=0))

    def test_unified_headers_and_full_context(self):
        text = self.model.artifacts[0].unified(self.doc.data, self.plan)
        self.assertTrue(text.startswith(
            "--- transformation:/d/T1\n+++ transformation:/d/T1:target\n@@ "), text)
        self.assertIn(" <name>", text)
        self.assertIn("-    <server>10.23.30.74</server>", text)
        self.assertIn("+    <server>10.23.20.230</server>", text)
        self.assertNotIn("T2", text)

    def test_combined_report_is_per_artifact(self):
        report = self.model.combined_report(self.doc.data, self.plan)
        self.assertIn("=== transformation:/d/T1 ===", report)
        self.assertNotIn("=== transformation:/d/T2 ===", report)
        self.assertNotIn("10.0.0.7", report)

    def test_identity_plan_reports_nothing_changed(self):
        plan = rewrite.plan_document(self.doc, self.target, {})
        model = diff.DiffModel.build(self.doc, plan)
        self.assertEqual(model.counts(), {"total": 2, "changed": 0,
                                          "unchanged": 2, "errored": 0})
        self.assertEqual(model.combined_report(self.doc.data, plan), "")

    def test_start_timer_is_no_definition_nor_reference_but_changes_the_job(self):
        source = fixtures.job_xml(name="J1", directory="/d").replace(
            b"<intervalSeconds>60</intervalSeconds>", b"<intervalSeconds>15</intervalSeconds>")
        target = fixtures.job_xml(name="J1", directory="/d")
        job = document.load_source(fixtures.write(self.tmp, "s.kjb", source), "single")
        target_job = document.load_source(fixtures.write(self.tmp, "t.kjb", target), "single")
        plan = rewrite.RewritePlan(rewrite.plan_start_timer(job, target_job, 0), {})
        artifact = diff.DiffModel.build(job, plan).artifacts[0]
        self.assertEqual((artifact.definitions, artifact.references), (0, 0))
        self.assertEqual(artifact.connections, ())
        self.assertEqual(artifact.status, "changed")

    def test_unreadable_bytes_are_replaced_not_a_crash(self):
        corrupted = bytearray(self.doc.data)
        corrupted[self.doc.scan.artifacts[0].start + 3] = 0xFF
        text = self.model.artifacts[0].unified(bytes(corrupted), self.plan, changes_only=True)
        self.assertIsInstance(text, str)
        self.assertIn("DB_Cinnamon", text)


class DiffErrorTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        self.doc = helpers.make_doc(self.tmp, steps=(("Read", "TableInput", "DB_Cinnamon_Dev"),))
        self.target = helpers.make_target(self.tmp)

    def test_a_render_failure_is_errored_not_raised(self):
        span = self.doc.scan.artifacts[0]
        plan = rewrite.RewritePlan([
            rewrite.Splice(span.start + 10, span.start + 20, b"x", "definition"),
            rewrite.Splice(span.start + 15, span.start + 25, b"y", "definition"),
        ], {})
        model = diff.DiffModel.build(self.doc, plan)
        artifact = model.artifacts[0]
        self.assertEqual(artifact.status, "errored")
        self.assertIn("overlapping", artifact.error)
        self.assertEqual(model.counts()["errored"], 1)
        self.assertEqual(model.changed(), [])

    def test_a_splice_outside_every_artifact_is_a_programming_error(self):
        plan = rewrite.RewritePlan([rewrite.Splice(0, 5, b"x", "definition")], {})
        with self.assertRaises(AssertionError):
            diff.DiffModel.build(self.doc, plan)

    def test_definition_blocks_and_spans_must_pair_up(self):
        # A definitions() change that dropped a block would otherwise shift
        # every later splice onto the previous connection's name.
        self.doc.definitions = lambda: []
        with self.assertRaises(ValueError) as caught:
            diff.DiffModel.build(self.doc, rewrite.RewritePlan([], {}))
        self.assertIn("0 vs 1", str(caught.exception))


class RealExportTest(unittest.TestCase):
    """The measured 67 MB export: 787 artifacts, 526 identity definition splices."""

    @classmethod
    def setUpClass(cls):
        path = work_source_dir() / "dev_export_repository.xml"
        if not path.is_file():
            raise unittest.SkipTest("%s is not present" % path)
        cls.doc = document.load_source(path, "repository")
        cls.plan = rewrite.plan_document(
            cls.doc, targetdict.load_target(path), {"DB_Cinnamon": "DB_Cinnamon"})
        cls.model = diff.DiffModel.build(cls.doc, cls.plan)

    def test_export_shape_and_identity_splices(self):
        counts = self.doc.counts()
        self.assertEqual((counts["transformations"], counts["jobs"]), (603, 184))
        self.assertEqual(len(self.model.artifacts), 787)
        kinds = [s.kind for s in self.plan.splices]
        self.assertEqual((kinds.count("definition"), kinds.count("reference")), (526, 0))

    def test_identity_plan_changes_nothing_anywhere(self):
        self.assertEqual(self.model.counts(), {"total": 787, "changed": 0,
                                               "unchanged": 787, "errored": 0})
        self.assertEqual(sum(a.definitions for a in self.model.artifacts), 526)
        self.assertEqual(sum(a.references for a in self.model.artifacts), 0)
        touched = [a for a in self.model.artifacts if a.connections]
        self.assertEqual(len(touched), 526)
        self.assertEqual({a.connections for a in touched}, {("DB_Cinnamon",)})
        self.assertEqual(len(self.model.filter_connection("DB_Cinnamon")), 526)
        self.assertEqual(self.model.combined_report(self.doc.data, self.plan), "")

    def test_a_rename_changes_exactly_the_touched_artifacts(self):
        plan = rewrite.plan_document(
            self.doc, targetdict.load_target(work_source_dir() / "dev_export_repository.xml"),
            {"DB_Cinnamon": "MFGI"})
        kinds = [s.kind for s in plan.splices]
        self.assertEqual((kinds.count("definition"), kinds.count("reference")), (526, 1629))
        model = diff.DiffModel.build(self.doc, plan)
        self.assertEqual(model.counts(), {"total": 787, "changed": 526,
                                          "unchanged": 261, "errored": 0})
        report = model.combined_report(self.doc.data, plan)
        headers = [line for line in report.splitlines()
                   if line.startswith("=== ") and line.endswith(" ===")]
        self.assertEqual(len(headers), 526)
        untouched = next(a for a in model.artifacts if a.status == "unchanged")
        self.assertNotIn("=== %s ===" % untouched.key.label(), report)
        self.assertLess(len(report.encode("utf-8")), self.doc.size // 4)


class RealSingleArtifactTest(unittest.TestCase):
    def load(self, name, mode="single"):
        path = work_source_dir() / name
        if not path.is_file():
            raise unittest.SkipTest("%s is not present" % path)
        return document.load_source(path, mode)

    def test_sample_artifact_key(self):
        doc = self.load("WOOD_RED0_UPLOAD.xml")
        self.assertEqual(doc.artifact_key(0).label(),
                         "transformation:/home/admin/repo cinnamon/S-Invest/WOOD_RED0_UPLOAD")

    def test_job_identity_rewrite_is_one_definition_splice(self):
        doc = self.load("WOOD_RED0_UPLOAD_JOB.xml")
        plan = rewrite.plan_document(
            doc, targetdict.load_target(doc.path), {"DB_Cinnamon": "DB_Cinnamon"})
        self.assertEqual([s.kind for s in plan.splices], ["definition"])
        artifact = diff.DiffModel.build(doc, plan).artifacts[0]
        self.assertEqual((artifact.definitions, artifact.references), (1, 0))
        self.assertEqual(artifact.status, "unchanged")


if __name__ == "__main__":
    unittest.main()
