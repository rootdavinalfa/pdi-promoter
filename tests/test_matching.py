from __future__ import annotations

import unittest

from pdi_promoter import matching, profiles
from tests import helpers

# The 19 real connection names from the sample export, verbatim. ``URS BAKCUP``
# is a real typo in the data and ``CINNAMON_KIT`` has no environment variant.
REAL_NAMES = (
    "DB_Cinnamon",
    "MFGI",
    "MEDALLION_UAT",
    "MFGA",
    "MFGA DEV",
    "MEDALLION",
    "MFGA UAT",
    "MFGI UAT",
    "DWH - DEV",
    "Cinamon_Dev_Backup",
    "URS BAKCUP",
    "LOCAL",
    "CINNAMON_KIT",
    "MEDALLION_DUMMY",
    "NFS_DB",
    "CRS_DEV",
    "MEDALLION DEV",
    "SampleData",
    "AgileBI",
)

# A realistic target list: the clean production names plus the UAT variants
# that keep the MEDALLION/MFGA/MFGI families ambiguous.
REAL_TARGETS = (
    "DB_Cinnamon",
    "MFGI",
    "MFGI_UAT",
    "MFGA",
    "MFGA_UAT",
    "MEDALLION",
    "MEDALLION_UAT",
    "DWH",
    "CINNAMON",
    "URS_Backup",
    "LOCAL",
    "CINNAMON_KIT",
    "NFS_DB",
    "CRS",
    "SampleData",
    "AgileBI",
)


class NormalizeTest(unittest.TestCase):
    def test_normalize_strips_tokens_and_digits(self):
        self.assertEqual(matching.normalize("MEDALLION_UAT2"), "medallion")
        self.assertEqual(matching.normalize("MFGA DEV"), "mfga")
        self.assertNotEqual(matching.normalize("LOCAL"), "")

    def test_empty_result_falls_back_to_lowercased_raw(self):
        self.assertEqual(matching.normalize("LOCAL"), "local")
        self.assertEqual(matching.normalize("dummy"), "dummy")

    def test_every_environment_token_is_dropped(self):
        for token in sorted(matching.ENV_TOKENS):
            self.assertEqual(matching.normalize("DB_%s" % token), "db", token)
            self.assertEqual(matching.normalize(token), token, token)

    def test_separators_collapse_to_single_spaces(self):
        self.assertEqual(matching.normalize("DWH - DEV"), "dwh")
        self.assertEqual(matching.normalize("DB___Cinnamon - UAT"), "db cinnamon")

    def test_real_names_normalize_to_their_bases(self):
        expected = {
            "DB_Cinnamon": "db cinnamon",
            "MFGI": "mfgi",
            "MEDALLION_UAT": "medallion",
            "MFGA": "mfga",
            "MFGA DEV": "mfga",
            "MEDALLION": "medallion",
            "MFGA UAT": "mfga",
            "MFGI UAT": "mfgi",
            "DWH - DEV": "dwh",
            "Cinamon_Dev_Backup": "cinamon",
            "URS BAKCUP": "urs bakcup",
            "LOCAL": "local",
            "CINNAMON_KIT": "cinnamon kit",
            "MEDALLION_DUMMY": "medallion",
            "NFS_DB": "nfs db",
            "CRS_DEV": "crs",
            "MEDALLION DEV": "medallion",
            "SampleData": "sampledata",
            "AgileBI": "agilebi",
        }
        self.assertEqual({name: matching.normalize(name) for name in REAL_NAMES}, expected)


class RankSuggestionsTest(unittest.TestCase):
    def test_exact_and_case_insensitive(self):
        s = matching.rank_suggestions(
            ["CINNAMON_KIT", "dwh dev"], ["CINNAMON_KIT", "Cinnamon Kit", "DWH DEV"])
        self.assertEqual(s["CINNAMON_KIT"].reason, "exact")
        self.assertEqual(s["CINNAMON_KIT"].target, "CINNAMON_KIT")
        self.assertEqual(s["dwh dev"].reason, "variant")
        self.assertEqual(s["dwh dev"].target, "DWH DEV")
        self.assertEqual(s["dwh dev"].score, 1.0)

    def test_variant_ambiguity_leaves_unselected(self):
        s = matching.rank_suggestions(
            ["MEDALLION"], ["MEDALLION", "MEDALLION DEV", "MEDALLION_UAT"])
        self.assertIsNone(s["MEDALLION"].target)
        self.assertEqual(s["MEDALLION"].reason, "ambiguous")
        self.assertIn("MEDALLION_UAT", s["MEDALLION"].candidates)
        self.assertEqual(list(s["MEDALLION"].candidates), sorted(s["MEDALLION"].candidates))

    def test_formatting_only_duplicates_keep_the_exact_match(self):
        s = matching.rank_suggestions(["CINNAMON_KIT"], ["cinnamon kit", "CINNAMON_KIT"])
        self.assertEqual(s["CINNAMON_KIT"].reason, "exact")
        self.assertEqual(s["CINNAMON_KIT"].target, "CINNAMON_KIT")

    def test_single_family_member_is_a_variant(self):
        s = matching.rank_suggestions(["MEDALLION_UAT2"], ["MEDALLION"])
        self.assertEqual(s["MEDALLION_UAT2"].reason, "variant")
        self.assertEqual(s["MEDALLION_UAT2"].target, "MEDALLION")

    def test_fuzzy_reason_is_a_percentage(self):
        s = matching.rank_suggestions(["URS BAKCUP", "AgileBI"], ["URS_Backup", "Agile_BI"])
        self.assertEqual(s["URS BAKCUP"].reason, "fuzzy 90%")
        self.assertEqual(s["URS BAKCUP"].target, "URS_Backup")
        self.assertGreaterEqual(s["URS BAKCUP"].score, 0.84)
        self.assertEqual(s["AgileBI"].reason, "fuzzy 93%")

    def test_fuzzy_ambiguity_when_top_two_are_close(self):
        s = matching.rank_suggestions(["cinnamon"], ["cinnamons", "cinnmon"])
        self.assertIsNone(s["cinnamon"].target)
        self.assertEqual(s["cinnamon"].reason, "ambiguous")
        self.assertEqual(s["cinnamon"].candidates, ("cinnamons", "cinnmon"))

    def test_fuzzy_ambiguity_on_a_tie(self):
        s = matching.rank_suggestions(["sample"], ["samples", "sampled"])
        self.assertIsNone(s["sample"].target)
        self.assertEqual(s["sample"].reason, "ambiguous")

    def test_every_source_gets_an_entry_including_no_candidate(self):
        s = matching.rank_suggestions(["A", "Z"], ["A"])
        self.assertEqual(list(s), ["A", "Z"])
        self.assertEqual(s["A"].reason, "exact")
        self.assertIsNone(s["Z"].target)
        self.assertEqual(s["Z"].reason, "none")
        self.assertEqual(s["Z"].candidates, ())
        self.assertEqual(matching.rank_suggestions([], ["A"]), {})

    def test_real_names_against_the_realistic_targets(self):
        expected = {
            "DB_Cinnamon": ("exact", "DB_Cinnamon"),
            "MFGI": ("ambiguous", None),
            "MEDALLION_UAT": ("ambiguous", None),
            "MFGA": ("ambiguous", None),
            "MFGA DEV": ("ambiguous", None),
            "MEDALLION": ("ambiguous", None),
            "MFGA UAT": ("ambiguous", None),
            "MFGI UAT": ("ambiguous", None),
            "DWH - DEV": ("variant", "DWH"),
            "Cinamon_Dev_Backup": ("fuzzy 93%", "CINNAMON"),
            "URS BAKCUP": ("fuzzy 90%", "URS_Backup"),
            "LOCAL": ("exact", "LOCAL"),
            "CINNAMON_KIT": ("exact", "CINNAMON_KIT"),
            "MEDALLION_DUMMY": ("ambiguous", None),
            "NFS_DB": ("exact", "NFS_DB"),
            "CRS_DEV": ("variant", "CRS"),
            "MEDALLION DEV": ("ambiguous", None),
            "SampleData": ("exact", "SampleData"),
            "AgileBI": ("exact", "AgileBI"),
        }
        s = matching.rank_suggestions(REAL_NAMES, REAL_TARGETS)
        self.assertEqual({name: (s[name].reason, s[name].target) for name in REAL_NAMES},
                         expected)

    def test_variant_families_stay_unselected(self):
        s = matching.rank_suggestions(REAL_NAMES, REAL_TARGETS)
        for family in (("MEDALLION", "MEDALLION DEV", "MEDALLION_DUMMY", "MEDALLION_UAT"),
                       ("MFGA", "MFGA DEV", "MFGA UAT"),
                       ("MFGI", "MFGI UAT")):
            for name in family:
                self.assertEqual(s[name].reason, "ambiguous", name)
                self.assertIsNone(s[name].target, name)


class MappingModelTest(unittest.TestCase):
    def test_bulk_actions(self):
        m = matching.MappingModel(["A", "B", "C"], ["A", "B2"], {"C": "B2"})
        self.assertEqual(m.accept_all_exact(), 1)  # A
        self.assertEqual(m.effective(), {"A": "A", "C": "B2"})
        m.clear()
        self.assertEqual(m.effective(), {"A": "A"})

    def test_rows_show_suggestions_and_usage(self):
        m = matching.MappingModel(["MEDALLION", "A"],
                                  ["MEDALLION", "MEDALLION_UAT", "A"])
        rows = m.rows({"MEDALLION": 3, "A": 1})
        self.assertEqual([(r.source, r.target, r.status, r.reason, r.usage) for r in rows],
                         [("MEDALLION", None, "ambiguous", "ambiguous", 3),
                          ("A", "A", "exact", "exact", 1)])
        self.assertEqual([r.usage for r in m.rows()], [0, 0])

    def test_rows_fuzzy_status_is_the_category_not_the_label(self):
        m = matching.MappingModel(["Cinamon_Dev_Backup"], ["CINNAMON", "DB_Cinnamon"])
        row = m.rows()[0]
        self.assertEqual((row.target, row.status, row.reason),
                         ("CINNAMON", "fuzzy", "fuzzy 93%"))

    def test_set_stores_stub_and_warns(self):
        m = matching.MappingModel(["A"], ["B"])
        self.assertEqual(m.set("A", "B"), [])
        warnings = m.set("A", "MISSING")
        self.assertEqual(len(warnings), 1)
        self.assertIn("MISSING", warnings[0])
        self.assertEqual(m.rules, {"A": "MISSING"})
        self.assertEqual(m.effective(), {"A": "MISSING"})
        self.assertEqual(m.rows()[0].status, "stub")

    def test_explicit_rule_overrides_identity(self):
        m = matching.MappingModel(["A"], ["A", "B"], {"A": "B"})
        self.assertEqual(m.effective(), {"A": "B"})
        self.assertEqual(m.rows()[0].status, "variant")

    def test_effective_never_includes_unmapped_sources(self):
        m = matching.MappingModel(["A", "B", "C"], ["A", "C"])
        self.assertEqual(m.effective(), {"A": "A", "C": "C"})

    def test_accept_all_suggestions_skips_ambiguous_and_explicit(self):
        m = matching.MappingModel(
            ["CINNAMON_KIT", "dwh dev", "MEDALLION", "AgileBI"],
            ["CINNAMON_KIT", "DWH DEV", "MEDALLION", "MEDALLION_UAT", "Agile_BI"],
            {"dwh dev": "DWH DEV"})
        self.assertEqual(m.accept_all_suggestions(), 2)  # CINNAMON_KIT and AgileBI
        self.assertEqual(m.rules, {"dwh dev": "DWH DEV",
                                   "CINNAMON_KIT": "CINNAMON_KIT",
                                   "AgileBI": "Agile_BI"})
        self.assertNotIn("MEDALLION", m.rules)

    def test_clear_drops_every_explicit_rule_including_seeded(self):
        m = matching.MappingModel(["A"], ["A", "B"], {"A": "B"})
        m.clear()
        self.assertEqual(m.rules, {})


class SaveMappingTest(helpers.TempDirTest):
    def test_save_only_touches_selected_profile(self):
        m = matching.MappingModel(["A"], ["B"], {"A": "B"})
        p = profiles.Profile(name="dev2uat")
        self.assertEqual(m.save(p, self.tmp).connection_map, {"A": "B"})

    def test_save_keeps_other_fields_and_sibling_bytes(self):
        profiles.save_profile(profiles.Profile(name="uat2prod", connection_map={"X": "Y"}),
                              self.tmp)
        before = (self.tmp / "uat2prod.json").read_bytes()
        p = profiles.Profile(name="dev2uat", description="keep me", source_env="dev",
                             target_env="uat", extra={"future": {"x": 1}},
                             forbid_patterns=["10.23.30."])
        m = matching.MappingModel(["A", "B"], ["A", "B"], {"B": "A"})
        m.save(p, self.tmp)
        loaded = profiles.load_profile(self.tmp / "dev2uat.json")
        self.assertEqual(loaded.description, "keep me")
        self.assertEqual(loaded.source_env, "dev")
        self.assertEqual(loaded.target_env, "uat")
        self.assertEqual(loaded.forbid_patterns, ["10.23.30."])
        self.assertEqual(loaded.extra, {"future": {"x": 1}})
        self.assertEqual((self.tmp / "uat2prod.json").read_bytes(), before)

    def test_save_writes_explicit_rules_not_identity_fallback(self):
        p = profiles.Profile(name="dev2uat")
        m = matching.MappingModel(["A", "B"], ["A", "B"], {})
        m.save(p, self.tmp)
        self.assertEqual(p.connection_map, {})
        self.assertEqual(profiles.load_profile(self.tmp / "dev2uat.json").connection_map, {})


if __name__ == "__main__":
    unittest.main()
