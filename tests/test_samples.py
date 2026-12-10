from __future__ import annotations

import time
import unittest
from pathlib import Path

from pdi_promoter import (document, flow, gates, introspection, paths, profiles,
                          rewrite, targetdict)
from pdi_promoter.diff import DiffModel
from pdi_promoter.gui import viewmodels
from tests import fixtures, helpers

# The real, git-ignored exports these tests measure. Every class skips itself
# when the file is absent, so a fresh checkout still runs the suite.
_SAMPLES = paths.work_source_dir()
_REPOSITORY = _SAMPLES / "dev_export_repository.xml"
_JOB = _SAMPLES / "WOOD_RED0_UPLOAD_JOB.xml"
_TRANSFORMATION = _SAMPLES / "WOOD_RED0_UPLOAD.xml"

# The download is parsed once per process: a test run may open it from several
# classes and the 67 MB scan is by far the most expensive step.
_CACHE: dict = {}


def _require(path: Path) -> Path:
    if not path.is_file():
        raise unittest.SkipTest("%s is not present" % path)
    return path


def _repository_document() -> document.SourceDocument:
    if "document" not in _CACHE:
        _CACHE["document"] = document.load_source(_require(_REPOSITORY), "repository")
    return _CACHE["document"]


def _repository_inventory() -> introspection.Inventory:
    if "inventory" not in _CACHE:
        _CACHE["inventory"] = introspection.build_inventory(_repository_document())
    return _CACHE["inventory"]


@unittest.skipUnless(_JOB.is_file() and _TRANSFORMATION.is_file(),
                     "sample artifacts are not present")
class SampleArtifactsTest(helpers.TempDirTest):
    """The two small single-artifact samples and their measured shape."""

    def test_job_sample(self):
        doc = document.load_source(_require(_JOB), "single")
        counts = doc.counts()
        self.assertEqual(doc.kind, "job")
        self.assertEqual((counts["jobs"], counts["transformations"], counts["entries"],
                          counts["steps"], counts["connections"]), (1, 0, 8, 0, 1))
        self.assertEqual(doc.names_defined(), ["DB_Cinnamon"])
        self.assertEqual(doc.hosts(), ("10.23.30.74",))
        self.assertEqual(doc.directory_set(), ["/home/admin/repo cinnamon/S-Invest"])
        self.assertEqual(len(doc.data), 22696)

    def test_transformation_sample(self):
        doc = document.load_source(_require(_TRANSFORMATION), "single")
        counts = doc.counts()
        self.assertEqual(doc.kind, "transformation")
        self.assertEqual((counts["jobs"], counts["transformations"], counts["steps"],
                          counts["entries"], counts["connections"]), (0, 1, 28, 0, 1))
        self.assertEqual(doc.names_defined(), ["DB_Cinnamon"])
        self.assertEqual(doc.hosts(), ("10.23.30.74",))
        self.assertEqual(doc.directory_set(), ["/home/admin/repo cinnamon/S-Invest"])
        self.assertEqual(len(doc.references()), 7)

    def test_samples_are_plain_ascii(self):
        for path in (_JOB, _TRANSFORMATION):
            with self.subTest(sample=path.name):
                data = _require(path).read_bytes()
                data.decode("ascii")       # raises if the export is not ASCII
                self.assertNotIn(b"<![CDATA[", data)
                self.assertNotIn(b"<!--", data)
                self.assertNotIn(b"<!DOCTYPE", data)


@unittest.skipUnless(_REPOSITORY.is_file(), "sample repository export is not present")
class RepositorySampleTest(helpers.TempDirTest):
    """The 67 MB repository export: counts, gates, plan and inventory."""

    def test_counts_names_hosts_and_connection_elements(self):
        doc = _repository_document()
        self.assertEqual(doc.counts(), {"jobs": 184, "transformations": 603,
                                        "steps": 7153, "entries": 1154,
                                        "connections": 847})
        self.assertEqual(len(doc.scan.artifacts), 787)
        self.assertEqual(len(doc.names_defined()), 19)
        self.assertEqual(len(doc.hosts()), 12)
        self.assertIn("10.23.30.74", doc.hosts())
        self.assertEqual(len(doc.definitions()), 847)
        self.assertEqual(len(doc.references()), 1982)
        # 2 829 named leaves + 4 171 self-closing step fields = 7 000 in total.
        self.assertEqual(doc.data.count(b"<connection>")
                         + doc.data.count(b"<connection/>"), 7000)

    def test_artifact_gates_are_the_measured_ones(self):
        doc = _repository_document()
        findings = gates.check_artifacts(doc)
        self.assertEqual(len(findings), 8)
        self.assertEqual(sum(1 for f in findings if f.code == "duplicate_name"), 8)
        self.assertEqual([f for f in findings if f.code == "missing_directory"], [])
        self.assertEqual(gates.check_sql_schemas(doc), [])

    def test_identity_plan_and_diff_counts(self):
        doc = _repository_document()
        target_path = helpers.make_target_file(
            self.tmp, connections=(("DB_Cinnamon", "10.23.20.230"),))
        target = targetdict.load_target(target_path)
        plan = rewrite.plan_document(doc, target, {"DB_Cinnamon": "DB_Cinnamon"})
        self.assertEqual(sum(1 for s in plan.splices if s.kind == "definition"), 526)
        self.assertEqual(sum(1 for s in plan.splices if s.kind == "reference"), 0)
        self.assertEqual(len(plan.splices), 526)
        self.assertEqual(DiffModel.build(doc, plan).counts(),
                         {"total": 787, "changed": 526, "unchanged": 261, "errored": 0})

    def test_inventory_numbers_and_wood_row(self):
        inventory = _repository_inventory()
        self.assertEqual(len(inventory.rows), 787)
        self.assertEqual(inventory.steps_scanned, 8307)
        self.assertEqual((inventory.distinct_tables, inventory.distinct_inputs,
                          inventory.distinct_outputs, inventory.dynamic_count),
                         (431, 349, 248, 2))
        row = next(r for r in inventory.rows if r.termination_name == "WOOD_RED0_UPLOAD")
        self.assertEqual(row.inputs, ("conv_wood_red0_reject", "conv_log_job"))
        self.assertIn("conv_wood_red0", row.outputs)
        self.assertEqual(row.schedule_name, "WOOD_RED0_UPLOAD_JOB")
        self.assertEqual(row.directory, "/home/admin/repo cinnamon/S-Invest")

    def test_clean_run_is_clean_and_fast(self):
        doc = _repository_document()
        target_path = fixtures.write(self.tmp, "target.xml", fixtures.repo_xml(
            transformations=[fixtures.trans_xml(
                name="TT", connections=[(name, "10.23.20.230")
                                        for name in doc.names_defined()])]))
        started = time.perf_counter()
        run = flow.prepare_run(flow.load_inputs(
            "repository", _REPOSITORY, target_path, profiles.Profile(name="dev2uat")))
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 30.0)
        self.assertEqual(run.diff.counts()["total"], 787)
        self.assertEqual(len(run.inventory.rows), 787)
        errors = [finding for finding in run.findings if finding.severity == "error"]
        self.assertEqual(errors, [])
        self.assertEqual(flow.promote_blockers(run, True, True), [])
        self.assertNotIn("unmapped", [finding.code for finding in run.findings])

    def test_partial_mapping_reports_the_measured_findings(self):
        # Two target names exist (DB_Cinnamon exactly, CINNAMON_KIT by implicit
        # identity), so 19 - 2 = 17 source names have no target.
        target_path = helpers.make_target_file(
            self.tmp, connections=(("DB_Cinnamon", "10.23.20.230"),
                                    ("CINNAMON_KIT", "10.23.20.230")))
        run = flow.prepare_run(flow.load_inputs(
            "repository", _REPOSITORY, target_path,
            profiles.Profile(name="dev2uat",
                             connection_map={"DB_Cinnamon": "DB_Cinnamon"})))
        errors = [f for f in run.findings if f.severity == "error"]
        warnings = [f for f in run.findings if f.severity == "warning"]
        self.assertEqual((len(errors), len(warnings)), (17, 192))
        self.assertEqual(sum(1 for f in warnings
                             if f.code == "start_timer_not_adopted"), 184)
        self.assertEqual(sum(1 for f in warnings if f.code == "duplicate_name"), 8)
        lines = viewmodels.validation_lines(run.findings)
        self.assertEqual(len(lines), 3)
        self.assertTrue(lines[0].startswith("[ERROR] unmapped ×17:"))
        self.assertTrue(lines[1].startswith("[WARNING] start_timer_not_adopted ×184:"))
        self.assertTrue(lines[2].startswith("[WARNING] duplicate_name ×8:"))

    def test_rewrite_leaves_no_dev_host(self):
        doc = _repository_document()
        target_path = fixtures.write(self.tmp, "target.xml", fixtures.repo_xml(
            transformations=[fixtures.trans_xml(
                name="TT", connections=[(name, "10.23.20.230")
                                        for name in doc.names_defined()])]))
        run = flow.prepare_run(flow.load_inputs(
            "repository", _REPOSITORY, target_path,
            profiles.Profile(name="dev2uat", connection_map={"DB_Cinnamon": "DB_Cinnamon"})))
        out = self.tmp / "out.xml"
        with open(out, "wb") as stream:
            run.plan.write_stream(run.inputs.source.data, stream)
        self.assertNotIn(b"10.23.30.74", out.read_bytes())
        self.assertEqual(
            rewrite.verify_spans(run.inputs.source.data, out, run.plan.splices), [])


if __name__ == "__main__":
    unittest.main()
