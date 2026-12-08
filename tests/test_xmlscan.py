from __future__ import annotations

import unittest

from pdi_promoter import xmlscan
from tests import fixtures


class TagEndTest(unittest.TestCase):
    def test_ignores_gt_inside_quotes(self):
        data = b'<root a="1>2" b=\'3>4\'><child/></root>'
        end = xmlscan.tag_end(data, 0)
        self.assertEqual(data[end:end + len(b"<child/>")], b"<child/>")

    def test_self_closing_tag(self):
        self.assertEqual(xmlscan.tag_end(b"<connection/>", 0), 13)

    def test_unterminated_tag(self):
        with self.assertRaises(ValueError):
            xmlscan.tag_end(b"<connection", 0)


class ScanTest(unittest.TestCase):
    def test_definition_vs_reference_and_self_closing(self):
        data = fixtures.trans_xml(
            connections=(("DB_Cinnamon_Dev", "10.23.30.74"),),
            steps=(("Table input", "TableInput", "DB_Cinnamon_Dev"), ("Dummy", "Dummy", "")),
        )
        r = xmlscan.scan(data, repository=False)
        self.assertEqual(r.root_kind, "transformation")
        self.assertEqual(len(r.artifacts), 1)
        defs = [c for c in r.connections if c.is_definition]
        refs = [c for c in r.connections if not c.is_definition]
        self.assertEqual(len(defs), 1)
        self.assertEqual(defs[0].text, "")  # child text is not leaf text
        # The brief's line omitted the empty leaf; all leaves are recorded, and
        # the self-closing one right after the text leaf is "".
        self.assertEqual([c.text for c in refs], ["DB_Cinnamon_Dev", ""])
        self.assertEqual(refs[0].owner_step, 0)
        # the self-closing reference in the Dummy step is recorded with empty text
        self.assertEqual([c.text for c in r.connections if c.owner_step == 1], [""])

    def test_definition_is_not_read_from_sql_or_attributes(self):
        data = fixtures.trans_xml(steps=(("S", "ExecSQL", ""),),
                                  sql="SELECT '<connection>x</connection>' FROM t")
        r = xmlscan.scan(data, repository=False)
        self.assertEqual([c for c in r.connections if c.is_definition], [])

    def test_comment_containing_connection_tag_ignored(self):
        data = b'<job><name>J</name><!-- <connection>x</connection> --></job>'
        self.assertEqual(xmlscan.scan(data, repository=False).connections, [])

    def test_cdata_text_is_captured_decoded(self):
        data = b'<transformation><step><name>S</name><type>TableInput</type><sql><![CDATA[SELECT 1 FROM t WHERE a < 2]]></sql></step></transformation>'
        r = xmlscan.scan(data, repository=False)
        self.assertEqual(r.steps[0].fields["sql"], "SELECT 1 FROM t WHERE a < 2")

    def test_dtd_rejected(self):
        with self.assertRaises(ValueError):
            xmlscan.scan(b'<!DOCTYPE x [<!ENTITY e "x">]><job/>', repository=False)

    def test_repository_depths(self):
        data = fixtures.repo_xml(transformations=[fixtures.trans_xml()], jobs=[fixtures.job_xml()])
        r = xmlscan.scan(data, repository=True)
        self.assertEqual([a.kind for a in r.artifacts], ["transformation", "job"])
        self.assertEqual(r.artifacts[0].meta["directory"], "/d")
        self.assertEqual(r.artifacts[1].meta["name"], "J1")

    # --- rules the brief pins beyond its own sample test -----------------

    def test_self_closing_end_matches_tag_end(self):
        data = b"<job><name>J</name><entries><entry><name>e</name><connection/></entry></entries></job>"
        r = xmlscan.scan(data, repository=False)
        self.assertEqual(len(r.connections), 1)
        c = r.connections[0]
        self.assertFalse(c.is_definition)
        self.assertEqual(c.start, data.index(b"<connection/>"))
        self.assertEqual(c.end, xmlscan.tag_end(data, c.start))
        self.assertEqual(c.text, "")
        self.assertEqual(c.owner_step, 0)

    def test_log_table_leaf_is_not_a_definition(self):
        data = (
            b"<job><name>J</name><job-log-table><connection>DB_Cinnamon</connection></job-log-table>"
            b"<connection><name>DB</name><server>1.2.3.4</server><type>MYSQL</type>"
            b"<access>Native</access><database>d</database><port>3306</port></connection></job>"
        )
        r = xmlscan.scan(data, repository=False)
        defs = [c for c in r.connections if c.is_definition]
        leaves = [c for c in r.connections if not c.is_definition]
        self.assertEqual(len(defs), 1)
        self.assertEqual(len(leaves), 1)
        self.assertEqual(leaves[0].text, "DB_Cinnamon")
        self.assertIsNone(leaves[0].owner_step)

    def test_connection_text_is_entity_decoded(self):
        data = b"<transformation><step><name>S</name><connection>A &amp; B</connection></step></transformation>"
        r = xmlscan.scan(data, repository=False)
        self.assertEqual(r.connections[0].text, "A & B")

    def test_artifact_spans_and_indices(self):
        data = fixtures.repo_xml(
            transformations=[
                fixtures.trans_xml(connections=(("A", "1.1.1.1"),), steps=(("S", "Dummy", ""),)),
                fixtures.trans_xml(name="T2"),
            ],
            jobs=[fixtures.job_xml()],
        )
        r = xmlscan.scan(data, repository=True)
        self.assertEqual(r.artifacts[0].step_indices, [0])
        self.assertEqual(r.artifacts[0].definition_indices, [0])
        self.assertEqual(r.artifacts[1].step_indices, [])
        self.assertEqual(r.artifacts[2].step_indices, [1])
        self.assertEqual([s.artifact for s in r.steps], [0, 2])
        self.assertEqual([s.kind for s in r.steps], ["step", "entry"])
        for a in r.artifacts:
            self.assertEqual(data[a.start:a.start + 1], b"<")
            self.assertTrue(data[:a.end].endswith(b">"))

    def test_step_name_does_not_overwrite_artifact_meta(self):
        data = fixtures.trans_xml(name="T1", steps=(("StepName", "Dummy", ""),))
        r = xmlscan.scan(data, repository=False)
        self.assertEqual(r.artifacts[0].meta["name"], "T1")

    def test_absent_field_is_missing_not_empty(self):
        data = b"<transformation><step><name>S</name><type>Dummy</type><sql/></step></transformation>"
        fields = xmlscan.scan(data, repository=False).steps[0].fields
        self.assertEqual(fields["sql"], "")
        self.assertNotIn("custom_sql", fields)

    def test_step_fields_are_whitelisted(self):
        data = (
            b"<transformation><step><name>S</name><type>Dummy</type>"
            b"<description>d</description><GUI><xloc>1</xloc></GUI></step></transformation>"
        )
        fields = xmlscan.scan(data, repository=False).steps[0].fields
        self.assertEqual(set(fields), {"name", "type"})

    def test_nested_step_is_not_a_record(self):
        data = (
            b"<transformation><step><name>Outer</name><type>BlockUntilStepsFinish</type>"
            b"<steps><step><name>Inner</name></step></steps></step></transformation>"
        )
        r = xmlscan.scan(data, repository=False)
        self.assertEqual(len(r.steps), 1)
        self.assertEqual(r.steps[0].fields["name"], "Outer")

    def test_crlf_offsets_are_preserved(self):
        data = fixtures.trans_xml(connections=(("DB", "10.0.0.1"),), crlf=True)
        r = xmlscan.scan(data, repository=False)
        a = r.artifacts[0]
        self.assertEqual(data[a.end:a.end + 2], b"\r\n")
        d = [c for c in r.connections if c.is_definition][0]
        self.assertEqual(data[d.start:d.start + len(b"<connection>")], b"<connection>")
        self.assertEqual(data[d.end - len(b"</connection>"):d.end], b"</connection>")
        self.assertEqual(data[d.end:d.end + 2], b"\r\n")

    def test_empty_element_with_explicit_close_tag(self):
        data = b"<job><name>J</name><job-log-table><connection></connection></job-log-table></job>"
        r = xmlscan.scan(data, repository=False)
        c = r.connections[0]
        self.assertEqual(c.text, "")
        self.assertEqual(data[c.start:c.end], b"<connection></connection>")

    def test_tag_end_handles_attribute_gt(self):
        data = b'<transformation a="x>y"><step/></transformation>'
        r = xmlscan.scan(data, repository=False)
        self.assertEqual(len(r.steps), 1)
        s = r.steps[0]
        self.assertEqual(s.start, data.index(b"<step/>"))
        self.assertEqual(s.end, xmlscan.tag_end(data, s.start))


if __name__ == "__main__":
    unittest.main()
