from __future__ import annotations

import unittest

from pdi_promoter import document, targetdict
from tests import fixtures, helpers


class LoadTargetTest(helpers.TempDirTest):
    def load(self, data, name="target.xml"):
        return targetdict.load_target(fixtures.write(self.tmp, name, data))

    def test_first_wins_and_conflict_reported(self):
        data = fixtures.repo_xml(transformations=[
            fixtures.trans_xml(connections=(("DB", "10.23.20.230"),)),
            fixtures.trans_xml(name="T2", connections=(("DB", "10.23.99.99"),)),
        ])
        t = self.load(data)
        self.assertEqual(t.connections["DB"].host, "10.23.20.230")
        self.assertEqual(t.conflicts, ("DB",))
        self.assertEqual(t.kind, "repository")
        self.assertEqual(t.names(), ["DB"])

    def test_identical_duplicate_blocks_are_not_a_conflict(self):
        # A real repository export repeats every definition block verbatim;
        # only a different block makes first-wins ambiguous.
        data = fixtures.repo_xml(transformations=[
            fixtures.trans_xml(connections=(("DB", "10.23.20.230"),)),
            fixtures.trans_xml(name="T2", connections=(("DB", "10.23.20.230"),)),
        ])
        t = self.load(data)
        self.assertEqual(t.conflicts, ())
        self.assertEqual(t.names(), ["DB"])

    def test_connection_fields_and_hosts(self):
        t = self.load(fixtures.trans_xml(connections=(("A", "10.0.0.1"), ("B", "10.0.0.2"))))
        c = t.connections["A"]
        self.assertEqual((c.name, c.host, c.database, c.type, c.access, c.port),
                         ("A", "10.0.0.1", "cinnamon", "MYSQL", "Native", "3306"))
        self.assertTrue(c.block.startswith(b"<connection>"))
        self.assertTrue(c.block.endswith(b"</connection>"))
        self.assertEqual(t.hosts(), ("10.0.0.1", "10.0.0.2"))
        self.assertEqual(t.kind, "transformation")

    def test_path_and_order_are_kept(self):
        path = fixtures.write(self.tmp, "target.xml", fixtures.trans_xml(
            connections=(("Z", "10.0.0.1"), ("A", "10.0.0.2"))))
        t = targetdict.load_target(path)
        self.assertEqual(t.path, path)
        self.assertEqual(t.names(), ["Z", "A"])

    def test_zero_connections_fails(self):
        with self.assertRaises(document.InputError) as cm:
            self.load(fixtures.trans_xml(connections=()))
        message = str(cm.exception)
        self.assertIn("target.xml", message)
        self.assertIn("<connection>", message)
        self.assertIn(";", message)

    def test_nameless_definition_is_not_a_dictionary(self):
        # A lone <connection/> parses as a definition with no name; it cannot
        # be a mapping target, so the dictionary is still empty.
        data = (b"<transformation><info><name>T</name><directory>/d</directory></info>"
                b"<connection/></transformation>")
        with self.assertRaises(document.InputError):
            self.load(data)

    def test_malformed_target_fails(self):
        with self.assertRaises(document.InputError) as cm:
            self.load(b"<transformation><info>")
        self.assertIn("not valid XML", str(cm.exception))

    def test_missing_target_fails(self):
        with self.assertRaises(document.InputError):
            targetdict.load_target(self.tmp / "absent.ktr")

    def test_referenced_names_include_orphans(self):
        data = fixtures.job_xml(connections=(("DB", "10.23.20.230"),))
        data = data.replace(
            b"<entries>",
            b"<job-log-table><connection>TEST_LOG</connection></job-log-table><entries>")
        t = self.load(data, "t.kjb")
        self.assertEqual(t.kind, "job")
        self.assertEqual(t.referenced, ("TEST_LOG",))
        self.assertEqual(t.names(), ["DB"])

    def test_referenced_names_are_deduped_in_first_appearance_order(self):
        data = fixtures.repo_xml(transformations=[
            fixtures.trans_xml(connections=(("DB", "10.23.20.230"),),
                               steps=(("A", "TableInput", "DB"),)),
            fixtures.trans_xml(name="T2", steps=(("B", "TableInput", "DB"),
                                                 ("C", "TableInput", "OTHER"))),
        ])
        t = self.load(data)
        self.assertEqual(t.referenced, ("DB", "OTHER"))

    def test_secrets_are_never_printed(self):
        t = self.load(fixtures.trans_xml(connections=(("DB", "10.23.20.230"),)))
        self.assertNotIn("Encrypted", repr(t))
        self.assertNotIn("2be98afc", repr(t))
        self.assertNotIn("Encrypted", repr(t.connections["DB"]))
        self.assertNotIn("Encrypted", str(t.names()))
        self.assertNotIn("Encrypted", str(t.hosts()))

    def test_helper_make_target_works(self):
        t = helpers.make_target(self.tmp)
        self.assertEqual(t.names(), ["DB_Cinnamon"])
        self.assertEqual(t.hosts(), ("10.23.20.230",))


if __name__ == "__main__":
    unittest.main()
