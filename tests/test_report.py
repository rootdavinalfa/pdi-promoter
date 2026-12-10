from __future__ import annotations

import hashlib
import json
import stat
import unittest
from unittest import mock

from pdi_promoter import profiles, report
from pdi_promoter.diff import ArtifactDiff
from pdi_promoter.model import ArtifactKey, Finding
from tests import helpers

_REPORT_KEYS = {
    "schema_version", "timestamp", "operator", "mode", "profile", "inputs",
    "output", "mapping", "connections_swapped", "reference_rewrites",
    "per_connection_artifacts", "changed_artifacts", "warnings", "products",
    "product_dir",
}


class ReportTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        self.doc = helpers.make_doc(self.tmp)
        self.target = helpers.make_target(self.tmp)
        self.profile = profiles.Profile(
            name="dev2uat", source_env="dev", target_env="uat",
            connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})

    def build(self, **overrides):
        values = dict(
            mode="single", profile=self.profile, operator="op",
            source=self.doc, target=self.target,
            output_name="ready_for_target.ktr", output_sha256="a" * 64,
            output_size=10, mapping={"DB_Cinnamon_Dev": "DB_Cinnamon"},
            definitions_swapped=1, references_rewritten=2,
            per_connection_artifacts={"DB_Cinnamon": 1}, changed=[],
            findings=[], products=["ready_for_target.ktr"],
            product_dir=self.tmp / "build", started_at="t0", finished_at="t1")
        values.update(overrides)
        return report.build_report(**values)

    def test_now_iso_is_utc_aware_and_stable_length(self):
        stamp = report.now_iso()
        self.assertRegex(stamp, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")
        self.assertEqual(report.now_iso()[:10], stamp[:10])

    def test_keys_and_no_secrets(self):
        r = self.build()
        text = json.dumps(r)
        self.assertEqual(set(r), _REPORT_KEYS)
        self.assertEqual(r["profile"], {"name": "dev2uat", "source_env": "dev",
                                         "target_env": "uat"})
        self.assertEqual(r["mode"], "single")
        self.assertEqual(r["operator"], "op")
        self.assertEqual(r["timestamp"], "t1")
        self.assertEqual(r["output"], {"filename": "ready_for_target.ktr",
                                       "sha256": "a" * 64, "size": 10})
        self.assertEqual(r["inputs"]["source"]["sha256"], self.doc.sha256)
        self.assertEqual(r["inputs"]["source"]["filename"], self.doc.path.name)
        self.assertEqual(r["inputs"]["source"]["kind"], self.doc.kind)
        self.assertEqual(r["inputs"]["source"]["hosts"], list(self.doc.hosts()))
        self.assertEqual(r["inputs"]["source"]["counts"], self.doc.counts())
        self.assertEqual(r["mapping"], {"rules": {"DB_Cinnamon_Dev": "DB_Cinnamon"},
                                        "effective": {"DB_Cinnamon_Dev": "DB_Cinnamon"}})
        self.assertEqual(r["connections_swapped"], 1)
        self.assertEqual(r["reference_rewrites"], 2)
        self.assertEqual(r["per_connection_artifacts"], {"DB_Cinnamon": 1})
        self.assertEqual(r["changed_artifacts"], [])
        self.assertEqual(r["warnings"], [])
        self.assertEqual(r["products"], ["ready_for_target.ktr"])
        self.assertEqual(r["product_dir"], str(self.tmp / "build"))
        self.assertNotIn("Encrypted", text)
        self.assertNotIn("password", text.lower())

    def test_target_fingerprint_comes_from_the_file(self):
        r = self.build()
        data = self.target.path.read_bytes()
        target = r["inputs"]["target"]
        self.assertEqual(target["path"], str(self.target.path))
        self.assertEqual(target["filename"], self.target.path.name)
        self.assertEqual(target["sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(target["size"], len(data))
        self.assertEqual(target["mtime"], self.target.path.stat().st_mtime)
        self.assertEqual(target["kind"], self.target.kind)
        self.assertEqual(target["hosts"], list(self.target.hosts()))
        self.assertEqual(target["counts"], {
            "connections": len(self.target.connections),
            "references": len(self.target.referenced),
            "conflicts": len(self.target.conflicts),
        })
        self.assertNotIn("Encrypted", json.dumps(r))

    def test_mapping_separates_rules_from_the_effective_map(self):
        r = self.build(profile=profiles.Profile(name="p", connection_map={"A": "B"}),
                       mapping={"A": "B", "C": "C"})
        self.assertEqual(r["mapping"]["rules"], {"A": "B"})
        self.assertEqual(r["mapping"]["effective"], {"A": "B", "C": "C"})

    def test_changed_artifacts_and_warnings(self):
        changed = ArtifactDiff(
            key=ArtifactKey("job", "/d", "J1"), status="changed",
            definitions=2, references=3, connections=("B", "C"), start=0, end=10)
        finding = Finding("sql_schema", "warning", "hardcodes a schema",
                          artifact="job:/d/J1", connection="B")
        r = self.build(changed=[changed], findings=[finding],
                       definitions_swapped=2, references_rewritten=3,
                       per_connection_artifacts={"B": 1, "C": 1})
        self.assertEqual(r["changed_artifacts"], [{
            "artifact": "job:/d/J1", "kind": "job", "directory": "/d",
            "connections": ["B", "C"], "definitions": 2, "references": 3}])
        self.assertEqual(r["warnings"], [{
            "code": "sql_schema", "message": "hardcodes a schema",
            "artifact": "job:/d/J1", "connection": "B"}])

    def test_operator_defaults_to_the_os_user(self):
        with mock.patch.object(report.getpass, "getuser", return_value="alice"):
            self.assertEqual(self.build(operator=None)["operator"], "alice")

    def test_inventory_summary_is_only_present_when_given(self):
        self.assertNotIn("inventory_summary", self.build())
        r = self.build(inventory_summary={"artifacts": 787, "changed": 526})
        self.assertEqual(r["inventory_summary"], {"artifacts": 787, "changed": 526})

    def test_write_report_round_trips_as_json_and_is_owner_only(self):
        r = self.build()
        path = self.tmp / "promotion_report.json"
        report.write_report(path, r)
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), r)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_write_report_failure_keeps_the_previous_manifest(self):
        path = self.tmp / "promotion_report.json"
        path.write_bytes(b"old")
        with self.assertRaises(TypeError):
            report.write_report(path, {"bad": object()})
        self.assertEqual(path.read_bytes(), b"old")


if __name__ == "__main__":
    unittest.main()
