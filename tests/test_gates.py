from __future__ import annotations

import unittest

from pdi_promoter import document, gates, matching, profiles, targetdict
from pdi_promoter.paths import work_source_dir
from tests import fixtures, helpers


def load_data(tmp, name, data, mode="single"):
    return document.load_source(fixtures.write(tmp, name, data), mode)


class InputGateTest(helpers.TempDirTest):
    def test_same_file_and_same_environment(self):
        src = helpers.make_doc(self.tmp, connections=(("DB", "10.23.30.74"),), name="S")
        tgt = targetdict.load_target(src.path)
        self.assertEqual([f.code for f in gates.check_inputs(src, tgt)],
                         ["same_file", "same_environment"])
        self.assertEqual({f.severity for f in gates.check_inputs(src, tgt)}, {"error"})

    def test_different_files_and_hosts_are_clean(self):
        src = helpers.make_doc(self.tmp, connections=(("DB", "10.23.30.74"),), name="S")
        tgt = helpers.make_target(self.tmp, connections=(("DB", "10.23.20.230"),), name="T")
        self.assertEqual(gates.check_inputs(src, tgt), [])

    def test_same_hosts_in_different_files_warn(self):
        src = helpers.make_doc(self.tmp, connections=(("DB", "10.23.30.74"),), name="S")
        tgt = helpers.make_target(self.tmp, connections=(("OTHER", "10.23.30.74"),), name="T")
        self.assertEqual([f.code for f in gates.check_inputs(src, tgt)], ["same_environment"])

    def test_empty_host_sets_are_not_the_same_environment(self):
        src = helpers.make_doc(self.tmp, connections=(), name="S")
        tgt = helpers.make_target(self.tmp, connections=(("HOSTLESS", ""),), name="T")
        self.assertEqual(gates.check_inputs(src, tgt), [])


class DirectionGateTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        self.src = helpers.make_doc(self.tmp, connections=(("DB", "10.23.30.74"),), name="S")
        self.tgt = helpers.make_target(self.tmp, connections=(("DB", "10.23.10.230"),), name="T")

    def test_matching_prefixes_pass(self):
        p = profiles.Profile(name="dev2uat", expected_source_hosts=["10.23.30."],
                             expected_target_hosts=["10.23.10."])
        self.assertEqual(gates.check_profile_direction(self.src, self.tgt, p), [])

    def test_wrong_source_pattern_lists_expected_and_actual(self):
        p = profiles.Profile(name="uat2prod", source_env="uat", target_env="prod",
                             expected_source_hosts=["10.23.20."],
                             expected_target_hosts=["10.23.10."])
        found = gates.check_profile_direction(self.src, self.tgt, p)
        self.assertEqual([f.code for f in found], ["profile_direction"])
        self.assertEqual(found[0].severity, "error")
        self.assertIn("10.23.20.", found[0].message)
        self.assertIn("10.23.30.74", found[0].message)

    def test_wrong_target_pattern_lists_expected_and_actual(self):
        p = profiles.Profile(name="p", expected_source_hosts=["10.23.30."],
                             expected_target_hosts=["10.23.99."])
        found = gates.check_profile_direction(self.src, self.tgt, p)
        self.assertEqual([f.code for f in found], ["profile_direction"])
        self.assertIn("10.23.99.", found[0].message)
        self.assertIn("10.23.10.230", found[0].message)

    def test_swapped_inputs_are_called_out(self):
        p = profiles.Profile(name="p", expected_source_hosts=["10.23.20."],
                             expected_target_hosts=["10.23.30."])
        found = gates.check_profile_direction(self.src, self.tgt, p)
        self.assertTrue(found)
        self.assertTrue(any("swapped" in f.message for f in found))

    def test_wildcards_and_empty_requirements(self):
        p = profiles.Profile(name="p", expected_source_hosts=["10.23.30.*"],
                             expected_target_hosts=["10.23.10.*"])
        self.assertEqual(gates.check_profile_direction(self.src, self.tgt, p), [])
        self.assertEqual(gates.check_profile_direction(
            self.src, self.tgt, profiles.Profile(name="empty")), [])


class MappingGateTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        self.src = helpers.make_doc(self.tmp, connections=(("DB", "10.23.30.74"),), name="S")
        self.tgt = helpers.make_target(self.tmp, connections=(("DB", "10.23.20.230"),), name="T")
        self.other = helpers.make_target(
            self.tmp, connections=(("OTHER", "10.23.20.231"),), name="T2")

    def test_identity_mapping_passes(self):
        self.assertEqual(gates.check_mapping(
            self.src, self.tgt, {"DB": "DB"}, profiles.Profile(name="p")), [])

    def test_missing_target_blocks_and_names_the_connection(self):
        found = gates.check_mapping(
            self.src, self.other, {"DB": "DB"}, profiles.Profile(name="p"))
        self.assertEqual([f.code for f in found], ["missing_target"])
        self.assertEqual(found[0].connection, "DB")
        self.assertEqual(found[0].severity, "error")
        self.assertIn("DB", found[0].message)

    def test_unmapped_blocks(self):
        found = gates.check_mapping(
            self.src, self.other, {}, profiles.Profile(name="p"))
        self.assertEqual([f.code for f in found], ["unmapped"])
        self.assertEqual(found[0].connection, "DB")

    def test_rule_for_a_source_that_is_not_in_the_document_still_blocks(self):
        # plan_document indexes target.connections[value] for every rule, so a
        # stub rule for an unknown source is still a KeyError waiting to happen.
        found = gates.check_mapping(
            self.src, self.tgt, {"GHOST": "NOWHERE"}, profiles.Profile(name="p"))
        self.assertEqual([(f.code, f.connection) for f in found],
                         [("missing_target", "GHOST")])

    def test_padding_duplicate_rules_cannot_hide_a_missing_value(self):
        # plan_document iterates the raw mapping; normalizing keys must not drop
        # a value that would still be indexed.
        found = gates.check_mapping(
            self.src, self.tgt, {"DB": "NOWHERE", " DB ": "DB"},
            profiles.Profile(name="p"))
        self.assertIn(("missing_target", "DB"), [(f.code, f.connection) for f in found])

    def test_padded_rule_value_is_not_an_exact_target_key(self):
        # plan_document looks the value up verbatim, so " DB " raises even though
        # its stripped form exists.
        found = gates.check_mapping(
            self.src, self.tgt, {"DB": " DB "}, profiles.Profile(name="p"))
        self.assertEqual([(f.code, f.connection) for f in found],
                         [("missing_target", "DB")])

    def test_cross_profile_advisory(self):
        other = profiles.Profile(name="uat2prod", connection_map={"DB": "X"})
        found = gates.check_mapping(
            self.src, self.tgt, {}, profiles.Profile(name="dev2uat"), (other,))
        self.assertEqual([(f.code, f.connection) for f in found],
                         [("cross_profile", "DB")])
        self.assertEqual(found[0].severity, "warning")
        self.assertIn("uat2prod", found[0].message)

    def test_ambiguous_identity_is_a_warning_not_a_blocker(self):
        src = helpers.make_doc(self.tmp, connections=(("MEDALLION", "10.23.30.1"),), name="AS")
        tgt = helpers.make_target(
            self.tmp, connections=(("MEDALLION", "10.23.20.1"),
                                    ("MEDALLION_UAT", "10.23.20.2")), name="AT")
        effective = matching.MappingModel(src.names_defined(), tgt.names()).effective()
        found = gates.check_mapping(src, tgt, effective, profiles.Profile(name="p"))
        self.assertEqual([f.code for f in found], ["ambiguous_identity"])
        self.assertEqual(found[0].severity, "warning")
        self.assertEqual(found[0].connection, "MEDALLION")
        self.assertIn("same name", found[0].message)
        self.assertIn("MEDALLION_UAT", found[0].message)
        self.assertFalse([f for f in found if f.severity == "error"])

    def test_explicit_identity_rule_silences_the_ambiguity_warning(self):
        src = helpers.make_doc(self.tmp, connections=(("MEDALLION", "10.23.30.1"),), name="AS")
        tgt = helpers.make_target(
            self.tmp, connections=(("MEDALLION", "10.23.20.1"),
                                    ("MEDALLION_UAT", "10.23.20.2")), name="AT")
        p = profiles.Profile(name="p", connection_map={"MEDALLION": "MEDALLION"})
        self.assertEqual(gates.check_mapping(src, tgt, dict(p.connection_map), p), [])

    def test_source_orphan_reference_is_blocked(self):
        src = helpers.make_doc(self.tmp, connections=(("DB", "10.23.30.74"),),
                                steps=(("SQL", "TableInput", "GHOST"),), name="SO")
        found = gates.check_mapping(
            src, self.tgt, {"DB": "DB"}, profiles.Profile(name="p"))
        self.assertEqual([(f.code, f.connection) for f in found],
                         [("source_orphan", "GHOST")])
        self.assertEqual(found[0].severity, "error")

    def test_target_orphan_reference_is_blocked(self):
        path = fixtures.write(self.tmp, "TO.xml", fixtures.trans_xml(
            name="TO", connections=(("DB", "10.23.20.1"),),
            steps=(("SQL", "TableInput", "GHOST"),)))
        tgt = targetdict.load_target(path)
        found = gates.check_mapping(
            self.src, tgt, {"DB": "DB"}, profiles.Profile(name="p"))
        self.assertEqual([(f.code, f.connection) for f in found],
                         [("target_orphan", "GHOST")])

    def test_padded_names_are_not_phantom_orphans(self):
        # references() keeps " DB " verbatim; plan_document strips it. The gate
        # must strip both sides or it reports an orphan the rewriter handles.
        src = helpers.make_doc(self.tmp, connections=(("DB", "10.23.30.74"),),
                                steps=(("SQL", "TableInput", " DB "),), name="PS")
        self.assertEqual(gates.check_mapping(
            src, self.tgt, {"DB": "DB"}, profiles.Profile(name="p")), [])

    def test_padded_definition_is_not_a_phantom_unmapped(self):
        src = helpers.make_doc(self.tmp, connections=((" DB ", "10.23.30.74"),), name="PD")
        self.assertEqual(gates.check_mapping(
            src, self.tgt, {" DB ": "DB"}, profiles.Profile(name="p")), [])

    def test_padded_definition_with_no_raw_target_name_is_unmapped(self):
        # effective() and plan_document key on raw names: " DB " is not "DB",
        # so without an explicit rule this definition is left on the dev host.
        src = helpers.make_doc(self.tmp, connections=((" DB ", "10.23.30.74"),), name="PDU")
        found = gates.check_mapping(src, self.tgt, {}, profiles.Profile(name="p"))
        self.assertEqual([(f.code, f.connection) for f in found],
                         [("unmapped", " DB ")])
        self.assertEqual(found[0].severity, "error")
        self.assertIn("' DB '", found[0].message)
        self.assertIn("different padding", found[0].message)


class LeakGateTest(unittest.TestCase):
    def test_finds_pattern_without_the_surrounding_bytes(self):
        fragment = (b"<connection><username>pentaho</username>"
                    b"<password>Encrypted 2be98afc</password>"
                    b"<server>10.23.30.74</server></connection>")
        found = gates.check_leaks([("t:/d/a", fragment)], ["10.23.30.74"])
        self.assertEqual([f.code for f in found], ["dev_leak"])
        self.assertEqual(found[0].artifact, "t:/d/a")
        self.assertEqual(found[0].severity, "error")
        self.assertIn("10.23.30.74", found[0].message)
        self.assertIn("t:/d/a", found[0].message)
        self.assertNotIn("Encrypted", found[0].message)
        self.assertNotIn("2be98afc", found[0].message)
        self.assertNotIn("pentaho", found[0].message)

    def test_clean_fragments_and_empty_patterns(self):
        found = gates.check_leaks(
            [("a", b"<server>10.23.20.230</server>")], ["10.23.30.74", "appcnndev"])
        self.assertEqual(found, [])
        self.assertEqual(gates.check_leaks([("a", b"10.23.30.74")], []), [])
        self.assertEqual(gates.check_leaks([], ["10.23.30.74"]), [])

    def test_one_finding_per_artifact_and_pattern(self):
        found = gates.check_leaks(
            [("a", b"10.23.30.74 10.23.30.74"), ("b", b"appcnndev")],
            ["10.23.30.74", "appcnndev"])
        self.assertEqual(len(found), 2)
        self.assertEqual({f.artifact for f in found}, {"a", "b"})
        self.assertEqual(gates.check_leaks(
            [("a", b"10.23.30.74")], ["10.23.30.74", "10.23.30.74"]),
            gates.check_leaks([("a", b"10.23.30.74")], ["10.23.30.74"]))

    def test_match_is_case_insensitive(self):
        found = gates.check_leaks([("a", b"AppCnndev")], ["appcnndev"])
        self.assertEqual([f.code for f in found], ["dev_leak"])


class SqlSchemaGateTest(helpers.TempDirTest):
    def test_source_schema_in_sql_is_a_warning(self):
        src = helpers.make_doc(self.tmp, sql="SELECT * FROM cinnamon_dev.users", name="SQL")
        found = gates.check_sql_schemas(src)
        self.assertEqual([f.code for f in found], ["sql_schema"])
        self.assertEqual(found[0].severity, "warning")
        self.assertIn("cinnamon_dev.users", found[0].message)
        self.assertEqual(found[0].artifact, "transformation:/d/SQL")

    def test_custom_sql_is_scanned_too(self):
        data = fixtures.trans_xml(name="C", sql="SELECT * FROM cinnamon_uat.users")
        data = data.replace(b"<sql>", b"<custom_sql>").replace(b"</sql>", b"</custom_sql>")
        src = load_data(self.tmp, "C.xml", data)
        self.assertEqual([f.code for f in gates.check_sql_schemas(src)], ["sql_schema"])

    def test_one_finding_per_artifact_naming_every_token(self):
        src = helpers.make_doc(
            self.tmp, sql="SELECT * FROM a_dev.t1 JOIN b_uat.t2", name="Multi")
        found = gates.check_sql_schemas(src)
        self.assertEqual(len(found), 1)
        self.assertIn("a_dev.t1", found[0].message)
        self.assertIn("b_uat.t2", found[0].message)

    def test_clean_or_absent_sql_is_silent(self):
        clean = helpers.make_doc(self.tmp, sql="SELECT * FROM cinnamon_testing.users",
                                  name="Clean")
        self.assertEqual(gates.check_sql_schemas(clean), [])
        no_steps = helpers.make_doc(self.tmp, connections=(), name="NoSteps")
        self.assertEqual(gates.check_sql_schemas(no_steps), [])


class SchedulePathGateTest(helpers.TempDirTest):
    def test_absent_or_empty_setting_is_silent(self):
        src = helpers.make_doc(self.tmp, directory="/repo/Schedule/Job", name="S")
        self.assertEqual(gates.check_schedule_paths(src, profiles.Profile(name="p")), [])
        self.assertEqual(gates.check_schedule_paths(
            src, profiles.Profile(name="p", extra={"scheduled_paths": []})), [])

    def test_directory_under_a_scheduled_path_passes(self):
        src = helpers.make_doc(self.tmp, directory="/repo/Schedule/Job", name="S")
        p = profiles.Profile(name="p", extra={"scheduled_paths": ["/repo/Schedule"]})
        self.assertEqual(gates.check_schedule_paths(src, p), [])

    def test_moved_directory_warns(self):
        src = helpers.make_doc(self.tmp, directory="/repo/Moved/Job", name="S")
        p = profiles.Profile(name="p", extra={"scheduled_paths": ["/repo/Schedule"]})
        found = gates.check_schedule_paths(src, p)
        self.assertEqual([f.code for f in found], ["schedule_path"])
        self.assertEqual(found[0].severity, "warning")
        self.assertIn("/repo/Moved/Job", found[0].message)
        self.assertIn("/repo/Schedule", found[0].message)

    def test_prefix_without_a_separator_is_not_under(self):
        src = helpers.make_doc(self.tmp, directory="/repo/ScheduleX", name="S")
        p = profiles.Profile(name="p", extra={"scheduled_paths": ["/repo/Schedule"]})
        self.assertEqual([f.code for f in gates.check_schedule_paths(src, p)],
                         ["schedule_path"])

    def test_root_directory_is_left_to_the_artifact_gate(self):
        src = helpers.make_doc(self.tmp, directory="/", name="Root")
        p = profiles.Profile(name="p", extra={"scheduled_paths": ["/repo/Schedule"]})
        self.assertEqual(gates.check_schedule_paths(src, p), [])


class ArtifactGateTest(helpers.TempDirTest):
    def setUp(self):
        super().setUp()
        data = fixtures.repo_xml(
            transformations=[fixtures.trans_xml(name="OS_HEADER", directory="/d")],
            jobs=[fixtures.job_xml(name="OS_HEADER", directory="/d"),
                  fixtures.job_xml(name="OTHER", directory="")])
        self.doc = load_data(self.tmp, "r.xml", data, "repository")

    def test_duplicate_name_and_missing_directory_warn(self):
        found = gates.check_artifacts(self.doc)
        self.assertEqual([f.code for f in found], ["duplicate_name", "missing_directory"])
        self.assertEqual({f.severity for f in found}, {"warning"})
        self.assertIn("OS_HEADER", found[0].message)
        self.assertIn("OTHER", found[1].message)

    def test_outside_root_comes_before_the_other_warnings(self):
        found = gates.check_artifacts(self.doc, "/other")
        self.assertEqual([f.code for f in found],
                         ["outside_root", "outside_root",
                          "duplicate_name", "missing_directory"])
        self.assertIn("/other", found[0].message)

    def test_root_that_contains_the_directories_is_clean(self):
        self.assertEqual([f.code for f in gates.check_artifacts(self.doc, "/")],
                         ["duplicate_name", "missing_directory"])
        self.assertEqual([f.code for f in gates.check_artifacts(self.doc, "/d")],
                         ["duplicate_name", "missing_directory"])

    def test_distinct_artifacts_are_clean(self):
        data = fixtures.repo_xml(
            transformations=[fixtures.trans_xml(name="A", directory="/d")],
            jobs=[fixtures.job_xml(name="B", directory="/d")])
        doc = load_data(self.tmp, "clean.xml", data, "repository")
        self.assertEqual(gates.check_artifacts(doc), [])
        self.assertEqual(gates.check_artifacts(doc, "/"), [])
        self.assertEqual([f.code for f in gates.check_artifacts(doc, "/other")],
                         ["outside_root", "outside_root"])


class AuditTest(helpers.TempDirTest):
    def test_statuses_usage_presence_and_notes(self):
        src_data = fixtures.repo_xml(
            transformations=[
                fixtures.trans_xml(
                    name="One", directory="/d",
                    connections=(("MEDALLION", "10.23.30.1"),
                                 ("DB_Cinnamon", "10.23.30.74")),
                    steps=(("SQL", "TableInput", "MEDALLION"),)),
                fixtures.trans_xml(
                    name="Two", directory="/d2",
                    connections=(("LOCAL", "localhost"), ("MYSTERY", "10.1.1.1")),
                    steps=(("SQL", "TableInput", " DB_Cinnamon "),)),
            ],
            jobs=[fixtures.job_xml(
                name="J", directory="/j", connections=(("MFGA", "10.23.30.2"),))])
        src = load_data(self.tmp, "audit-src.xml", src_data, "repository")
        tgt_data = fixtures.repo_xml(
            transformations=[fixtures.trans_xml(
                name="TOne",
                connections=(("MEDALLION_UAT", "10.23.20.1"),
                             ("DB_Cinnamon", "10.23.20.74"),
                             ("LOCAL", "localhost")))],
            jobs=[fixtures.job_xml(
                name="TJ", connections=(("MFGA", "10.23.20.2"),))])
        tgt = targetdict.load_target(fixtures.write(self.tmp, "audit-tgt.xml", tgt_data))

        rows = gates.audit(src, tgt, profiles.Profile(
            name="p", connection_map={"MEDALLION": "MEDALLION_UAT"}))
        self.assertEqual([r.connection for r in rows],
                         ["MEDALLION", "DB_Cinnamon", "LOCAL", "MYSTERY", "MFGA"])
        by = {r.connection: r for r in rows}
        self.assertEqual(by["MEDALLION"].status, "renamed")
        self.assertTrue(by["MEDALLION"].target_present)
        self.assertIn("MEDALLION_UAT", by["MEDALLION"].note)
        self.assertEqual(by["DB_Cinnamon"].status, "identical")
        self.assertEqual(by["DB_Cinnamon"].source_usage, 2)
        self.assertEqual(by["LOCAL"].status, "identical")
        self.assertEqual(by["MFGA"].status, "identical")
        self.assertEqual(by["MYSTERY"].status, "unmapped")
        self.assertFalse(by["MYSTERY"].target_present)
        self.assertTrue(by["MYSTERY"].note)

    def test_ambiguous_identity_is_noted(self):
        src = helpers.make_doc(self.tmp, connections=(("MEDALLION", "10.23.30.1"),), name="AS")
        tgt = helpers.make_target(
            self.tmp, connections=(("MEDALLION", "10.23.20.1"),
                                    ("MEDALLION_UAT", "10.23.20.2")), name="AT")
        rows = gates.audit(src, tgt, profiles.Profile(name="p"))
        self.assertEqual(rows[0].status, "identical")
        self.assertTrue(rows[0].target_present)
        self.assertIn("ambiguous", rows[0].note)

    def test_missing_rule_target_is_reported_as_unmapped(self):
        src = helpers.make_doc(self.tmp, connections=(("DB", "10.23.30.74"),), name="AS")
        tgt = helpers.make_target(self.tmp, connections=(("OTHER", "10.23.20.1"),), name="AT")
        rows = gates.audit(src, tgt, profiles.Profile(
            name="p", connection_map={"DB": "NOWHERE"}))
        self.assertEqual(rows[0].status, "unmapped")
        self.assertFalse(rows[0].target_present)
        self.assertIn("NOWHERE", rows[0].note)

    def test_padded_definition_without_a_raw_target_name_is_unmapped(self):
        src = helpers.make_doc(self.tmp, connections=((" DB ", "10.23.30.74"),), name="AP")
        tgt = helpers.make_target(self.tmp, connections=(("DB", "10.23.20.1"),), name="AT")
        rows = gates.audit(src, tgt, profiles.Profile(name="p"))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].connection, " DB ")
        self.assertEqual(rows[0].status, "unmapped")
        self.assertFalse(rows[0].target_present)
        self.assertIn("padding", rows[0].note)


class RealExportGateTest(unittest.TestCase):
    """The measured 67 MB export, used as both source and target."""

    @classmethod
    def setUpClass(cls):
        path = work_source_dir() / "dev_export_repository.xml"
        if not path.is_file():
            raise unittest.SkipTest("%s is not present" % path)
        cls.src = document.load_source(path, "repository")
        cls.tgt = targetdict.load_target(path)

    def test_artifact_warnings_are_only_the_eight_duplicate_pairs(self):
        found = gates.check_artifacts(self.src)
        self.assertEqual(len(found), 8)
        self.assertEqual({f.code for f in found}, {"duplicate_name"})
        self.assertEqual({f.severity for f in found}, {"warning"})
        self.assertTrue(any("OS_HEADER" in f.message for f in found))

    def test_identity_mapping_has_no_blockers(self):
        p = profiles.Profile(
            name="dev2uat",
            connection_map={name: name for name in self.src.names_defined()})
        self.assertEqual(
            gates.check_mapping(self.src, self.tgt, dict(p.connection_map), p), [])

    def test_ambiguous_names_warn_without_blocking(self):
        # The sample really has MEDALLION / MEDALLION_UAT / MEDALLION DEV and
        # the MFGA/MFGI families, so the ambiguity warning has real fuel.
        p = profiles.Profile(name="dev2uat")
        effective = matching.MappingModel(
            self.src.names_defined(), self.tgt.names()).effective()
        found = gates.check_mapping(self.src, self.tgt, effective, p)
        self.assertTrue(found)
        self.assertEqual({f.code for f in found}, {"ambiguous_identity"})
        self.assertEqual({f.severity for f in found}, {"warning"})
        self.assertIn("MEDALLION", {f.connection for f in found})

    def test_sql_and_direction_are_clean(self):
        self.assertEqual(gates.check_sql_schemas(self.src), [])
        p = profiles.Profile(name="dev2uat", expected_source_hosts=["10.23.30."])
        self.assertEqual(gates.check_profile_direction(self.src, self.tgt, p), [])

    def test_inputs_guard_sees_the_same_file(self):
        self.assertEqual([f.code for f in gates.check_inputs(self.src, self.tgt)],
                         ["same_file", "same_environment"])

    def test_audit_covers_all_nineteen_names(self):
        rows = gates.audit(self.src, self.tgt, profiles.Profile(name="dev2uat"))
        self.assertEqual(len(rows), 19)
        self.assertEqual({r.status for r in rows}, {"identical"})
        self.assertTrue(all(r.target_present for r in rows))
        self.assertTrue(all(r.source_usage > 0 for r in rows))

    def test_leaks_on_a_real_fragment(self):
        definition = next(d for d in self.src.definitions()
                          if d.host.startswith("10.23.30."))
        span = self.src.scan.artifacts[definition.artifact]
        label = self.src.artifact_key(definition.artifact).label()
        fragment = self.src.data[span.start:span.end]
        self.assertEqual(gates.check_leaks([(label, fragment)], ["192.0.2."]), [])
        found = gates.check_leaks([(label, fragment)], ["10.23.30."])
        self.assertEqual([f.code for f in found], ["dev_leak"])
        self.assertEqual(found[0].artifact, label)
        self.assertNotIn("Encrypted", found[0].message)


if __name__ == "__main__":
    unittest.main()
