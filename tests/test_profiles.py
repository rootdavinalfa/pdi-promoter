from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

from pdi_promoter import document, paths, profiles, settings
from tests import fixtures, helpers


class ProfileTest(helpers.TempDirTest):
    def test_round_trip_preserves_unknown_fields(self):
        p = profiles.Profile(name="dev2uat", source_env="dev", target_env="uat",
                             connection_map={"A": "B"}, extra={"future": {"x": 1}})
        profiles.save_profile(p, self.tmp)
        loaded = profiles.load_profile(self.tmp / "dev2uat.json")
        self.assertEqual(loaded.name, "dev2uat")
        self.assertEqual(loaded.connection_map, {"A": "B"})
        self.assertEqual(loaded.extra, {"future": {"x": 1}})

    def test_extra_survives_a_second_save(self):
        profiles.save_profile(
            profiles.Profile(name="dev2uat", extra={"future": {"x": 1}}), self.tmp)
        loaded = profiles.load_profile(self.tmp / "dev2uat.json")
        loaded.connection_map = {"A": "B"}
        profiles.save_profile(loaded, self.tmp)
        again = profiles.load_profile(self.tmp / "dev2uat.json")
        self.assertEqual(again.extra, {"future": {"x": 1}})
        self.assertEqual(again.connection_map, {"A": "B"})

    def test_null_patterns_stay_none_after_save(self):
        profiles.save_profile(profiles.Profile(name="a"), self.tmp)
        saved = json.loads((self.tmp / "a.json").read_text("utf-8"))
        self.assertIsNone(saved["forbid_patterns"])
        loaded = profiles.load_profile(self.tmp / "a.json")
        self.assertIsNone(loaded.forbid_patterns)
        self.assertEqual(profiles.patterns_for(loaded), paths.DEFAULT_FORBID_PATTERNS)

    def test_saving_one_profile_leaves_others_byte_identical(self):
        profiles.save_profile(profiles.Profile(name="dev2uat"), self.tmp)
        profiles.save_profile(
            profiles.Profile(name="uat2prod", connection_map={"X": "Y"}), self.tmp)
        before = (self.tmp / "uat2prod.json").read_bytes()
        profiles.save_profile(profiles.Profile(name="dev2uat", connection_map={"A": "B"}), self.tmp)
        self.assertEqual((self.tmp / "uat2prod.json").read_bytes(), before)

    def test_validation(self):
        problems = profiles.validate_profile(
            profiles.Profile(name="x", source_env="dev", target_env="dev"))
        self.assertIn("source and target", " ".join(problems).lower())
        self.assertFalse(profiles.is_safe_name("../x"))
        self.assertFalse(profiles.is_safe_name("."))
        self.assertFalse(profiles.is_safe_name(".."))
        self.assertFalse(profiles.is_safe_name(".hidden"))
        self.assertFalse(profiles.is_safe_name("a/b"))
        self.assertFalse(profiles.is_safe_name("a b"))
        self.assertFalse(profiles.is_safe_name(""))
        self.assertTrue(profiles.is_safe_name("dev2uat.v2_x-y"))

    def test_duplicate_name_is_reported(self):
        existing = [profiles.Profile(name="dev2uat")]
        problems = profiles.validate_profile(profiles.Profile(name="dev2uat"), existing)
        self.assertIn("already exists", " ".join(problems).lower())
        self.assertEqual(profiles.validate_profile(profiles.Profile(name="uat2prod"), existing), [])

    def test_empty_name_is_valid_in_memory_but_not_saved(self):
        self.assertEqual(profiles.validate_profile(profiles.Profile(name="")), [])
        with self.assertRaises(document.InputError):
            profiles.save_profile(profiles.Profile(name=""), self.tmp)

    def test_unsafe_name_is_not_saved(self):
        with self.assertRaises(document.InputError):
            profiles.save_profile(profiles.Profile(name="../escape"), self.tmp)
        self.assertEqual(list(self.tmp.glob("*.json")), [])

    def test_null_vs_empty_patterns(self):
        self.assertEqual(profiles.patterns_for(profiles.Profile(name="a")),
                         paths.DEFAULT_FORBID_PATTERNS)
        self.assertEqual(profiles.patterns_for(profiles.Profile(name="a", forbid_patterns=[])), ())

    def test_empty_pattern_list_survives_save(self):
        profiles.save_profile(profiles.Profile(name="clean", forbid_patterns=[]), self.tmp)
        loaded = profiles.load_profile(self.tmp / "clean.json")
        self.assertEqual(loaded.forbid_patterns, [])
        self.assertEqual(profiles.patterns_for(loaded), ())

    def test_legacy_map(self):
        p = profiles.profile_from_legacy(
            fixtures.write(self.tmp, "connection_map.json", b'{"A": "B"}'))
        self.assertEqual(p.name, "")
        self.assertEqual(p.connection_map, {"A": "B"})
        self.assertIsNone(p.forbid_patterns)

    def test_legacy_wrapper(self):
        data = json.dumps({"connection_map": {"A": "B"}}).encode("utf-8")
        p = profiles.profile_from_legacy(fixtures.write(self.tmp, "wrapped.json", data))
        self.assertEqual(p.name, "")
        self.assertEqual(p.connection_map, {"A": "B"})

    def test_legacy_rejects_non_map(self):
        for name, data in (("bad1.json", b'{"A": 1}'), ("bad2.json", b'[1, 2]')):
            with self.assertRaises(document.InputError):
                profiles.profile_from_legacy(fixtures.write(self.tmp, name, data))

    def test_load_rejects_missing_and_malformed(self):
        with self.assertRaises(document.InputError):
            profiles.load_profile(self.tmp / "absent.json")
        with self.assertRaises(document.InputError) as cm:
            profiles.load_profile(fixtures.write(self.tmp, "broken.json", b"{nope"))
        self.assertIn("broken.json", str(cm.exception))

    def test_list_profiles_is_sorted(self):
        profiles.save_profile(profiles.Profile(name="uat2prod"), self.tmp)
        profiles.save_profile(profiles.Profile(name="dev2uat"), self.tmp)
        fixtures.write(self.tmp, "notes.txt", b"not a profile")
        self.assertEqual([p.name for p in profiles.list_profiles(self.tmp)],
                         ["dev2uat", "uat2prod"])

    def test_list_profiles_rejects_a_legacy_map(self):
        fixtures.write(self.tmp, "connection_map.json", b'{"A": "B"}')
        with self.assertRaises(document.InputError) as cm:
            profiles.list_profiles(self.tmp)
        self.assertIn("connection_map.json", str(cm.exception))

    def test_list_profiles_rejects_a_typoed_key(self):
        fixtures.write(self.tmp, "dev2uat.json", b'{"descripton": "Dev to UAT"}')
        with self.assertRaises(document.InputError) as cm:
            profiles.list_profiles(self.tmp)
        self.assertIn("dev2uat.json", str(cm.exception))

    def test_list_profiles_names_a_malformed_file(self):
        fixtures.write(self.tmp, "bad.json", b"{nope")
        with self.assertRaises(document.InputError) as cm:
            profiles.list_profiles(self.tmp)
        self.assertIn("bad.json", str(cm.exception))

    def test_list_profiles_of_missing_dir_is_empty(self):
        self.assertEqual(profiles.list_profiles(self.tmp / "absent"), [])

    def test_duplicate_profile_keeps_maps_independent(self):
        profiles.save_profile(profiles.Profile(name="dev2uat", connection_map={"A": "B"}), self.tmp)
        copy = profiles.duplicate_profile(
            profiles.load_profile(self.tmp / "dev2uat.json"), "dev2uat_copy", self.tmp)
        self.assertEqual(copy.name, "dev2uat_copy")
        self.assertEqual(copy.connection_map, {"A": "B"})
        with self.assertRaises(document.InputError):
            profiles.duplicate_profile(copy, "dev2uat", self.tmp)

    def test_delete_profile_removes_one_file(self):
        profiles.save_profile(profiles.Profile(name="dev2uat"), self.tmp)
        profiles.save_profile(profiles.Profile(name="uat2prod"), self.tmp)
        profiles.delete_profile("dev2uat", self.tmp)
        self.assertEqual([p.name for p in profiles.list_profiles(self.tmp)], ["uat2prod"])
        with self.assertRaises(document.InputError):
            profiles.delete_profile("dev2uat", self.tmp)

    def test_save_wraps_mkdir_errors(self):
        with mock.patch.object(Path, "mkdir", side_effect=OSError("denied")):
            with self.assertRaises(document.InputError) as cm:
                profiles.save_profile(profiles.Profile(name="dev2uat"), self.tmp / "new")
        self.assertIn("denied", str(cm.exception))

    def test_save_wraps_write_errors(self):
        with mock.patch.object(profiles, "atomic_write", side_effect=OSError("denied")):
            with self.assertRaises(document.InputError) as cm:
                profiles.save_profile(profiles.Profile(name="dev2uat"), self.tmp)
        self.assertIn("denied", str(cm.exception))

    def test_delete_wraps_filesystem_errors(self):
        with mock.patch.object(Path, "unlink", side_effect=OSError("denied")):
            with self.assertRaises(document.InputError) as cm:
                profiles.delete_profile("dev2uat", self.tmp)
        self.assertIn("denied", str(cm.exception))


class SettingsTest(helpers.TempDirTest):
    def test_settings_round_trip(self):
        settings.save_settings(
            settings.Settings(last_profile="dev2uat", mode="repository"), self.tmp)
        self.assertEqual(settings.load_settings(self.tmp).mode, "repository")
        self.assertEqual(settings.load_settings(self.tmp).last_profile, "dev2uat")

    def test_missing_settings_are_defaults(self):
        loaded = settings.load_settings(self.tmp)
        self.assertEqual(loaded.mode, "single")
        self.assertIsNone(loaded.last_profile)
        self.assertEqual(loaded.operator, "")

    def test_corrupt_settings_raise(self):
        fixtures.write(self.tmp, "settings.json", b"{nope")
        with self.assertRaises(document.InputError) as cm:
            settings.load_settings(self.tmp)
        self.assertIn("settings.json", str(cm.exception))

    def test_empty_operator_is_stored_as_given(self):
        settings.save_settings(settings.Settings(operator=""), self.tmp)
        self.assertEqual(settings.load_settings(self.tmp).operator, "")
        saved = json.loads((self.tmp / "settings.json").read_text("utf-8"))
        self.assertEqual(saved["operator"], "")

    def test_save_creates_the_config_dir(self):
        home = self.tmp / "cfg"
        settings.save_settings(settings.Settings(mode="repository"), home)
        self.assertEqual(settings.load_settings(home).mode, "repository")

    def test_save_refuses_an_unknown_mode(self):
        with self.assertRaises(document.InputError) as cm:
            settings.save_settings(settings.Settings(mode="singel"), self.tmp)
        message = str(cm.exception)
        self.assertIn("singel", message)
        self.assertIn("single", message)
        self.assertFalse((self.tmp / "settings.json").exists())

    def test_save_wraps_filesystem_errors(self):
        with mock.patch.object(Path, "mkdir", side_effect=OSError("no dir")):
            with self.assertRaises(document.InputError) as cm:
                settings.save_settings(settings.Settings(), self.tmp / "cfg")
        self.assertIn("no dir", str(cm.exception))
        with mock.patch.object(settings, "atomic_write", side_effect=OSError("denied")):
            with self.assertRaises(document.InputError) as cm:
                settings.save_settings(settings.Settings(), self.tmp)
        self.assertIn("denied", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
