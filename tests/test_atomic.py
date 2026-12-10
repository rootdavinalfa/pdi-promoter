from __future__ import annotations

import stat
import unittest
from pathlib import Path

from pdi_promoter import atomic
from tests import fixtures, helpers


class AtomicWriteTest(helpers.TempDirTest):
    def names(self):
        return sorted(p.name for p in self.tmp.iterdir())

    def test_creates_a_new_file(self):
        p = self.tmp / "new.bin"
        atomic.atomic_write(p, b"payload")
        self.assertEqual(p.read_bytes(), b"payload")
        self.assertEqual(self.names(), ["new.bin"])

    def test_replaces_an_existing_file(self):
        p = fixtures.write(self.tmp, "a.bin", b"old")
        atomic.atomic_write(p, b"new")
        self.assertEqual(p.read_bytes(), b"new")
        self.assertEqual(self.names(), ["a.bin"])

    def test_empty_payload(self):
        p = self.tmp / "empty.bin"
        atomic.atomic_write(p, b"")
        self.assertEqual(p.read_bytes(), b"")
        self.assertEqual(self.names(), ["empty.bin"])

    def test_chunks_are_concatenated_in_order(self):
        p = self.tmp / "chunks.bin"
        atomic.atomic_write_chunks(p, iter([b"a", b"b", b"c"]))
        self.assertEqual(p.read_bytes(), b"abc")
        self.assertEqual(self.names(), ["chunks.bin"])

    def test_existing_file_survives_a_failed_write(self):
        p = fixtures.write(self.tmp, "keep.txt", b"old")

        def boom():
            yield b"new"
            raise RuntimeError("disk full")

        with self.assertRaises(RuntimeError):
            atomic.atomic_write_chunks(p, boom())
        self.assertEqual(p.read_bytes(), b"old")
        self.assertEqual(sorted(x.name for x in self.tmp.iterdir() if x.name.startswith(".keep")), [])

    def test_failed_write_leaves_no_file_behind(self):
        p = self.tmp / "absent.bin"

        def boom():
            yield b"partial"
            raise RuntimeError("disk full")

        with self.assertRaises(RuntimeError):
            atomic.atomic_write_chunks(p, boom())
        self.assertFalse(p.exists())
        self.assertEqual(self.names(), [])

    def test_a_generator_that_raises_before_yielding(self):
        p = fixtures.write(self.tmp, "keep.txt", b"old")

        def boom():
            raise RuntimeError("boom")
            yield b""

        with self.assertRaises(RuntimeError):
            atomic.atomic_write_chunks(p, boom())
        self.assertEqual(p.read_bytes(), b"old")
        self.assertEqual(self.names(), ["keep.txt"])

    def test_preserves_an_existing_restrictive_mode(self):
        p = fixtures.write(self.tmp, "secret.xml", b"old")
        p.chmod(0o600)
        self.addCleanup(p.chmod, 0o600)
        atomic.atomic_write(p, b"new")
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)

    def test_new_file_is_owner_only(self):
        p = self.tmp / "secret.xml"
        atomic.atomic_write(p, b"new")
        self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)

    def test_temp_file_lives_beside_the_destination(self):
        seen = []
        real_replace = atomic.os.replace

        def spy(src, dst):
            seen.append((Path(src).parent, Path(dst)))
            return real_replace(src, dst)

        atomic.os.replace = spy
        self.addCleanup(setattr, atomic.os, "replace", real_replace)
        p = self.tmp / "spied.bin"
        atomic.atomic_write(p, b"x")
        self.assertEqual(seen, [(self.tmp, p)])


if __name__ == "__main__":
    unittest.main()
