from __future__ import annotations

import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from pdi_promoter import diff, document, model, repository, rewrite, targetdict
from pdi_promoter.paths import work_source_dir
from tests import fixtures, helpers


class RepositoryTest(helpers.TempDirTest):
    """Three artifacts: T1 and J1 touch DB, T2 has no connection at all."""

    def setUp(self):
        super().setUp()
        data = fixtures.repo_xml(
            transformations=[
                fixtures.trans_xml(name="T1", directory="/d",
                                   connections=(("DB", "10.23.30.74"),)),
                fixtures.trans_xml(name="T2", directory="/d"),
            ],
            jobs=[
                fixtures.job_xml(name="J1", directory="/j",
                                 connections=(("DB", "10.23.30.74"),)),
            ],
        )
        self.doc = document.load_source(fixtures.write(self.tmp, "repo.xml", data),
                                        "repository")
        self.target = helpers.make_target(self.tmp, connections=(("DB", "10.23.20.230"),))

    def prepare(self, mapping=None, progress=None, cancel=None):
        return repository.prepare_repository(
            self.doc, self.target, {"DB": "DB"} if mapping is None else mapping,
            progress=progress, cancel=cancel)

    def test_reconcile_and_counts(self):
        run = self.prepare()
        total, changed, unchanged = run.reconcile()
        self.assertEqual((run.jobs, run.transformations), (1, 2))
        self.assertEqual(total, 3)
        self.assertEqual(total, changed + unchanged)
        self.assertEqual(run.jobs + run.transformations, 3)
        self.assertEqual(len(run.changes), changed)
        self.assertEqual(changed, 2)
        self.assertEqual([a.key.label() for a in run.changes],
                         ["transformation:/d/T1", "job:/j/J1"])
        self.assertEqual(run.diff.counts()["errored"], 0)
        self.assertEqual(list(run.changes), run.diff.changed())
        self.assertEqual(len(run.inventory.rows), 3)

    def test_artifact_without_definition_is_counted_unchanged(self):
        # Review Focus 4: a job that defines no connection still belongs in the
        # total; it must never be dropped just because it has no row to report.
        run = self.prepare()
        bare = [a for a in run.diff.artifacts if not a.connections]
        self.assertTrue(bare)
        self.assertEqual([a.key.label() for a in bare], ["transformation:/d/T2"])
        self.assertTrue(all(a.status in ("unchanged", "errored") for a in bare))
        self.assertEqual(run.reconcile()[0], len(run.diff.artifacts))

    def test_progress_and_cancel(self):
        seen = []
        with self.assertRaises(model.Cancelled):
            self.prepare(progress=lambda d, t, l: seen.append(d),
                         cancel=lambda: bool(seen))
        self.assertTrue(seen)

    def test_cancel_is_checked_before_any_progress(self):
        with self.assertRaises(model.Cancelled):
            self.prepare(cancel=lambda: True)

    def test_cancel_before_the_call_skips_the_expensive_work(self):
        with mock.patch.object(rewrite, "plan_document") as planner:
            with self.assertRaises(model.Cancelled):
                self.prepare(cancel=lambda: True)
        planner.assert_not_called()

    def test_zero_artifact_repository_still_honours_cancel(self):
        data = fixtures.repo_xml()
        doc = document.load_source(fixtures.write(self.tmp, "empty.xml", data),
                                   "repository")
        self.assertEqual(doc.scan.artifacts, [])
        with self.assertRaises(model.Cancelled):
            repository.prepare_repository(doc, self.target, {}, cancel=lambda: True)

    def test_repr_hides_the_document_and_its_credentials(self):
        # The fixture connections carry an "Encrypted ..." password; the whole
        # document must never reach a log line through the run's repr.
        text = repr(self.prepare())
        self.assertNotIn("Encrypted", text)
        self.assertNotIn("document=", text)
        self.assertIn("RepositoryRun(", text)
        self.assertIn("jobs=1", text)
        self.assertIn("transformations=2", text)

    def test_progress_is_throttled_and_ends_at_total(self):
        data = fixtures.repo_xml(transformations=[
            fixtures.trans_xml(name="T%d" % i) for i in range(25)])
        doc = document.load_source(fixtures.write(self.tmp, "many.xml", data),
                                   "repository")
        seen = []
        repository.prepare_repository(doc, self.target, {},
                                      progress=lambda d, t, l: seen.append((d, t, l)))
        self.assertEqual(seen[-1], (25, 25, "T24"))
        done = [d for d, _, _ in seen]
        self.assertEqual(done, sorted(done))
        self.assertLessEqual(len(seen), 25 // 10 + 2)
        self.assertTrue(all(d % 10 == 0 or d == 25 for d in done), done)

    def test_preparation_writes_nothing(self):
        before = sorted(p.name for p in self.tmp.iterdir())
        self.prepare()
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), before)

    def test_size_guard(self):
        with mock.patch.object(repository, "MAX_INPUT_BYTES", 10):
            with self.assertRaises(document.InputError) as caught:
                repository.prepare_repository(self.doc, self.target, {})
        self.assertIn("safe limit", str(caught.exception))

    def test_size_guard_message_names_the_limit(self):
        with mock.patch.object(repository, "MAX_INPUT_BYTES", 10):
            with self.assertRaises(document.InputError) as caught:
                repository.prepare_repository(self.doc, self.target, {})
        self.assertIn("the safe limit is 10 bytes", str(caught.exception))

    def test_default_limit_refuses_an_oversized_export(self):
        oversized = document.SourceDocument(
            Path("huge.xml"), b"", "", repository.MAX_INPUT_BYTES + 1, 0.0,
            "repository", None)
        with self.assertRaises(document.InputError) as caught:
            repository.prepare_repository(oversized, self.target, {})
        self.assertEqual(str(caught.exception),
                         "export is 512 MB; the safe limit is 512 MB")

    def test_size_guard_runs_before_planning(self):
        with mock.patch.object(repository, "MAX_INPUT_BYTES", 10):
            with mock.patch.object(rewrite, "plan_document") as planner:
                with self.assertRaises(document.InputError):
                    repository.prepare_repository(self.doc, self.target, {})
        planner.assert_not_called()

    def test_group_by_connection_repeats_artifacts(self):
        run = self.prepare()
        groups = repository.group_changes(run.changes, "connection")
        self.assertEqual(sum(len(v) for _, v in groups),
                         sum(len(a.connections) for a in run.changes))
        self.assertEqual([key for key, _ in groups], ["DB"])
        self.assertEqual([a.key.name for a in dict(groups)["DB"]], ["T1", "J1"])

    def test_repository_mode_never_adopts_start_timers(self):
        source = fixtures.repo_xml(jobs=[
            fixtures.job_xml(name="J1", directory="/j",
                             connections=(("DB", "10.23.30.74"),))])
        target = fixtures.repo_xml(
            transformations=[
                fixtures.trans_xml(name="TT", directory="/d",
                                   connections=(("DB", "10.23.20.230"),))],
            jobs=[fixtures.job_xml(name="J1", directory="/j",
                                   connections=(("DB", "10.23.20.230"),)).replace(
                b"<intervalSeconds>60</intervalSeconds>",
                b"<intervalSeconds>15</intervalSeconds>")])
        doc = document.load_source(fixtures.write(self.tmp, "src.xml", source),
                                   "repository")
        tgt = targetdict.load_target(fixtures.write(self.tmp, "tgt.xml", target))
        run = repository.prepare_repository(doc, tgt, {"DB": "DB"})
        self.assertEqual([s.kind for s in run.plan.splices], ["definition"])
        span = doc.scan.artifacts[0]
        rendered = run.plan.render_fragment(doc.data, span.start, span.end)
        self.assertIn(b"<intervalSeconds>60</intervalSeconds>", rendered)
        self.assertNotIn(b"<intervalSeconds>15</intervalSeconds>", rendered)


class GroupChangesTest(unittest.TestCase):
    def changed(self, kind, directory, name, connections=()):
        return diff.ArtifactDiff(model.ArtifactKey(kind, directory, name), "changed",
                                 0, 0, tuple(connections), 0, 0)

    def test_group_by_artifact_keeps_duplicate_names_apart(self):
        changes = [self.changed("transformation", "/d", "SAME"),
                   self.changed("job", "/d", "SAME")]
        groups = repository.group_changes(changes, "artifact")
        self.assertEqual([key for key, _ in groups],
                         ["job:/d/SAME", "transformation:/d/SAME"])
        self.assertEqual([len(v) for _, v in groups], [1, 1])

    def test_group_by_directory_merges_but_never_drops(self):
        a = self.changed("transformation", "/d", "A")
        b = self.changed("job", "/d", "B")
        c = self.changed("job", "/e", "C")
        groups = dict(repository.group_changes([a, b, c], "directory"))
        self.assertEqual([key for key in groups], ["/d", "/e"])
        self.assertEqual(groups["/d"], [a, b])
        self.assertEqual(groups["/e"], [c])

    def test_group_by_connection_repeats_shared_changes(self):
        a = self.changed("transformation", "/d", "A", ("DB1", "DB2"))
        b = self.changed("job", "/d", "B", ("DB1",))
        groups = dict(repository.group_changes([a, b], "connection"))
        self.assertEqual([key for key in groups], ["DB1", "DB2"])
        self.assertEqual(groups["DB1"], [a, b])
        self.assertEqual(groups["DB2"], [a])

    def test_group_by_connection_keeps_unattributed_changes(self):
        bare = self.changed("job", "/d", "BARE")
        self.assertEqual(repository.group_changes([bare], "connection"),
                         [("(no connection)", [bare])])

    def test_unknown_axis_is_rejected(self):
        with self.assertRaises(ValueError) as caught:
            repository.group_changes([], "nope")
        self.assertIn("artifact", str(caught.exception))

    def test_empty_changes(self):
        for by in ("artifact", "connection", "directory"):
            self.assertEqual(repository.group_changes([], by), [])


class RealRepositoryTest(unittest.TestCase):
    """The measured 67 MB export: one pass, 787 artifacts, 526 changed of 261."""

    @classmethod
    def setUpClass(cls):
        path = work_source_dir() / "dev_export_repository.xml"
        if not path.is_file():
            raise unittest.SkipTest("%s is not present" % path)
        started = time.perf_counter()
        cls.doc = document.load_source(path, "repository")
        cls.load_seconds = time.perf_counter() - started
        cls.tmp = Path(tempfile.mkdtemp(prefix="pdi-promoter-real-"))
        cls.addClassCleanup(shutil.rmtree, cls.tmp, True)
        cls.target = helpers.make_target(cls.tmp)

    def test_one_pass_reconciles_and_is_fast(self):
        started = time.perf_counter()
        run = repository.prepare_repository(
            self.doc, self.target, {"DB_Cinnamon": "DB_Cinnamon"})
        elapsed = self.load_seconds + time.perf_counter() - started
        self.assertEqual(run.reconcile(), (787, 526, 261))
        self.assertEqual((run.jobs, run.transformations), (184, 603))
        self.assertEqual(len(run.changes), 526)
        self.assertLess(elapsed, 30.0)
        kinds = [s.kind for s in run.plan.splices]
        self.assertEqual((kinds.count("definition"), kinds.count("reference")),
                         (526, 0))
        self.assertEqual(run.diff.counts(), {"total": 787, "changed": 526,
                                             "unchanged": 261, "errored": 0})

    def test_jobs_without_a_definition_are_never_dropped(self):
        run = repository.prepare_repository(
            self.doc, self.target, {"DB_Cinnamon": "DB_Cinnamon"})
        documents = {span.artifact for span in self.doc.scan.connections
                     if span.is_definition}
        jobs = [i for i, span in enumerate(self.doc.scan.artifacts)
                if span.kind == "job"]
        defining = [i for i in jobs if i in documents]
        bare = [i for i in jobs if i not in documents]
        self.assertEqual((len(jobs), len(defining), len(bare)), (184, 40, 144))
        self.assertTrue(all(run.diff.artifacts[i].status == "unchanged" for i in bare))

    def test_inventory_is_built_once_from_the_same_scan(self):
        run = repository.prepare_repository(
            self.doc, self.target, {"DB_Cinnamon": "DB_Cinnamon"})
        inventory = run.inventory
        self.assertEqual(len(inventory.rows), 787)
        self.assertEqual(inventory.steps_scanned, 8307)
        self.assertEqual(inventory.distinct_tables, 431)
        self.assertEqual((inventory.distinct_inputs, inventory.distinct_outputs),
                         (349, 248))
        self.assertEqual(inventory.dynamic_count, 2)
        self.assertEqual([row.key.label() for row in inventory.rows],
                         [a.key.label() for a in run.diff.artifacts])

    def test_grouping_covers_every_changed_artifact(self):
        run = repository.prepare_repository(
            self.doc, self.target, {"DB_Cinnamon": "DB_Cinnamon"})
        by_directory = repository.group_changes(run.changes, "directory")
        self.assertEqual(sum(len(v) for _, v in by_directory), 526)
        by_connection = repository.group_changes(run.changes, "connection")
        self.assertEqual(sum(len(v) for _, v in by_connection), 526)
        self.assertEqual([key for key, _ in by_connection], ["DB_Cinnamon"])


if __name__ == "__main__":
    unittest.main()
