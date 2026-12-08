from __future__ import annotations

import os
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from pdi_promoter import model, paths
from tests import fixtures, helpers


class PathsTest(unittest.TestCase):
    def test_config_home_env_override(self):
        with mock.patch.dict(os.environ, {"PDI_PROMOTER_HOME": "/tmp/x"}):
            self.assertEqual(paths.config_home(), Path("/tmp/x"))
            self.assertEqual(paths.profiles_dir(), Path("/tmp/x/profiles"))

    def test_workspace_root_has_prd(self):
        self.assertTrue((paths.workspace_root() / "PRD.md").exists())

    def test_workspace_env_override(self):
        with mock.patch.dict(os.environ, {"PDI_PROMOTER_WORKSPACE": "/tmp/ws"}):
            self.assertEqual(paths.workspace_root(), Path("/tmp/ws"))

    def test_settings_path_and_work_dirs(self):
        with mock.patch.dict(os.environ, {"PDI_PROMOTER_HOME": "/tmp/x"}):
            self.assertEqual(paths.settings_path(), Path("/tmp/x/settings.json"))
            self.assertEqual(paths.profiles_dir(Path("/tmp/h")), Path("/tmp/h/profiles"))
            self.assertEqual(paths.settings_path(Path("/tmp/h")), Path("/tmp/h/settings.json"))
        root = paths.workspace_root()
        self.assertEqual(paths.work_source_dir(), root / "work" / "source")
        self.assertEqual(paths.work_target_dir(), root / "work" / "target")
        self.assertEqual(paths.default_build_dir(), root / "build")

    def test_fixture_builders_parse(self):
        self.assertEqual(ET.fromstring(fixtures.trans_xml()).tag, "transformation")
        self.assertEqual(ET.fromstring(fixtures.job_xml()).tag, "job")
        self.assertEqual(ET.fromstring(fixtures.repo_xml()).tag, "repository")

    def test_fixture_artifact_metadata(self):
        trans = ET.fromstring(fixtures.trans_xml())
        self.assertEqual(trans.findtext("info/name"), "T1")
        self.assertEqual(trans.findtext("info/directory"), "/d")
        job = ET.fromstring(fixtures.job_xml())
        self.assertEqual(job.findtext("name"), "J1")
        self.assertEqual(job.findtext("directory"), "/d")
        self.assertEqual(job.findtext("entries/entry/intervalSeconds"), "60")
        repo = ET.fromstring(fixtures.repo_xml(transformations=[fixtures.trans_xml()],
                                               jobs=[fixtures.job_xml()]))
        self.assertEqual(repo.findtext("transformations/transformation/info/name"), "T1")
        self.assertEqual(repo.findtext("jobs/job/name"), "J1")
        self.assertIsNotNone(repo.find("transformations"))
        self.assertIsNotNone(repo.find("jobs"))

    def test_fixture_connections_and_self_closing_leaf(self):
        data = fixtures.trans_xml(connections=(("DB", "10.23.20.230"),),
                                  steps=(("Read", "TableInput", "DB"), ("Dummy", "Dummy", "")))
        root = ET.fromstring(data)
        self.assertEqual(root.findtext("connection/name"), "DB")
        self.assertEqual(root.findtext("connection/server"), "10.23.20.230")
        self.assertEqual([s.findtext("connection") for s in root.findall("step")], ["DB", ""])
        self.assertIn(b"<connection/>", data)

    def test_fixture_cdata_and_crlf(self):
        data = fixtures.trans_xml(connections=(("DB", "10.23.20.230"),), cdata=True, crlf=True)
        self.assertIn(b"<![CDATA[SELECT 1", data)
        self.assertIn(b"\r\n", data)
        self.assertNotIn(b"\r\n\r\n", data)


class HelpersTest(helpers.TempDirTest):
    def test_tmp_is_fresh_dir(self):
        self.assertTrue(self.tmp.is_dir())
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_write_returns_the_path(self):
        path = fixtures.write(self.tmp, "a.ktr", b"x")
        self.assertEqual(path, self.tmp / "a.ktr")
        self.assertEqual(path.read_bytes(), b"x")

    def test_have_tk_true_means_a_root_really_works(self):
        self.assertIsInstance(helpers.have_tk(), bool)
        if not helpers.have_tk():
            self.skipTest("Tk unavailable on this host")
        import tkinter
        root = tkinter.Tk()
        try:
            root.withdraw()
            self.assertEqual(root.winfo_exists(), 1)
        finally:
            root.destroy()

    def test_require_tk_skips_with_install_hint_when_tk_missing(self):
        with mock.patch.object(helpers, "have_tk", return_value=False):
            with self.assertRaises(unittest.SkipTest) as cm:
                helpers.require_tk()
        message = str(cm.exception)
        self.assertIn("fix:", message)
        self.assertTrue(
            "brew install python-tk" in message or "apt install python3-tk" in message,
            "skip message must name the platform install command: %r" % message)


class FixtureSafetyTest(unittest.TestCase):
    """The target block is copied into the output byte-for-byte; the source's is replaced."""

    @staticmethod
    def _decoded(data):
        return ET.tostring(ET.fromstring(data), encoding="unicode")

    def test_target_fixtures_carry_no_forbid_pattern(self):
        # A forbid pattern in a target block survives promotion verbatim, so the
        # leak gate would report dev_leak and block a correct run.
        targets = [
            fixtures.connection_block("DB_Cinnamon", host="10.23.20.230"),
            fixtures.trans_xml(connections=(("DB_Cinnamon", "10.23.20.230"),)),
            fixtures.job_xml(connections=(("DB_Cinnamon", "10.23.20.230"),)),
            fixtures.repo_xml(
                transformations=[fixtures.trans_xml(connections=(("DB_Cinnamon", "10.23.20.230"),))],
                jobs=[fixtures.job_xml(connections=(("DB_Cinnamon", "10.23.20.230"),))]),
        ]
        for data in targets:
            text = self._decoded(data)
            for pattern in paths.DEFAULT_FORBID_PATTERNS:
                self.assertNotIn(
                    pattern, text,
                    "target fixture carries forbid pattern %r; its bytes are copied "
                    "into the output, so the leak gate would block a correct run: %s"
                    % (pattern, text))

    def test_source_fixture_names_the_dev_host_on_purpose(self):
        # Intentional: 10.23.30.74 is the dev host the leak gate exists to catch
        # surviving promotion. The source definition block is replaced wholesale.
        data = fixtures.trans_xml(connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))
        self.assertIn("10.23.30.74", self._decoded(data))

    def test_connection_block_is_one_well_formed_connection(self):
        block = fixtures.connection_block("X")
        root = ET.fromstring(block)
        self.assertEqual(root.tag, "connection")
        self.assertEqual(root.findtext("name"), "X")


class ModelTest(unittest.TestCase):
    def test_artifact_label_and_order(self):
        key = model.ArtifactKey("transformation", "/d", "T1")
        self.assertEqual(key.label(), "transformation:/d/T1")
        keys = [model.ArtifactKey("job", "/d", "A"), model.ArtifactKey("job", "/a", "Z")]
        self.assertEqual(sorted(keys), list(reversed(keys)))

    def test_finding_defaults_and_modes(self):
        finding = model.Finding("unmapped", "error", "no rule")
        self.assertIsNone(finding.artifact)
        self.assertIsNone(finding.connection)
        self.assertEqual(model.MODES, ("single", "repository"))
        self.assertTrue(issubclass(model.Cancelled, Exception))


if __name__ == "__main__":
    unittest.main()
