from __future__ import annotations

import hashlib
import json
import os
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from pdi_promoter import (document, flow, model, products, profiles,
                          repository, rewrite)
from pdi_promoter.paths import work_source_dir
from tests import fixtures, helpers


class FlowTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        self.profile = profiles.Profile(
            name="dev2uat", connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
        # A private copy: the stale-input test touches the mtime, which must
        # never reach the tracked sample.
        self.src_path = fixtures.write(
            self.tmp, "WOOD_RED0_UPLOAD.xml",
            (work_source_dir() / "WOOD_RED0_UPLOAD.xml").read_bytes())
        self.tgt_path = helpers.make_target_file(self.tmp)

    def single(self, source_path=None, profile=None):
        return flow.load_inputs(
            "single", source_path or self.src_path, self.tgt_path,
            profile or self.profile)

    # -- the brief's pinned scenarios ------------------------------------

    def test_single_end_to_end(self):
        inputs = self.single()
        run = flow.prepare_run(inputs)
        self.assertEqual(
            flow.promote_blockers(run, confirmed=False, diff_viewed=False)[0],
            "confirm the inputs")
        out = flow.write_products(run, self.tmp / "build", "ready_for_target.ktr", "op")
        self.assertEqual(len(out), 2)                  # artifact + report
        self.assertEqual(
            [path.name for path in out],
            ["ready_for_target.ktr", "promotion_report.json"])
        written = (self.tmp / "build" / "ready_for_target.ktr").read_bytes()
        self.assertNotIn(b"10.23.30.74", written)
        self.assertIn(b"10.23.20.230", written)
        report = json.loads((self.tmp / "build" / "promotion_report.json").read_text())
        self.assertEqual(report["mode"], "single")
        self.assertEqual(report["profile"]["name"], "dev2uat")
        self.assertEqual(report["output"]["filename"], "ready_for_target.ktr")
        self.assertNotIn("Encrypted", json.dumps(report))
        self.assertNotIn("password", json.dumps(report).lower())

    def test_repository_products(self):
        source = fixtures.repo_xml(
            transformations=[fixtures.trans_xml(
                name="T1", directory="/d", connections=(("DB", "10.23.30.74"),))],
            jobs=[fixtures.job_xml(
                name="J1", directory="/j", connections=(("DB", "10.23.30.74"),))])
        repo_path = fixtures.write(self.tmp, "repo.xml", source)
        tgt_path = helpers.make_target_file(
            self.tmp, connections=(("DB", "10.23.20.230"),))
        inputs = flow.load_inputs(
            "repository", repo_path, tgt_path,
            profiles.Profile(name="dev2uat", connection_map={"DB": "DB"}))
        run = flow.prepare_run(inputs)
        self.assertIsNotNone(run.inventory)
        self.assertEqual(run.inventory.steps_scanned, len(inputs.source.scan.steps))
        written = flow.write_products(
            run, self.tmp / "build", "ready_for_target_repository.xml", "op")
        self.assertEqual(len(written), 4)
        self.assertEqual([path.name for path in written], [
            "ready_for_target_repository.xml", "artifact_inventory.xlsx",
            "changes.xlsx", "promotion_report.json"])
        self.assertNotIn(b"10.23.30.74", written[0].read_bytes())
        with zipfile.ZipFile(self.tmp / "build" / "artifact_inventory.xlsx") as bundle:
            workbook = bundle.read("xl/workbook.xml").decode("utf-8")
        self.assertEqual(workbook.count("<sheet "), 4)
        with zipfile.ZipFile(self.tmp / "build" / "changes.xlsx") as bundle:
            changes = bundle.read("xl/worksheets/sheet1.xml").decode("utf-8")
        self.assertIn("T1", changes)
        report = json.loads((self.tmp / "build" / "promotion_report.json").read_text())
        self.assertEqual(report["mode"], "repository")
        self.assertEqual(report["inventory_summary"]["artifacts"], 2)
        self.assertEqual([product.split("/")[-1] for product in report["products"]], [
            "ready_for_target_repository.xml", "artifact_inventory.xlsx",
            "changes.xlsx", "promotion_report.json"])

    def test_unmapped_blocks_promotion(self):
        source = fixtures.trans_xml(
            name="T1", directory="/d",
            connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))
        inputs = flow.load_inputs(
            "single", fixtures.write(self.tmp, "s.xml", source),
            helpers.make_target_file(self.tmp, connections=(("DB_Cinnamon", "10.23.20.230"),)),
            profiles.Profile(name="p"))
        run = flow.prepare_run(inputs)
        blockers = flow.promote_blockers(run, True, True)
        self.assertTrue(any("DB_Cinnamon_Dev" in blocker for blocker in blockers))
        self.assertIn("unmapped:", blockers[0])

    def test_start_timer_merges_into_the_plan(self):
        source = fixtures.job_xml(name="J1", directory="/d").replace(
            b"<intervalSeconds>60", b"<intervalSeconds>15")
        target = fixtures.job_xml(name="J1", directory="/d")
        inputs = flow.load_inputs(
            "single", fixtures.write(self.tmp, "s.kjb", source),
            fixtures.write(self.tmp, "t.kjb", target), profiles.Profile(name="p"))
        run = flow.prepare_run(inputs)
        self.assertEqual([s.kind for s in run.plan.splices], ["start_timer"])
        self.assertIn(b"<intervalSeconds>60", run.plan.render(inputs.source.data))
        self.assertEqual(
            [finding.code for finding in run.findings].count("start_timer_not_adopted"),
            0)

    def test_no_target_job_warns_instead_of_guessing(self):
        inputs = flow.load_inputs(
            "single",
            fixtures.write(self.tmp, "s.kjb", fixtures.job_xml(name="J1")),
            fixtures.write(self.tmp, "t.ktr", fixtures.trans_xml(
                connections=(("DB_Cinnamon", "10.23.20.230"),))),
            profiles.Profile(name="p", connection_map={"DB_Cinnamon": "DB_Cinnamon"}))
        run = flow.prepare_run(inputs)
        self.assertIn("start_timer_not_adopted",
                      [finding.code for finding in run.findings])
        self.assertEqual(flow.promote_blockers(run, True, True), [])

    def test_repository_records_the_timer_warning_per_job(self):
        source = fixtures.repo_xml(jobs=[
            fixtures.job_xml(name="J1", directory="/j",
                             connections=(("DB", "10.23.30.74"),)),
            fixtures.job_xml(name="J2", directory="/j")])
        repo_path = fixtures.write(self.tmp, "repo.xml", source)
        tgt_path = helpers.make_target_file(
            self.tmp, connections=(("DB", "10.23.20.230"),))
        run = flow.prepare_run(flow.load_inputs(
            "repository", repo_path, tgt_path,
            profiles.Profile(name="p", connection_map={"DB": "DB"})))
        artifacts = [finding.artifact for finding in run.findings
                     if finding.code == "start_timer_not_adopted"]
        self.assertEqual(artifacts, ["job:/j/J1", "job:/j/J2"])

    def test_stale_source_aborts_before_writing(self):
        inputs = self.single()
        run = flow.prepare_run(inputs)
        os.utime(self.src_path, (1, 1))
        with self.assertRaises(document.InputError) as caught:
            flow.write_products(run, self.tmp / "build", "ready_for_target.ktr", "op")
        self.assertIn("source changed on disk", str(caught.exception))
        self.assertFalse((self.tmp / "build").exists() and any((self.tmp / "build").iterdir()))

    def test_stale_target_aborts_before_writing(self):
        inputs = self.single()
        run = flow.prepare_run(inputs)
        os.utime(self.tgt_path, (1, 1))
        with self.assertRaises(document.InputError) as caught:
            flow.write_products(run, self.tmp / "build", "ready_for_target.ktr", "op")
        self.assertIn("target changed on disk", str(caught.exception))
        self.assertFalse((self.tmp / "build").exists() and any((self.tmp / "build").iterdir()))

    def test_keep_both_report_names_the_file_this_run_wrote(self):
        first = flow.prepare_run(self.single())
        flow.write_products(first, self.tmp / "build", "out.kjb", "op")
        previous = hashlib.sha256((self.tmp / "build" / "out.kjb").read_bytes()).hexdigest()
        other_target = helpers.make_target_file(
            self.tmp, connections=(("DB_Cinnamon", "10.23.20.231"),), name="TT2")
        second = flow.prepare_run(flow.load_inputs(
            "single", self.src_path, other_target, self.profile))
        written = flow.write_products(
            second, self.tmp / "build", "out.kjb", "op",
            on_conflict=lambda name: "keep")
        self.assertNotEqual(written[0].name, "out.kjb")
        manifest = json.loads(written[1].read_text())
        self.assertEqual(manifest["output"]["filename"], written[0].name)
        self.assertEqual(manifest["output"]["sha256"],
                         hashlib.sha256(written[0].read_bytes()).hexdigest())
        self.assertEqual(manifest["output"]["size"], written[0].stat().st_size)
        self.assertNotEqual(manifest["output"]["sha256"], previous)
        self.assertEqual(manifest["products"], [path.name for path in written])
        for name in manifest["products"]:
            self.assertTrue((self.tmp / "build" / name).is_file(), name)

    def test_keep_both_repository_names_all_four_products(self):
        source = fixtures.repo_xml(
            transformations=[fixtures.trans_xml(
                name="T1", directory="/d", connections=(("DB", "10.23.30.74"),))])
        repo_path = fixtures.write(self.tmp, "repo.xml", source)
        tgt_path = helpers.make_target_file(
            self.tmp, connections=(("DB", "10.23.20.230"),))
        inputs = flow.load_inputs(
            "repository", repo_path, tgt_path,
            profiles.Profile(name="p", connection_map={"DB": "DB"}))
        flow.write_products(flow.prepare_run(inputs), self.tmp / "build",
                            "ready_for_target_repository.xml", "op")
        written = flow.write_products(
            flow.prepare_run(inputs), self.tmp / "build",
            "ready_for_target_repository.xml", "op",
            on_conflict=lambda name: "keep")
        self.assertEqual(len(written), 4)
        self.assertNotIn("ready_for_target_repository.xml", [p.name for p in written])
        manifest = json.loads(written[-1].read_text())
        self.assertEqual(manifest["output"]["filename"], written[0].name)
        self.assertEqual(manifest["output"]["sha256"],
                         hashlib.sha256(written[0].read_bytes()).hexdigest())
        self.assertEqual(manifest["products"], [path.name for path in written])
        for name in manifest["products"]:
            self.assertTrue((self.tmp / "build" / name).is_file(), name)

    def test_output_name_colliding_with_a_generated_product_is_refused(self):
        build = self.tmp / "build"
        source = fixtures.repo_xml(
            transformations=[fixtures.trans_xml(
                name="T1", directory="/d", connections=(("DB", "10.23.30.74"),))])
        repo_inputs = flow.load_inputs(
            "repository", fixtures.write(self.tmp, "repo.xml", source),
            helpers.make_target_file(
                self.tmp, connections=(("DB", "10.23.20.230"),), name="TR"),
            profiles.Profile(name="p", connection_map={"DB": "DB"}))
        runs = [("single", flow.prepare_run(self.single()), "promotion_report.json"),
                ("repository", flow.prepare_run(repo_inputs), "artifact_inventory.xlsx"),
                ("repository", flow.prepare_run(repo_inputs), "changes.xlsx"),
                ("repository", flow.prepare_run(repo_inputs), "promotion_report.json")]
        for mode, run, name in runs:
            with self.subTest(mode=mode, name=name):
                with self.assertRaises(document.InputError) as caught:
                    flow.write_products(run, build, name, "op")
                self.assertIn(name, str(caught.exception))
                self.assertIn("also written by the promotion itself", str(caught.exception))
                self.assertFalse(build.exists())

    def test_case_variant_output_name_is_refused(self):
        build = self.tmp / "build"
        source = fixtures.repo_xml(
            transformations=[fixtures.trans_xml(
                name="T1", directory="/d", connections=(("DB", "10.23.30.74"),))])
        repo_inputs = flow.load_inputs(
            "repository", fixtures.write(self.tmp, "repo.xml", source),
            helpers.make_target_file(
                self.tmp, connections=(("DB", "10.23.20.230"),), name="TR"),
            profiles.Profile(name="p", connection_map={"DB": "DB"}))
        runs = [("single", flow.prepare_run(self.single()), "PROMOTION_REPORT.JSON"),
                ("repository", flow.prepare_run(repo_inputs), "Changes.XLSX")]
        for mode, run, name in runs:
            with self.subTest(mode=mode, name=name):
                with self.assertRaises(document.InputError) as caught:
                    flow.write_products(run, build, name, "op")
                self.assertIn(name, str(caught.exception))
                self.assertIn("also written by the promotion itself", str(caught.exception))
                self.assertFalse(build.exists())

    def test_make_run_factory(self):
        single = helpers.make_run(self.tmp)
        self.assertEqual(single.inputs.mode, "single")
        self.assertEqual(flow.promote_blockers(single, True, True), [])
        repo_dir = self.tmp / "repo"
        repo_dir.mkdir()
        repository = helpers.make_run(repo_dir, mode="repository")
        self.assertEqual(repository.inputs.mode, "repository")
        self.assertIsNotNone(repository.inventory)
        self.assertEqual(flow.promote_blockers(repository, True, True), [])

    def test_product_folder_cannot_overwrite_the_input(self):
        inputs = self.single()
        run = flow.prepare_run(inputs)
        before = self.src_path.read_bytes()
        with self.assertRaises(document.InputError) as caught:
            flow.write_products(run, self.src_path.parent, self.src_path.name, "op")
        self.assertIn("overwrite the input", str(caught.exception))
        self.assertEqual(self.src_path.read_bytes(), before)
        self.assertFalse((self.tmp / "build").exists())

    def test_product_folder_inside_an_input_area_is_refused(self):
        run = flow.prepare_run(self.single())
        area = self.tmp / "work" / "source"
        with mock.patch.object(flow.paths, "work_source_dir", return_value=area):
            for folder in (area, area / "nested", area.parent / "SOURCE"):
                with self.subTest(folder=folder):
                    with self.assertRaises(document.InputError) as caught:
                        flow.write_products(run, folder, "ready_for_target.ktr", "op")
                    self.assertIn("input area", str(caught.exception))
        self.assertFalse(area.exists())

    def test_advisory_path_gates_reach_the_run(self):
        source = fixtures.repo_xml(transformations=[fixtures.trans_xml(
            name="T1", directory="/repo/Moved",
            connections=(("DB", "10.23.30.74"),))])
        repo_path = fixtures.write(self.tmp, "repo.xml", source)
        target = helpers.make_target_file(
            self.tmp, connections=(("DB", "10.23.20.230"),))
        profile = profiles.Profile(
            name="p", connection_map={"DB": "DB"},
            extra={"scheduled_paths": ["/repo/Schedule"],
                   "repository_root": "/repo/Schedule"})
        run = flow.prepare_run(flow.load_inputs(
            "repository", repo_path, target, profile))
        by_code = {finding.code: finding for finding in run.findings}
        self.assertIn("schedule_path", by_code)
        self.assertIn("outside_root", by_code)
        self.assertEqual(by_code["schedule_path"].severity, "warning")
        self.assertEqual(by_code["outside_root"].severity, "warning")
        self.assertEqual(flow.promote_blockers(run, True, True), [])

    def test_diff_tab_requirement_is_repository_only(self):
        single = flow.prepare_run(self.single())
        self.assertEqual(flow.promote_blockers(single, True, False), [])
        source = fixtures.repo_xml(
            transformations=[fixtures.trans_xml(
                name="T1", directory="/d", connections=(("DB", "10.23.30.74"),))])
        repo_path = fixtures.write(self.tmp, "repo.xml", source)
        tgt_path = helpers.make_target_file(
            self.tmp, connections=(("DB", "10.23.20.230"),))
        repo = flow.prepare_run(flow.load_inputs(
            "repository", repo_path, tgt_path,
            profiles.Profile(name="p", connection_map={"DB": "DB"})))
        self.assertIn("open the Diff tab before promoting",
                      flow.promote_blockers(repo, True, False))

    # -- carried review findings -----------------------------------------

    def test_size_guard_runs_before_load_source(self):
        with mock.patch.object(repository, "MAX_INPUT_BYTES", 10):
            with mock.patch.object(flow, "load_source") as loader:
                with mock.patch.object(flow, "load_target") as target_loader:
                    with self.assertRaises(document.InputError) as caught:
                        self.single()
                    loader.assert_not_called()
                    target_loader.assert_not_called()
        self.assertIn("the safe limit is 10 bytes", str(caught.exception))

    def test_leak_gate_only_scans_connection_fragments(self):
        source = fixtures.job_xml(
            name="J1", directory="/d",
            connections=(("DB_Cinnamon_Dev", "10.23.20.230"),)).replace(
                b"<entries>",
                b"<entries>\n    <slaveserver>10.23.20.230</slaveserver>")
        inputs = flow.load_inputs(
            "single", fixtures.write(self.tmp, "s.kjb", source),
            helpers.make_target_file(self.tmp, connections=(("DB_Cinnamon", "10.23.10.10"),)),
            profiles.Profile(name="uat2prod",
                             connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"},
                             forbid_patterns=["10.23.20.230"]))
        run = flow.prepare_run(inputs)
        leaks = [finding for finding in run.findings if finding.code == "dev_leak"]
        # The definition is replaced, so only the untouched <slaveserver> still
        # names the UAT host; it is not a connection and must never be scanned.
        self.assertEqual(leaks, [])
        self.assertIn(b"<slaveserver>10.23.20.230</slaveserver>",
                      run.plan.render(inputs.source.data))

    def test_leak_gate_flags_a_kept_connection_definition(self):
        source = fixtures.trans_xml(
            name="T1", directory="/d",
            connections=(("DB_Cinnamon_Dev", "10.23.20.230"),))
        inputs = flow.load_inputs(
            "single", fixtures.write(self.tmp, "s.xml", source),
            helpers.make_target_file(self.tmp),
            profiles.Profile(name="uat2prod", forbid_patterns=["10.23.20.230"]))
        run = flow.prepare_run(inputs)
        leaks = [finding for finding in run.findings if finding.code == "dev_leak"]
        self.assertEqual([finding.artifact for finding in leaks],
                         ["transformation:/d/T1"])

    def test_report_uses_the_effective_mapping_not_the_profile(self):
        inputs = self.single(profile=profiles.Profile(name="p"))
        inputs.mapping.set("DB_Cinnamon", "DB_Cinnamon")
        run = flow.prepare_run(inputs)
        written = flow.write_products(
            run, self.tmp / "build", "ready_for_target.ktr", "op")
        manifest = json.loads(
            (self.tmp / "build" / "promotion_report.json").read_text())
        self.assertEqual([path.name for path in written],
                         ["ready_for_target.ktr", "promotion_report.json"])
        self.assertEqual(manifest["mapping"]["rules"], {})
        self.assertEqual(manifest["mapping"]["effective"], run.effective)
        self.assertEqual(manifest["mapping"]["effective"]["DB_Cinnamon"], "DB_Cinnamon")

    def test_missing_target_never_leaks_a_key_error(self):
        inputs = self.single(profile=profiles.Profile(name="p"))
        inputs.mapping.set("DB_Cinnamon", "NOT_IN_TARGET")
        with mock.patch.object(rewrite, "plan_document") as planner:
            with self.assertRaises(document.InputError) as caught:
                flow.prepare_run(inputs)
        planner.assert_not_called()
        self.assertIn("NOT_IN_TARGET", str(caught.exception))
        self.assertIn("does not", str(caught.exception))

    def test_ambiguous_identity_is_surfaced_as_a_warning(self):
        source = fixtures.trans_xml(
            name="T1", directory="/d",
            connections=(("MEDALLION", "10.23.30.74"),))
        target = fixtures.trans_xml(connections=(
            ("MEDALLION", "10.23.20.230"), ("MEDALLION_UAT", "10.23.20.230")))
        inputs = flow.load_inputs(
            "single", fixtures.write(self.tmp, "s.xml", source),
            fixtures.write(self.tmp, "t.xml", target), profiles.Profile(name="p"))
        ambiguous = [finding for finding in inputs.findings
                     if finding.code == "ambiguous_identity"]
        self.assertEqual(len(ambiguous), 1)
        self.assertEqual(ambiguous[0].severity, "warning")
        self.assertEqual(ambiguous[0].connection, "MEDALLION")
        run = flow.prepare_run(inputs)
        self.assertEqual(flow.promote_blockers(run, True, True), [])

    def test_inline_mapping_edit_revalidates_instead_of_staying_blocked(self):
        source = fixtures.trans_xml(
            name="T1", directory="/d",
            connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))
        inputs = flow.load_inputs(
            "single", fixtures.write(self.tmp, "s.xml", source),
            helpers.make_target_file(self.tmp),
            profiles.Profile(name="p"))
        self.assertIn("unmapped", [finding.code for finding in inputs.findings])
        self.assertNotEqual(flow.promote_blockers(
            flow.prepare_run(inputs), True, True), [])
        inputs.mapping.set("DB_Cinnamon_Dev", "DB_Cinnamon")
        run = flow.prepare_run(inputs)
        self.assertNotIn("unmapped", [finding.code for finding in run.findings])
        self.assertEqual(flow.promote_blockers(run, True, True), [])

    def test_blockers_order_dedupe_and_warnings(self):
        run = flow.prepare_run(self.single())
        run.findings = (
            [model.Finding("unmapped", "warning", "not blocking")]
            + [model.Finding("missing_target", "error", "first"),
               model.Finding("missing_target", "error", "first"),
               model.Finding("unmapped", "error", "second")]
            + run.findings)
        self.assertEqual(
            flow.promote_blockers(run, confirmed=False, diff_viewed=True),
            ["missing_target: first", "unmapped: second", "confirm the inputs"])

    def test_a_failed_write_leaves_the_previous_build_untouched(self):
        build = self.tmp / "build"
        build.mkdir()
        (build / "sentinel.txt").write_bytes(b"keep me")
        run = flow.prepare_run(self.single())
        with mock.patch.object(products.ProductWriter, "commit", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                flow.write_products(run, build, "ready_for_target.ktr", "op")
        self.assertEqual(sorted(path.name for path in build.iterdir()), ["sentinel.txt"])
        self.assertEqual((build / "sentinel.txt").read_bytes(), b"keep me")

    def test_inputs_repr_hides_the_credentials(self):
        inputs = self.single()
        self.assertNotIn("Encrypted", repr(inputs))
        self.assertNotIn("document=", repr(flow.prepare_run(inputs)))

    def test_default_output_name(self):
        doc = self.single().source
        self.assertEqual(flow.default_output_name("single", doc), "ready_for_target.ktr")
        repo_doc = document.SourceDocument(
            Path("repo.xml"), b"", "", 0, 0.0, "repository", None)
        self.assertEqual(flow.default_output_name("repository", repo_doc),
                         "ready_for_target_repository.xml")
        ktr = document.SourceDocument(
            Path("T.KTR"), b"", "", 0, 0.0, "transformation", None)
        self.assertEqual(flow.default_output_name("single", ktr), "ready_for_target.ktr")
        untitled = document.SourceDocument(
            Path("J"), b"", "", 0, 0.0, "job", None)
        self.assertEqual(flow.default_output_name("single", untitled), "ready_for_target.kjb")


class RealFlowTest(unittest.TestCase):
    def setUp(self):
        if not (work_source_dir() / "dev_export_repository.xml").is_file():
            raise unittest.SkipTest("sample repository export is not present")

    def test_repository_real_volume_prepares_and_writes(self):
        import shutil
        import tempfile
        tmp = Path(tempfile.mkdtemp(prefix="pdi-promoter-flow-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        source = document.load_source(
            work_source_dir() / "dev_export_repository.xml", "repository")
        target = fixtures.repo_xml(transformations=[fixtures.trans_xml(
            name="TT", connections=[(name, "10.23.20.230")
                                     for name in source.names_defined()])])
        tgt_path = fixtures.write(tmp, "target.xml", target)
        started = time.perf_counter()
        run = flow.prepare_run(flow.load_inputs(
            "repository", work_source_dir() / "dev_export_repository.xml", tgt_path,
            profiles.Profile(name="dev2uat")))
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 30.0)
        self.assertEqual(run.diff.counts()["total"], 787)
        self.assertEqual(len(run.inventory.rows), 787)
        # A perfect promotion adopts every connection: no leak may be reported
        # from the 787 <slaveserver> UAT hosts that this run never rewrites.
        self.assertEqual(flow.promote_blockers(run, True, True), [])
        written = flow.write_products(
            run, tmp / "build", "ready_for_target_repository.xml", "op")
        self.assertEqual(len(written), 4)
        data = written[0].read_bytes()
        self.assertNotIn(b"10.23.30.74", data)
        self.assertEqual(
            rewrite.verify_spans(run.inputs.source.data, written[0], run.plan.splices), [])


if __name__ == "__main__":
    unittest.main()
