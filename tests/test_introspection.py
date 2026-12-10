from __future__ import annotations

import datetime
import unittest

from pdi_promoter import document, introspection
from pdi_promoter.model import ArtifactKey
from tests import fixtures, helpers


def _trans_xml(name="T1", directory="/d", steps=()):
    """A transformation with arbitrary step fields (the shared fixture only writes SQL)."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<transformation>",
        "  <info>",
        "    <name>%s</name>" % name,
        "    <directory>%s</directory>" % directory,
        "  </info>",
    ]
    for fields in steps:
        lines.append("  <step>")
        for key, value in fields.items():
            lines.append("    <%s>%s</%s>" % (key, value, key))
        lines.append("  </step>")
    lines.append("</transformation>")
    return "\n".join(lines).encode("utf-8")


class TablesFromSqlTest(unittest.TestCase):
    def test_sql_extraction(self):
        tables, dyn = introspection.tables_from_sql(
            "SELECT * FROM conv_log_job a JOIN `AMS.CORRESPONDANT` b ON 1=1 "
            "WHERE x IN (SELECT id FROM ${TABLENAME}) AND y < 3")
        self.assertEqual(tables, ["conv_log_job", "AMS.CORRESPONDANT", "${TABLENAME}"])
        self.assertEqual(dyn, 1)

    def test_subquery_paren_skipped(self):
        tables, _ = introspection.tables_from_sql("SELECT * FROM (SELECT 1 FROM inner_t) z")
        self.assertEqual(tables, ["inner_t"])

    def test_brackets_and_double_quotes_kept_whole(self):
        tables, _ = introspection.tables_from_sql(
            'SELECT * FROM [CNDAILY].[dbo].CUSTOMER c JOIN "AMS"."CORRESPONDANT" x ON 1=1')
        self.assertEqual(tables, ["[CNDAILY].[dbo].CUSTOMER", "AMS.CORRESPONDANT"])

    def test_placeholder_is_kept_verbatim(self):
        tables, dyn = introspection.tables_from_sql(
            "SELECT * FROM <table> JOIN CONV_${FILECODE} f ON 1=1")
        self.assertEqual(tables, ["<table>", "CONV_${FILECODE}"])
        self.assertEqual(dyn, 1)

    def test_duplicates_deduped_and_dynamic_counted_once(self):
        tables, dyn = introspection.tables_from_sql("SELECT * FROM ${X} JOIN ${X} ON 1=1")
        self.assertEqual(tables, ["${X}"])
        self.assertEqual(dyn, 1)

    def test_no_source_or_join_yields_nothing(self):
        self.assertEqual(introspection.tables_from_sql("SELECT 1"), ([], 0))
        self.assertEqual(introspection.tables_from_sql(""), ([], 0))

    def test_line_comments_are_not_tables(self):
        tables, _ = introspection.tables_from_sql(
            "SELECT * FROM real_t -- GET issue DATE FROM phantom\nJOIN other_t o ON 1=1")
        self.assertEqual(tables, ["real_t", "other_t"])

    def test_block_comments_are_not_tables(self):
        tables, dyn = introspection.tables_from_sql(
            "SELECT * FROM real_t /* inner join dead_t on 1=1 */ WHERE x=1")
        self.assertEqual(tables, ["real_t"])
        self.assertEqual(dyn, 0)

    def test_multiline_block_comments_are_not_tables(self):
        tables, _ = introspection.tables_from_sql(
            "SELECT * FROM real_t /*\nJOIN dead_t ON 1=1\nJOIN dead_u ON 1=1\n*/"
            " JOIN live_t l ON 1=1")
        self.assertEqual(tables, ["real_t", "live_t"])


class ExecSqlDirectionTest(unittest.TestCase):
    def test_execsql_direction(self):
        self.assertEqual(introspection.execsql_direction("TRUNCATE t"), "output")
        self.assertEqual(introspection.execsql_direction("  -- c\n DELETE FROM t"), "input")
        self.assertEqual(introspection.execsql_direction("INSERT INTO t VALUES (1)"), "output")

    def test_case_and_verb_coverage(self):
        self.assertEqual(introspection.execsql_direction("delete from t"), "input")
        self.assertEqual(introspection.execsql_direction("update t set x = 1"), "input")
        self.assertEqual(introspection.execsql_direction("select * from t"), "input")
        self.assertEqual(introspection.execsql_direction("truncate table t"), "output")

    def test_unknown_verb_has_no_direction(self):
        self.assertEqual(introspection.execsql_direction("DROP TABLE t"), "unknown")
        self.assertEqual(introspection.execsql_direction("-- only a comment"), "unknown")
        self.assertEqual(introspection.execsql_direction(""), "unknown")

    def test_block_comment_before_verb_is_stripped(self):
        self.assertEqual(introspection.execsql_direction("/* c */ DELETE FROM t"), "input")
        self.assertEqual(
            introspection.execsql_direction("/* multi\nline */\nTRUNCATE TABLE t"),
            "output")


class IntrospectionTest(helpers.TempDirTest):
    def inventory(self, transformations=(), jobs=()):
        data = fixtures.repo_xml(transformations=list(transformations), jobs=list(jobs))
        doc = document.load_source(fixtures.write(self.tmp, "repo.xml", data), "repository")
        return introspection.build_inventory(doc)

    def test_tableoutput_and_eval(self):
        data = fixtures.job_xml(entries=[
            {"type": "EVAL_TABLE_CONTENT", "name": "E", "connection": "DB", "is_custom_sql": "Y", "custom_sql": "SELECT * FROM conv_10pihak_schedule"},
            {"type": "TRANS", "name": "call", "transname": "T1", "directory": "${Internal.Entry.Current.Directory}"},
        ], connections=(("DB", "10.23.30.74"),))
        document.load_source(fixtures.write(self.tmp, "j.kjb", data), "single")
        inv = introspection.build_inventory(document.load_source(
            fixtures.write(self.tmp, "r.xml", fixtures.repo_xml(
                jobs=[data], transformations=[fixtures.trans_xml()])), "repository"))
        self.assertEqual(inv.rows[1].schedule_name, "J1")
        self.assertEqual(inv.rows[1].inputs, ("conv_10pihak_schedule",))
        self.assertEqual(inv.rows[0].outputs, ())

    def test_every_step_type_lands_in_its_direction(self):
        steps = [
            {"name": "in", "type": "TableInput", "sql": "SELECT * FROM in_a a JOIN in_b b ON 1=1"},
            {"name": "in2", "type": "TableInput", "table": "in_c"},
            {"name": "out", "type": "TableOutput", "table": "out_a"},
            {"name": "ins", "type": "InsertUpdate", "table": "out_b"},
            {"name": "upd", "type": "Update", "table": "out_c"},
            {"name": "del", "type": "Delete", "table": "out_d"},
            {"name": "ex1", "type": "ExecSQL", "sql": "DELETE FROM in_d WHERE x = 1"},
            {"name": "ex2", "type": "ExecSQL", "sql": "-- set flag\nUPDATE in_e SET flag = 2"},
            {"name": "ex3", "type": "ExecSQL", "sql": "TRUNCATE TABLE out_e"},
            {"name": "ex4", "type": "ExecSQL", "sql": "INSERT INTO out_f VALUES (1)"},
            {"name": "ex5", "type": "ExecSQL", "sql": "DROP TABLE out_x"},
        ]
        inv = self.inventory(transformations=[_trans_xml(steps=steps)])
        row = inv.rows[0]
        self.assertEqual(row.inputs, ("in_a", "in_b", "in_c", "in_d", "in_e"))
        self.assertEqual(row.outputs, ("out_a", "out_b", "out_c", "out_d", "out_e", "out_f"))
        self.assertEqual(row.steps, 11)
        self.assertEqual(row.key, ArtifactKey("transformation", "/d", "T1"))
        self.assertEqual(row.termination_name, "T1")
        self.assertEqual(row.schedule_name, "T1")
        self.assertEqual(row.directory, "/d")
        self.assertEqual(inv.steps_scanned, 11)
        self.assertEqual(inv.distinct_tables, 11)
        self.assertEqual(inv.distinct_inputs, 5)
        self.assertEqual(inv.distinct_outputs, 6)
        self.assertEqual(inv.dynamic_count, 0)
        stamp = datetime.datetime.fromisoformat(inv.scanned_at)
        self.assertEqual(stamp.utcoffset(), datetime.timedelta(0))

    def test_job_sql_entry_uses_execsql_rules(self):
        job = fixtures.job_xml(entries=[
            {"type": "SQL", "name": "del", "sql": "delete from job_t where x = 1"},
            {"type": "SQL", "name": "ins", "sql": "insert into job_out values (1)"},
        ])
        inv = self.inventory(jobs=[job])
        self.assertEqual(inv.rows[0].inputs, ("job_t",))
        self.assertEqual(inv.rows[0].outputs, ("job_out",))

    def test_eval_table_content_tablename_when_not_custom(self):
        job = fixtures.job_xml(entries=[
            {"type": "EVAL_TABLE_CONTENT", "name": "E", "is_custom_sql": "N",
             "tablename": "conv_sched", "custom_sql": "SELECT * FROM ignored_t"},
        ])
        inv = self.inventory(jobs=[job])
        self.assertEqual(inv.rows[0].inputs, ("conv_sched",))

    def test_duplicates_deduped_across_steps(self):
        steps = [
            {"name": "a", "type": "TableInput", "sql": "SELECT * FROM t"},
            {"name": "b", "type": "TableInput", "sql": "SELECT * FROM t JOIN u ON 1=1"},
            {"name": "c", "type": "TableOutput", "table": "u"},
        ]
        inv = self.inventory(transformations=[_trans_xml(steps=steps)])
        self.assertEqual(inv.rows[0].inputs, ("t", "u"))
        self.assertEqual(inv.rows[0].outputs, ("u",))
        self.assertEqual(inv.distinct_tables, 2)

    def test_dynamic_identifiers_stay_visible(self):
        steps = [
            {"name": "in", "type": "TableInput",
             "sql": "SELECT * FROM ${TABLENAME} JOIN CONV_${FILECODE} f ON 1=1"},
            {"name": "out", "type": "TableOutput", "table": "tmp_?"},
        ]
        inv = self.inventory(transformations=[_trans_xml(steps=steps)])
        self.assertEqual(inv.rows[0].inputs, ("${TABLENAME}", "CONV_${FILECODE}"))
        self.assertEqual(inv.rows[0].outputs, ("tmp_?",))
        self.assertEqual(inv.rows[0].dynamic, 3)
        self.assertEqual(inv.dynamic_count, 3)

    def test_schedule_names_are_sorted_and_deduped(self):
        trans = _trans_xml("T1")
        j1 = fixtures.job_xml(name="J1", entries=[
            {"type": "TRANS", "name": "c1", "transname": "T1", "directory": "/d"}])
        j2 = fixtures.job_xml(name="J2", entries=[
            {"type": "TRANS", "name": "c2", "transname": "T1", "directory": "${Internal.Entry.Current.Directory}"}])
        j3 = fixtures.job_xml(name="J3", entries=[
            {"type": "TRANS", "name": "c3", "transname": "T1", "directory": "/other"}])
        inv = self.inventory(transformations=[trans], jobs=[j2, j1, j3])
        # T1 is unique repository-wide, so J3's directory mismatch still links.
        self.assertEqual(inv.rows[0].schedule_name, "J1, J2, J3")
        self.assertEqual(inv.rows[1].schedule_name, "J2")
        self.assertEqual(inv.rows[2].schedule_name, "J1")
        self.assertEqual(inv.rows[3].schedule_name, "J3")

    def test_placeholder_resolves_to_job_directory(self):
        transformations = [_trans_xml("T1", "/a"), _trans_xml("T1", "/b")]
        job = fixtures.job_xml(name="J1", directory="/a", entries=[
            {"type": "TRANS", "name": "c", "transname": "T1",
             "directory": "${Internal.Entry.Current.Directory}"}])
        inv = self.inventory(transformations=transformations, jobs=[job])
        self.assertEqual(inv.rows[0].schedule_name, "J1")
        self.assertEqual(inv.rows[1].schedule_name, "T1")

    def test_explicit_entry_directory_is_honoured(self):
        transformations = [_trans_xml("T1", "/entry"), _trans_xml("T1", "/job")]
        explicit = fixtures.job_xml(name="J1", directory="/job", entries=[
            {"type": "TRANS", "name": "c", "transname": "T1", "directory": "/entry"}])
        placeholder = fixtures.job_xml(name="J2", directory="/job", entries=[
            {"type": "TRANS", "name": "c", "transname": "T1",
             "directory": "${Internal.Entry.Current.Directory}"}])
        inv = self.inventory(transformations=transformations, jobs=[explicit, placeholder])
        self.assertEqual(inv.rows[0].schedule_name, "J1")
        self.assertEqual(inv.rows[1].schedule_name, "J2")

    def test_duplicate_name_not_linked_across_directories(self):
        transformations = [_trans_xml("T1", "/a"), _trans_xml("T1", "/b")]
        job = fixtures.job_xml(name="J1", directory="/c", entries=[
            {"type": "TRANS", "name": "c", "transname": "T1",
             "directory": "${Internal.Entry.Current.Directory}"}])
        inv = self.inventory(transformations=transformations, jobs=[job])
        self.assertEqual(inv.rows[0].schedule_name, "T1")
        self.assertEqual(inv.rows[1].schedule_name, "T1")

    def test_unique_name_in_a_different_directory_is_linked(self):
        trans = _trans_xml("T1", "/real")
        job = fixtures.job_xml(name="J1", directory="/job", entries=[
            {"type": "TRANS", "name": "c", "transname": "T1", "directory": "/stale"}])
        inv = self.inventory(transformations=[trans], jobs=[job])
        self.assertEqual(inv.rows[0].schedule_name, "J1")

    def test_uninvoked_transformation_keeps_own_name(self):
        inv = self.inventory(transformations=[_trans_xml("T9")])
        self.assertEqual(inv.rows[0].schedule_name, "T9")

    def test_nested_lookup_table_is_an_output(self):
        data = (b"<transformation><info><name>T1</name><directory>/d</directory></info>"
                b"<step><name>U</name><type>Update</type>"
                b"<lookup><table>out_t</table></lookup></step></transformation>")
        doc = document.load_source(fixtures.write(self.tmp, "t.ktr", data), "single")
        inv = introspection.build_inventory(doc)
        self.assertEqual(inv.rows[0].outputs, ("out_t",))

    def test_nested_table_outside_lookup_is_ignored(self):
        data = (b"<transformation><info><name>T1</name><directory>/d</directory></info>"
                b"<step><name>U</name><type>Update</type>"
                b"<other><table>not_an_output</table></other></step></transformation>")
        doc = document.load_source(fixtures.write(self.tmp, "t.ktr", data), "single")
        inv = introspection.build_inventory(doc)
        self.assertEqual(inv.rows[0].outputs, ())

    def test_execsql_block_comment_does_not_drop_its_table(self):
        steps = [
            {"name": "in", "type": "ExecSQL",
             "sql": "/* cleanup */ DELETE FROM in_t WHERE x = 1"},
            {"name": "out", "type": "ExecSQL",
             "sql": "/* multi\nline */\nTRUNCATE TABLE out_t"},
        ]
        inv = self.inventory(transformations=[_trans_xml(steps=steps)])
        self.assertEqual(inv.rows[0].inputs, ("in_t",))
        self.assertEqual(inv.rows[0].outputs, ("out_t",))

    def test_rows_follow_document_order(self):
        inv = self.inventory(
            transformations=[_trans_xml("T2"), _trans_xml("T1")],
            jobs=[fixtures.job_xml()],
        )
        self.assertEqual([row.termination_name for row in inv.rows], ["T2", "T1", "J1"])


if __name__ == "__main__":
    unittest.main()
