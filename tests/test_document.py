from __future__ import annotations

import os
import unittest

from pdi_promoter import document
from tests import fixtures, helpers


class InputGuardTest(helpers.TempDirTest):
    """Every rejection names the cause, then the next action, in one sentence."""

    def reject(self, path, mode="single"):
        with self.assertRaises(document.InputError) as cm:
            document.load_source(path, mode)
        message = str(cm.exception)
        self.assertNotIn("\n", message)
        self.assertIn(";", message)
        return message

    def test_missing_file(self):
        message = self.reject(self.tmp / "absent.ktr")
        self.assertIn("absent.ktr", message)
        self.assertIn("does not exist", message)

    def test_zero_byte_rejected(self):
        message = self.reject(fixtures.write(self.tmp, "empty.ktr", b""))
        self.assertIn("empty.ktr", message)
        self.assertIn("empty", message.lower())

    def test_directory_rejected_as_unreadable(self):
        self.assertIn("could not be read", self.reject(self.tmp))

    def test_unreadable_file_rejected(self):
        path = fixtures.write(self.tmp, "locked.ktr", fixtures.trans_xml())
        path.chmod(0)
        self.addCleanup(path.chmod, 0o600)
        if os.access(path, os.R_OK):
            self.skipTest("this user ignores file permissions")
        self.assertIn("could not be read", self.reject(path))

    def test_not_utf8_reports_line_and_column(self):
        data = b"<job>\r\n  <name>J</name>\r\n  <description>\xff</description>\r\n</job>"
        message = self.reject(fixtures.write(self.tmp, "bad.kjb", data))
        self.assertIn("not UTF-8", message)
        self.assertIn("line 3", message)
        self.assertIn("column 16", message)

    def test_malformed_reports_expat_line_and_column(self):
        data = b"<transformation><info></transformation>"
        message = self.reject(fixtures.write(self.tmp, "bad.ktr", data))
        self.assertIn("not valid XML", message)
        self.assertRegex(message, r"line \d+, column \d+")

    def test_malformed_multiline_reports_the_real_line(self):
        data = b"<job>\n<name>J</name>\n</jobx>"
        self.assertIn("line 3", self.reject(fixtures.write(self.tmp, "bad.kjb", data)))

    def test_dtd_rejected(self):
        data = b'<!DOCTYPE job [<!ENTITY e "x">]><job><name>J</name></job>'
        message = self.reject(fixtures.write(self.tmp, "dtd.kjb", data))
        self.assertIn("DTD", message)

    def test_wrong_mode_names_the_mode(self):
        message = self.reject(fixtures.write(self.tmp, "r.ktr", fixtures.repo_xml()), "single")
        self.assertIn("Repository", message)

    def test_single_artifact_in_repository_mode_is_told(self):
        message = self.reject(fixtures.write(self.tmp, "t.ktr", fixtures.trans_xml()), "repository")
        self.assertIn("Single-file", message)

    def test_unknown_root_names_what_was_found(self):
        message = self.reject(fixtures.write(self.tmp, "x.xml", b"<export><job/></export>"))
        self.assertIn("<export>", message)

    def test_repository_without_sections_is_rejected(self):
        data = b"<repository><meta/></repository>"
        message = self.reject(fixtures.write(self.tmp, "r.xml", data), "repository")
        self.assertIn("<transformations>", message)
        self.assertIn("<jobs>", message)

    def test_repository_with_empty_sections_loads(self):
        data = b"<repository><transformations></transformations><jobs></jobs></repository>"
        doc = document.load_source(fixtures.write(self.tmp, "r.xml", data), "repository")
        self.assertEqual(doc.counts(), {"jobs": 0, "transformations": 0, "steps": 0,
                                        "entries": 0, "connections": 0})

    def test_job_in_single_mode_ignores_the_extension(self):
        doc = document.load_source(fixtures.write(self.tmp, "j.ktr", fixtures.job_xml()), "single")
        self.assertEqual(doc.kind, "job")
        self.assertEqual(doc.counts()["entries"], 1)

    def test_messages_never_carry_connection_secrets(self):
        data = fixtures.trans_xml(connections=(("DB", "10.99.99.99"),))
        message = self.reject(fixtures.write(self.tmp, "t.ktr", data), "repository")
        self.assertNotIn("Encrypted", message)
        self.assertNotIn("2be98afc", message)

    def test_unknown_mode_is_rejected(self):
        message = self.reject(fixtures.write(self.tmp, "t.ktr", fixtures.trans_xml()), "both")
        self.assertIn("both", message)
        self.assertIn("single or repository", message)

    def test_utf16_is_rejected(self):
        data = "<job><name>J</name></job>".encode("utf-16")
        self.reject(fixtures.write(self.tmp, "u16.kjb", data))


class DetectKindTest(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(document.detect_kind(fixtures.trans_xml()), "transformation")
        self.assertEqual(document.detect_kind(fixtures.job_xml()), "job")
        self.assertEqual(document.detect_kind(fixtures.repo_xml()), "repository")

    def test_unknown(self):
        self.assertEqual(document.detect_kind(b"<export/>"), "unknown")
        self.assertEqual(document.detect_kind(b"not xml"), "unknown")
        self.assertEqual(document.detect_kind(b""), "unknown")

    def test_declaration_and_bom_are_skipped(self):
        self.assertEqual(document.detect_kind(b"\xef\xbb\xbf<?xml version='1.0'?><job/>"), "job")


class SourceDocumentTest(helpers.TempDirTest):
    def load(self, data, name="t.ktr", mode="single"):
        return document.load_source(fixtures.write(self.tmp, name, data), mode)

    def test_sha_and_hosts(self):
        doc = self.load(fixtures.trans_xml(connections=(("DB_Cinnamon_Dev", "10.23.30.74"),)))
        self.assertEqual(len(doc.sha256), 64)
        self.assertEqual(doc.hosts(), ("10.23.30.74",))
        self.assertEqual(doc.counts()["connections"], 1)

    def test_header_fields(self):
        data = fixtures.trans_xml()
        doc = self.load(data)
        self.assertEqual(doc.size, len(data))
        self.assertGreater(doc.mtime, 0)
        self.assertEqual(doc.path.name, "t.ktr")

    def test_definitions_keep_raw_block_bytes(self):
        doc = self.load(fixtures.trans_xml(connections=(("A &amp; B", "10.23.30.74"),)))
        d = doc.definitions()[0]
        self.assertIn(b"&amp;", d.block)
        self.assertEqual(d.name, "A & B")

    def test_repr_never_shows_a_credential(self):
        doc = self.load(fixtures.trans_xml(connections=(("DB", "10.23.30.74"),)))
        self.assertNotIn("Encrypted", repr(doc))
        self.assertNotIn("Encrypted", repr(doc.definitions()[0]))
        self.assertNotIn("2be98afc", repr(doc.definitions()[0]))
        self.assertIn("path=", repr(doc))
        self.assertIn(doc.sha256, repr(doc))

    def test_definition_fields_are_decoded(self):
        doc = self.load(fixtures.trans_xml(connections=(("A &amp; B", "10.23.30.74"),)))
        d = doc.definitions()[0]
        self.assertEqual((d.name, d.host, d.database, d.type, d.access, d.port),
                         ("A & B", "10.23.30.74", "cinnamon", "MYSQL", "Native", "3306"))
        self.assertEqual(d.artifact, 0)
        self.assertTrue(d.block.startswith(b"<connection>"))
        self.assertTrue(d.block.endswith(b"</connection>"))

    def test_references_skip_empty_and_self_closing_leaves(self):
        data = fixtures.trans_xml(steps=(("A", "TableInput", "DB_Cinnamon_Dev"),
                                         ("B", "Dummy", ""),
                                         ("C", "ExecSQL", "DB_Other")))
        doc = self.load(data)
        self.assertEqual([(r.name, r.step) for r in doc.references()],
                         [("DB_Cinnamon_Dev", 0), ("DB_Other", 2)])
        self.assertEqual(doc.names_referenced(), ["DB_Cinnamon_Dev", "DB_Other"])

    def test_whitespace_only_reference_is_skipped(self):
        data = (b"<transformation><info><name>T</name><directory>/d</directory></info>"
                b"<step><name>S</name><connection>  </connection></step></transformation>")
        self.assertEqual(self.load(data).references(), [])

    def test_job_leaf_outside_an_entry_has_no_step(self):
        data = (b"<job><name>J</name><directory>/d</directory>"
                b"<job-log-table><connection>TEST_LOG</connection></job-log-table></job>")
        doc = self.load(data, "j.kjb")
        self.assertEqual([(r.name, r.artifact, r.step) for r in doc.references()],
                         [("TEST_LOG", 0, None)])

    def test_repository_counts_keys_and_meta(self):
        data = fixtures.repo_xml(
            transformations=[
                fixtures.trans_xml(name="T1", directory="/a",
                                   connections=(("DB_A", "10.0.0.1"),),
                                   steps=(("S", "Dummy", ""),)),
                fixtures.trans_xml(name="T2", directory="/b"),
            ],
            jobs=[fixtures.job_xml(name="J1", directory="/a",
                                   connections=(("DB_A", "10.0.0.1"), ("DB_B", "10.0.0.2")))],
        )
        doc = self.load(data, "r.xml", "repository")
        self.assertEqual(doc.kind, "repository")
        self.assertEqual(doc.counts(), {"jobs": 1, "transformations": 2, "steps": 1,
                                        "entries": 1, "connections": 3})
        self.assertEqual(doc.artifact_key(0).label(), "transformation:/a/T1")
        self.assertEqual(doc.artifact_key(2).label(), "job:/a/J1")
        self.assertEqual(doc.meta(2)["name"], "J1")
        self.assertEqual(doc.meta(0)["directory"], "/a")
        self.assertEqual(doc.names_defined(), ["DB_A", "DB_B"])
        self.assertEqual(doc.hosts(), ("10.0.0.1", "10.0.0.2"))
        self.assertEqual(doc.directory_set(), ["/a", "/b"])

    def test_names_defined_dedupes_preserving_first_appearance(self):
        data = fixtures.repo_xml(transformations=[
            fixtures.trans_xml(connections=(("A", "1.1.1.1"), ("B", "2.2.2.2"))),
            fixtures.trans_xml(name="T2", connections=(("A", "3.3.3.3"),)),
        ])
        doc = self.load(data, "r.xml", "repository")
        self.assertEqual(doc.names_defined(), ["A", "B"])
        self.assertEqual(len([d for d in doc.definitions() if d.name == "A"]), 2)
        self.assertEqual(doc.hosts(), ("1.1.1.1", "2.2.2.2", "3.3.3.3"))

    def test_artifacts_without_definitions_are_still_counted(self):
        # Most real jobs define nothing; that is normal, not a load error.
        data = fixtures.repo_xml(transformations=[fixtures.trans_xml()],
                                 jobs=[fixtures.job_xml(), fixtures.job_xml(name="J2")])
        doc = self.load(data, "r.xml", "repository")
        self.assertEqual(doc.counts()["jobs"], 2)
        self.assertEqual(doc.counts()["transformations"], 1)
        self.assertEqual(doc.counts()["connections"], 0)
        self.assertEqual(doc.definitions(), [])

    def test_hosts_ignore_empty_servers(self):
        data = (b"<transformation><info><name>T</name><directory>/d</directory></info>"
                b"<connection><name>A</name><server/></connection>"
                b"<connection><name>B</name><server>1.2.3.4</server></connection></transformation>")
        self.assertEqual(self.load(data).hosts(), ("1.2.3.4",))

    def test_missing_directory_and_name_are_empty_strings(self):
        doc = self.load(fixtures.repo_xml(jobs=[fixtures.job_xml(directory="")]), "r.xml", "repository")
        key = doc.artifact_key(0)
        self.assertEqual((key.kind, key.directory, key.name), ("job", "", "J1"))


class HelperFactoryTest(helpers.TempDirTest):
    def test_make_doc_loads_a_single_transformation(self):
        doc = helpers.make_doc(self.tmp)
        self.assertEqual(doc.kind, "transformation")
        self.assertEqual(doc.counts()["connections"], 1)
        self.assertEqual(doc.names_defined(), ["DB_Cinnamon_Dev"])

    def test_target_file_fixture_carries_only_the_prod_host(self):
        data = helpers.make_target_file(self.tmp).read_bytes()
        self.assertIn(b"10.23.20.230", data)
        self.assertNotIn(b"10.23.30.74", data)

    def test_target_file_fixture_in_repository_mode(self):
        data = helpers.make_target_file(self.tmp, mode="repository").read_bytes()
        self.assertIn(b"<repository>", data)
        self.assertIn(b"10.23.20.230", data)
        self.assertNotIn(b"10.23.30.74", data)


if __name__ == "__main__":
    unittest.main()
