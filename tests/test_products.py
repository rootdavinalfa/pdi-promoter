from __future__ import annotations

import datetime
import stat
import unittest
from unittest import mock

from pdi_promoter import products
from tests import fixtures, helpers


class ProductsTest(helpers.TempDirTest):
    def test_collision_keep_both(self):
        fixtures.write(self.tmp, "ready_for_target.ktr", b"old")
        w = products.ProductWriter(
            self.tmp, on_conflict=lambda name: "keep",
            clock=lambda: datetime.datetime(2026, 12, 8, 10, 15))
        target, action = w.resolve(["ready_for_target.ktr"])[0]
        self.assertEqual(action, "keep")
        self.assertEqual(target.name, "ready_for_target_20261208-1015.ktr")
        w.stage(target.name, b"new")
        self.assertEqual(w.commit()[0].read_bytes(), b"new")
        self.assertEqual((self.tmp / "ready_for_target.ktr").read_bytes(), b"old")

    def test_cancel_leaves_build_untouched(self):
        w = products.ProductWriter(self.tmp, on_conflict=lambda name: "cancel")
        fixtures.write(self.tmp, "a.txt", b"old")
        with self.assertRaises(products.ConflictCancelled):
            w.stage("a.txt", b"new")
        self.assertEqual((self.tmp / "a.txt").read_bytes(), b"old")

    def test_abort_removes_temps(self):
        w = products.ProductWriter(self.tmp)
        w.stage("a.txt", b"new")
        w.abort()
        self.assertEqual([p.name for p in self.tmp.iterdir()], [])

    def test_new_names_resolve_to_the_plain_path(self):
        w = products.ProductWriter(self.tmp)
        target, action = w.resolve(["a.txt"])[0]
        self.assertEqual((target, action), (self.tmp / "a.txt", "overwrite"))
        self.assertEqual([p.name for p in self.tmp.iterdir()], [])

    def test_stage_is_invisible_until_commit(self):
        w = products.ProductWriter(self.tmp)
        temp = w.stage("a.txt", b"new")
        self.assertFalse((self.tmp / "a.txt").exists())
        self.assertEqual(temp.parent, self.tmp)
        self.assertTrue(temp.name.startswith(".a.txt."))
        self.assertTrue(temp.name.endswith(".tmp"))
        self.assertEqual(stat.S_IMODE(temp.stat().st_mode), 0o600)
        self.assertEqual(w.commit(), [self.tmp / "a.txt"])
        self.assertEqual((self.tmp / "a.txt").read_bytes(), b"new")
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["a.txt"])

    def test_commit_replaces_in_the_order_given(self):
        w = products.ProductWriter(self.tmp)
        w.stage("artifact.ktr", b"1")
        w.stage("promotion_report.json", b"{}")
        seen = []
        real_replace = products.os.replace

        def spy(src, dst):
            seen.append(dst.name)
            return real_replace(src, dst)

        with mock.patch.object(products.os, "replace", spy):
            written = w.commit()
        self.assertEqual(seen, ["artifact.ktr", "promotion_report.json"])
        self.assertEqual([p.name for p in written], ["artifact.ktr", "promotion_report.json"])

    def test_overwrite_replaces_the_existing_file_only_at_commit(self):
        fixtures.write(self.tmp, "a.txt", b"old")
        w = products.ProductWriter(self.tmp, on_conflict=lambda name: "overwrite")
        self.assertEqual(w.resolve(["a.txt"])[0][1], "overwrite")
        w.stage("a.txt", b"new")
        self.assertEqual((self.tmp / "a.txt").read_bytes(), b"old")
        w.commit()
        self.assertEqual((self.tmp / "a.txt").read_bytes(), b"new")

    def test_a_missing_handler_never_silently_clobbers(self):
        fixtures.write(self.tmp, "a.txt", b"old")
        w = products.ProductWriter(self.tmp)
        with self.assertRaises(products.ConflictCancelled):
            w.resolve(["a.txt"])
        with self.assertRaises(products.ConflictCancelled):
            w.stage("a.txt", b"new")
        self.assertEqual((self.tmp / "a.txt").read_bytes(), b"old")

    def test_keep_both_twice_does_not_clobber(self):
        fixtures.write(self.tmp, "a.txt", b"old")
        fixtures.write(self.tmp, "a_20261208-1015.txt", b"older")
        w = products.ProductWriter(
            self.tmp, on_conflict=lambda name: "keep",
            clock=lambda: datetime.datetime(2026, 12, 8, 10, 15))
        target, action = w.resolve(["a.txt"])[0]
        self.assertEqual((target.name, action), ("a_20261208-1015-2.txt", "keep"))

    def test_abort_removes_a_kept_name_without_touching_the_old_file(self):
        fixtures.write(self.tmp, "a.txt", b"old")
        w = products.ProductWriter(
            self.tmp, on_conflict=lambda name: "keep",
            clock=lambda: datetime.datetime(2026, 12, 8, 10, 15))
        w.stage("a.txt", b"new")
        w.abort()
        self.assertEqual([p.name for p in self.tmp.iterdir()], ["a.txt"])

    def test_a_failed_stage_leaves_no_temp_behind(self):
        w = products.ProductWriter(self.tmp)
        with mock.patch.object(products.os, "fsync", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                w.stage("a.txt", b"new")
        self.assertEqual([p.name for p in self.tmp.iterdir()], [])

    def test_a_failed_commit_leaves_the_folder_untouched(self):
        w = products.ProductWriter(self.tmp)
        w.stage("a.txt", b"1")
        w.stage("b.txt", b"2")
        with mock.patch.object(products.os, "replace",
                               side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                w.commit()
        self.assertEqual([p.name for p in self.tmp.iterdir()], [])
        w.abort()  # the flow's error path may call it again
        self.assertEqual([p.name for p in self.tmp.iterdir()], [])

    def test_folder_is_created_if_missing(self):
        folder = self.tmp / "build"
        w = products.ProductWriter(folder)
        w.stage("a.txt", b"x")
        w.commit()
        self.assertEqual((folder / "a.txt").read_bytes(), b"x")

    def test_names_cannot_escape_the_folder(self):
        w = products.ProductWriter(self.tmp)
        for name in ("", ".", "..", "sub/a.txt", "/tmp/absolute.txt"):
            with self.assertRaises(ValueError):
                w.resolve([name])

    def test_keep_both_name_matches_the_prd(self):
        when = datetime.datetime(2026, 12, 8, 10, 15)
        self.assertEqual(products.keep_both_name("artifact_inventory.xlsx", when),
                         "artifact_inventory_20261208-1015.xlsx")
        self.assertEqual(products.keep_both_name("README", when), "README_20261208-1015")


if __name__ == "__main__":
    unittest.main()
