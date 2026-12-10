from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from pdi_promoter import (document, flow, formatting, introspection, matching,
                          paths, profiles, repository, rewrite, xlsx)
from tests import fixtures, helpers

# The exact FR-11 field list, in display order (PRD FR-11 / acceptance #6).
FR11_ORDER = (
    "Full path", "Size", "Modified", "SHA-256", "Kind", "Directory",
    "Created by", "Created date", "Modified by", "Modified date",
    "Jobs", "Transformations", "Steps/Entries", "Connections", "Hosts",
)

_MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _repository_sample() -> Path:
    path = paths.work_source_dir() / "dev_export_repository.xml"
    if not path.is_file():
        raise unittest.SkipTest("%s is not present" % path)
    return path


class AcceptanceTest(helpers.TempDirTest):
    """One method per automatable PRD acceptance criterion.

    AC 3 (Spoon Connection > Test) and AC 19 (PUC schedules) need a live
    environment and are proven by docs/MANUAL_ACCEPTANCE.md, not here.
    """

    # -- helpers ----------------------------------------------------------

    def _repository_run(self, folder=None):
        folder = Path(folder or self.tmp)
        folder.mkdir(parents=True, exist_ok=True)
        source = fixtures.repo_xml(transformations=[
            fixtures.trans_xml(name="T1", directory="/d",
                               connections=(("DB_Cinnamon_Dev", "10.23.30.74"),)),
            fixtures.trans_xml(name="T2", directory="/e",
                               connections=(("DB_Cinnamon_Dev", "10.23.30.74"),)),
            fixtures.trans_xml(name="T3", directory="/f")])
        source_path = fixtures.write(folder, "source.xml", source)
        target_path = helpers.make_target_file(
            folder, connections=(("DB_Cinnamon", "10.23.20.230"),), mode="repository")
        return flow.prepare_run(flow.load_inputs(
            "repository", source_path, target_path,
            profiles.Profile(name="dev2uat",
                             connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})))

    # -- criteria ---------------------------------------------------------

    def test_ac_01_single_clean_rewrite(self):
        source = helpers.make_doc(
            self.tmp, connections=(("DB_Cinnamon_Dev", "10.23.30.74"),),
            cdata=True, sql="SELECT * FROM t WHERE a < 1 AND b > 2")
        run = flow.prepare_run(flow.load_inputs(
            "single", source.path, helpers.make_target_file(self.tmp),
            profiles.Profile(name="dev2uat",
                             connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})))
        out = self.tmp / "out.ktr"
        with open(out, "wb") as stream:
            run.plan.write_stream(run.inputs.source.data, stream)
        written = out.read_bytes()
        self.assertNotIn(b"10.23.30.74", written)
        self.assertNotIn(b"DB_Cinnamon_Dev", written)
        self.assertIn(b"10.23.20.230", written)
        cdata = b"<![CDATA[SELECT * FROM t WHERE a < 1 AND b > 2]]>"
        self.assertIn(cdata, source.data)
        self.assertIn(cdata, written)
        self.assertEqual(rewrite.verify_spans(source.data, out, run.plan.splices), [])

    def test_ac_02_repository_clean_rewrite_and_counts(self):
        source = fixtures.repo_xml(
            transformations=[
                fixtures.trans_xml(name="T1", directory="/d",
                                   connections=(("DB_Cinnamon_Dev", "10.23.30.74"),)),
                fixtures.trans_xml(name="T2", directory="/d",
                                   connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))],
            jobs=[fixtures.job_xml(name="J1", directory="/j",
                                   connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))])
        source_path = fixtures.write(self.tmp, "source.xml", source)
        target_path = helpers.make_target_file(
            self.tmp, connections=(("DB_Cinnamon", "10.23.20.230"),), mode="repository")
        doc = document.load_source(source_path, "repository")
        run = flow.prepare_run(flow.load_inputs(
            "repository", source_path, target_path,
            profiles.Profile(name="dev2uat",
                             connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})))
        written = flow.write_products(
            run, self.tmp / "build", "ready_for_target_repository.xml", "op")
        self.assertEqual(written[0].name, "ready_for_target_repository.xml")
        self.assertNotIn(b"10.23.30.74", written[0].read_bytes())
        self.assertNotIn(b"DB_Cinnamon_Dev", written[0].read_bytes())
        manifest = json.loads(written[-1].read_text())
        self.assertEqual(manifest["mode"], "repository")
        self.assertEqual(manifest["inputs"]["source"]["counts"], doc.counts())
        self.assertEqual((manifest["inputs"]["source"]["counts"]["jobs"],
                          manifest["inputs"]["source"]["counts"]["transformations"]),
                         (1, 2))

    def test_ac_04_ktr_source_produces_ktr_output(self):
        source_path = fixtures.write(
            self.tmp, "T.KTR", fixtures.trans_xml(
                name="T1", connections=(("DB_Cinnamon_Dev", "10.23.30.74"),)))
        doc = document.load_source(source_path, "single")
        self.assertEqual(flow.default_output_name("single", doc),
                         "ready_for_target.ktr")
        run = flow.prepare_run(flow.load_inputs(
            "single", source_path, helpers.make_target_file(self.tmp),
            profiles.Profile(name="dev2uat",
                             connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})))
        written = flow.write_products(
            run, self.tmp / "build", flow.default_output_name("single", doc), "op")
        self.assertEqual(written[0].suffix, ".ktr")
        self.assertTrue(written[0].read_bytes())

    def test_ac_05_unmapped_blocks_promote_and_names_connection(self):
        for mode in ("single", "repository"):
            with self.subTest(mode=mode):
                folder = self.tmp / mode
                folder.mkdir()
                source = helpers.make_doc(
                    folder, mode=mode,
                    connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))
                target_path = helpers.make_target_file(
                    folder, connections=(("DB_Cinnamon", "10.23.20.230"),),
                    mode=mode)
                run = flow.prepare_run(flow.load_inputs(
                    mode, source.path, target_path, profiles.Profile(name="dev2uat")))
                blockers = flow.promote_blockers(run, True, True)
                self.assertTrue(blockers)
                self.assertIn("unmapped", blockers[0])
                self.assertIn("DB_Cinnamon_Dev", blockers[0])

    def test_ac_06_provenance_cards_have_all_fr11_fields(self):
        sample = paths.work_source_dir() / "WOOD_RED0_UPLOAD_JOB.xml"
        if not sample.is_file():
            self.skipTest("%s is not present" % sample)
        source = document.load_source(sample, "single")
        source_values = dict(formatting.card_rows(source))
        self.assertEqual(list(source_values), list(FR11_ORDER))
        self.assertEqual(
            (source_values["Kind"], source_values["Directory"],
             source_values["Connections"], source_values["Hosts"],
             source_values["Jobs"], source_values["Transformations"],
             source_values["Steps/Entries"]),
            ("job", "/home/admin/repo cinnamon/S-Invest", "1: DB_Cinnamon",
             "10.23.30.74", "1", "0", "0 / 8"))
        self.assertEqual(len(source_values["SHA-256"]), 64)

        # The zero-connection job-to-job fallback is the one TargetDictionary
        # that must still carry its parsed document, or its card shows
        # "(not tracked)" for nine fields.
        target_path = fixtures.write(self.tmp, "target.kjb", fixtures.job_xml(
            name="WOOD_RED0_UPLOAD_JOB",
            directory="/home/admin/repo cinnamon/S-Invest"))
        inputs = flow.load_inputs(
            "single", sample, target_path, profiles.Profile(name="dev2uat"))
        self.assertIsNotNone(inputs.target.source_document)
        target_values = dict(formatting.card_rows(inputs.target.source_document))
        self.assertEqual(list(target_values), list(FR11_ORDER))
        self.assertNotIn("(not tracked)", target_values.values())

        run = helpers.make_run(self.tmp)
        self.assertIn("confirm the inputs", flow.promote_blockers(run, False, False))
        self.assertEqual(flow.promote_blockers(run, True, True), [])

    def test_ac_07_wrong_input_guards(self):
        source = helpers.make_doc(
            self.tmp, connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))
        with self.subTest(guard="same file"):
            inputs = flow.load_inputs(
                "single", source.path, source.path, profiles.Profile(name="dev2uat"))
            self.assertIn("same_file", [finding.code for finding in inputs.findings])
            self.assertTrue(any("same file" in blocker for blocker in
                                flow.promote_blockers(inputs, True, True)))
        with self.subTest(guard="same hosts"):
            target_path = helpers.make_target_file(
                self.tmp, connections=(("DB_Cinnamon", "10.23.30.74"),),
                name="samehost")
            inputs = flow.load_inputs(
                "single", source.path, target_path, profiles.Profile(name="dev2uat"))
            self.assertIn("same_environment",
                          [finding.code for finding in inputs.findings])
        with self.subTest(guard="stale input"):
            folder = self.tmp / "stale"
            folder.mkdir()
            run = helpers.make_run(folder)
            os.utime(run.inputs.source.path, (1, 1))
            with self.assertRaises(document.InputError) as caught:
                flow.write_products(
                    run, folder / "build", "ready_for_target.ktr", "op")
            self.assertIn("source changed on disk", str(caught.exception))

    def test_ac_08_picker_mapping_19_names_and_ambiguous_unselected(self):
        sample = _repository_sample()
        names = document.load_source(sample, "repository").names_defined()
        self.assertEqual(len(names), 19)
        targets = ["DB_Cinnamon", "MFGI", "MFGI_UAT", "MFGA", "MFGA_UAT",
                   "MEDALLION", "MEDALLION_UAT", "DWH", "CINNAMON", "LOCAL",
                   "CINNAMON_KIT", "NFS_DB", "CRS", "SampleData"]
        model = matching.MappingModel(names, targets)
        self.assertEqual([row.source for row in model.rows()], names)
        self.assertGreater(model.accept_all_suggestions(), 0)
        rows = {row.source: row for row in model.rows()}
        for ambiguous in ("MEDALLION", "MFGA"):
            self.assertEqual(rows[ambiguous].status, "ambiguous")
            self.assertIsNone(rows[ambiguous].target)
            self.assertNotIn(ambiguous, model.rules)
        self.assertEqual(model.rules.get("DB_Cinnamon"), "DB_Cinnamon")

    def test_ac_09_profile_isolation_and_report(self):
        source = fixtures.trans_xml(
            name="T1", directory="/d",
            connections=(("DB_Cinnamon_Dev", "10.23.30.74"),
                         ("MFGA", "10.23.30.74")))
        target = fixtures.trans_xml(
            name="TT", directory="/t",
            connections=(("DB_Cinnamon", "10.23.20.230"),
                         ("DB_Cinnamon_Prod", "10.23.20.230"),
                         ("MFGA", "10.23.20.230")))
        dev2uat = profiles.Profile(name="dev2uat", source_env="dev", target_env="uat",
                                   connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon",
                                                   "MFGA": "MFGA"})
        uat2prod = profiles.Profile(name="uat2prod", source_env="uat",
                                    target_env="prod",
                                    connection_map={"DB_Cinnamon_Dev":
                                                    "DB_Cinnamon_Prod"})
        for profile, others, chosen, rejected in (
                (dev2uat, (), b"<name>DB_Cinnamon</name>",
                 b"<name>DB_Cinnamon_Prod</name>"),
                (uat2prod, (dev2uat,), b"<name>DB_Cinnamon_Prod</name>",
                 b"<name>DB_Cinnamon</name>")):
            with self.subTest(profile=profile.name):
                folder = self.tmp / profile.name
                folder.mkdir()
                source_path = fixtures.write(folder, "T1.xml", source)
                target_path = fixtures.write(folder, "TT.xml", target)
                run = flow.prepare_run(flow.load_inputs(
                    "single", source_path, target_path, profile,
                    other_profiles=others))
                written = flow.write_products(
                    run, folder / "build", "ready_for_target.ktr", "op")
                data = written[0].read_bytes()
                manifest = json.loads(written[1].read_text())
                self.assertIn(b"10.23.20.230", data)
                self.assertNotIn(b"10.23.30.74", data)
                self.assertIn(chosen, data)
                self.assertNotIn(rejected, data)
                self.assertEqual(manifest["mapping"]["rules"],
                                 dict(profile.connection_map))
                self.assertEqual(manifest["mapping"]["effective"], run.effective)
                self.assertEqual(manifest["profile"],
                                 {"name": profile.name,
                                  "source_env": profile.source_env,
                                  "target_env": profile.target_env})
                cross = [finding.code for finding in run.findings]
                if profile.name == "uat2prod":
                    self.assertIn("cross_profile", cross)
                else:
                    self.assertNotIn("cross_profile", cross)

    def test_ac_10_legacy_connection_map_round_trip(self):
        legacy = fixtures.write(
            self.tmp, "connection_map.json",
            b'{"DB_Cinnamon_Dev": "DB_Cinnamon", "MFGA": "MFGA"}')
        loaded = profiles.profile_from_legacy(legacy)
        loaded.name = "dev2uat"
        directory = paths.profiles_dir(self.tmp)
        profiles.save_profile(
            profiles.Profile(name="uat2prod", connection_map={"A": "B"}), directory)
        untouched = (directory / "uat2prod.json").read_bytes()
        profiles.save_profile(loaded, directory)
        again = profiles.load_profile(directory / "dev2uat.json")
        self.assertEqual(again.name, "dev2uat")
        self.assertEqual(again.connection_map,
                         {"DB_Cinnamon_Dev": "DB_Cinnamon", "MFGA": "MFGA"})
        self.assertEqual((directory / "uat2prod.json").read_bytes(), untouched)

    def test_ac_11_introspection_787_rows(self):
        inventory = introspection.build_inventory(
            document.load_source(_repository_sample(), "repository"))
        self.assertEqual(len(inventory.rows), 787)
        self.assertEqual(
            (sum(1 for row in inventory.rows if row.key.kind == "job"),
             sum(1 for row in inventory.rows if row.key.kind == "transformation")),
            (184, 603))
        row = next(r for r in inventory.rows
                   if r.termination_name == "WOOD_RED0_UPLOAD")
        self.assertIn("conv_log_job", row.inputs)
        self.assertIn("conv_wood_red0", row.outputs)
        self.assertGreater(inventory.dynamic_count, 0)

    def test_ac_12_repository_writes_four_products(self):
        run = helpers.make_run(self.tmp, mode="repository")
        written = flow.write_products(
            run, self.tmp / "build", "ready_for_target_repository.xml", "op")
        self.assertEqual([path.name for path in written], [
            "ready_for_target_repository.xml", "artifact_inventory.xlsx",
            "changes.xlsx", "promotion_report.json"])
        with zipfile.ZipFile(written[1]) as bundle:
            workbook = ElementTree.fromstring(bundle.read("xl/workbook.xml"))
            sheet1 = ElementTree.fromstring(
                bundle.read("xl/worksheets/sheet1.xml"))
        self.assertEqual(
            [sheet.get("name") for sheet in
             workbook.findall("%ssheets/%ssheet" % (_MAIN, _MAIN))],
            ["Inventory", "Tables", "Connections", "Summary"])
        self.assertIsNotNone(
            sheet1.find("%ssheetViews/%ssheetView/%spane"
                        % (_MAIN, _MAIN, _MAIN)))
        self.assertIsNotNone(sheet1.find("%sautoFilter" % _MAIN))
        manifest = json.loads(written[-1].read_text())
        self.assertEqual(manifest["products"], [path.name for path in written])

    def test_ac_13_xlsx_formula_is_literal_text(self):
        path = self.tmp / "injection.xlsx"
        xlsx.write_workbook(path, xlsx.changes_sheets(
            [["=cmd|calc", "", "0", "0", "/d"]]))
        with zipfile.ZipFile(path) as bundle:
            sheet = bundle.read("xl/worksheets/sheet1.xml")
        self.assertIn(b"=cmd|calc", sheet)
        self.assertNotIn(b"<f", sheet)          # no formula element was written
        root = ElementTree.fromstring(sheet)
        self.assertIn("=cmd|calc",
                      [node.text for node in root.iter(_MAIN + "t")])

    def test_ac_14_diff_gate_blocks_a_tamper_outside_connections(self):
        run = helpers.make_run(self.tmp)
        self.assertTrue(all(splice.kind in ("definition", "reference")
                            for splice in run.plan.splices))
        clean = self.tmp / "clean.ktr"
        with open(clean, "wb") as stream:
            run.plan.write_stream(run.inputs.source.data, stream)
        self.assertEqual(
            rewrite.verify_spans(run.inputs.source.data, clean, run.plan.splices), [])
        tampered = run.inputs.source.data.replace(
            b"<description/>", b"<description>tampered</description>", 1)
        self.assertNotEqual(tampered, run.inputs.source.data)
        tampered_path = self.tmp / "tampered.ktr"
        tampered_path.write_bytes(tampered)
        findings = rewrite.verify_spans(
            run.inputs.source.data, tampered_path, run.plan.splices)
        self.assertTrue(findings)
        self.assertEqual(findings[0].code, "unexpected_change")
        self.assertEqual(findings[0].severity, "error")

    def test_ac_15_repository_diff_groups_and_no_out_of_range_change(self):
        run = self._repository_run()
        self.assertEqual(run.diff.counts(),
                         {"total": 3, "changed": 2, "unchanged": 1, "errored": 0})
        changed = run.diff.changed()
        self.assertEqual([artifact.key.label() for artifact in changed],
                         ["transformation:/d/T1", "transformation:/e/T2"])
        for by in ("artifact", "connection", "directory"):
            with self.subTest(group_by=by):
                groups = repository.group_changes(changed, by)
                flattened = [artifact.key.label()
                             for _key, group in groups for artifact in group]
                self.assertEqual(sorted(flattened),
                                 sorted(artifact.key.label() for artifact in changed))
        self.assertEqual([key for key, _group in
                          repository.group_changes(changed, "connection")],
                         ["DB_Cinnamon_Dev"])
        self.assertTrue(all(splice.kind in ("definition", "reference")
                            for splice in run.plan.splices))
        self.assertTrue(all(artifact.definitions + artifact.references > 0
                            for artifact in changed))
        combined = run.diff.combined_report(run.inputs.source.data, run.plan)
        self.assertIn("=== transformation:/d/T1 ===", combined)
        self.assertNotIn("transformation:/f/T3", combined)
        written = flow.write_products(
            run, self.tmp / "build", "ready_for_target_repository.xml", "op")
        self.assertEqual(
            rewrite.verify_spans(run.inputs.source.data, written[0],
                                 run.plan.splices), [])

    def test_ac_16_changed_list_reconciles_with_the_report(self):
        run = self._repository_run()
        counts = run.diff.counts()
        self.assertEqual(counts["total"],
                         counts["changed"] + counts["unchanged"])
        self.assertEqual(counts["errored"], 0)
        written = flow.write_products(
            run, self.tmp / "build", "ready_for_target_repository.xml", "op")
        manifest = json.loads(written[-1].read_text())
        rows = manifest["changed_artifacts"]
        self.assertEqual(len(rows), counts["changed"])
        self.assertEqual(
            [(row["artifact"], row["definitions"], row["references"])
             for row in rows],
            [(artifact.key.label(), artifact.definitions, artifact.references)
             for artifact in run.diff.changed()])
        self.assertTrue(all(row["connections"] for row in rows))

    def test_ac_17_report_has_checksums_mode_and_no_credentials(self):
        run = helpers.make_run(self.tmp)
        written = flow.write_products(
            run, self.tmp / "build", "ready_for_target.ktr", "op")
        artifact, report_path = written
        text = report_path.read_text()
        manifest = json.loads(text)
        self.assertEqual(manifest["mode"], "single")
        self.assertEqual(manifest["output"]["sha256"],
                         hashlib.sha256(artifact.read_bytes()).hexdigest())
        self.assertEqual(manifest["output"]["size"], artifact.stat().st_size)
        self.assertEqual(manifest["inputs"]["source"]["sha256"],
                         run.inputs.source.sha256)
        self.assertEqual(manifest["inputs"]["target"]["sha256"],
                         hashlib.sha256(
                             run.inputs.target.path.read_bytes()).hexdigest())
        self.assertNotIn("password", text.lower())
        self.assertNotIn("Encrypted", text)

    def test_ac_18_zero_install_imports_and_python_38_grammar(self):
        root = Path(__file__).resolve().parents[1]
        modules = "pdi_promoter, pdi_promoter.flow"
        if helpers.have_tk():
            modules += ", pdi_promoter.gui.app"
        code = ("import %s; import sys; bad = [name for name in "
                "('openpyxl', 'pytest', 'xlsxwriter', 'lxml', 'pandas', 'numpy') "
                "if name in sys.modules]; print('third-party=' + repr(bad))"
                % modules)
        result = subprocess.run([sys.executable, "-c", code], cwd=str(root),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "third-party=[]")
        files = sorted((root / "pdi_promoter").rglob("*.py"))
        self.assertGreater(len(files), 10)
        for path in files:
            with self.subTest(module=str(path.relative_to(root))):
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path),
                          feature_version=(3, 8))


if __name__ == "__main__":
    unittest.main()
