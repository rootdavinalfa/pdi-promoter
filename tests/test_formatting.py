from __future__ import annotations

import hashlib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from pdi_promoter import paths, profiles
from pdi_promoter.settings import Settings
from pdi_promoter.gui.state import AppState
from tests import helpers

# The exact FR-11 field list, in order.
FR11_ORDER = (
    "Full path", "Size", "Modified", "SHA-256", "Kind", "Directory",
    "Created by", "Created date", "Modified by", "Modified date",
    "Jobs", "Transformations", "Steps/Entries", "Connections", "Hosts",
)


class FormattingTest(helpers.TempDirTest):
    def test_human_size_and_hash(self):
        from pdi_promoter import formatting

        self.assertEqual(formatting.human_size(1024), "1.0 KB")
        self.assertEqual(formatting.human_size(0), "0 bytes")
        self.assertEqual(formatting.human_size(1023), "1023 bytes")
        self.assertEqual(formatting.human_size(1024 * 1024), "1.0 MB")
        self.assertEqual(formatting.short_hash("a" * 64), "a" * 12)
        self.assertEqual(formatting.short_hash(""), "")

    def test_env_label_matches_profile_patterns(self):
        from pdi_promoter import formatting

        p = profiles.Profile(name="dev2uat", expected_source_hosts=["10.23.30."])
        label = formatting.env_label(["10.23.30.74"], p)
        self.assertTrue(label.startswith("dev"))
        self.assertIn("10.23.30.74", label)
        p = profiles.Profile(name="dev2uat", source_env="dev", target_env="uat",
                             expected_source_hosts=["10.23.30."],
                             expected_target_hosts=["10.23.20."])
        self.assertTrue(formatting.env_label(["10.23.20.230"], p).startswith("uat"))
        self.assertEqual(formatting.env_label(["192.168.1.1"], p), "unknown")
        self.assertEqual(formatting.env_label(["10.23.30.74"],
                                              profiles.Profile(name="dev2uat")),
                         "unknown")

    def test_card_rows_have_all_fr11_fields(self):
        from pdi_promoter import formatting

        doc = helpers.make_doc(self.tmp)
        rows = formatting.card_rows(doc)
        self.assertEqual([label for label, _value in rows], list(FR11_ORDER))
        values = dict(rows)
        self.assertEqual(values["Full path"], str(doc.path))
        self.assertEqual(values["SHA-256"], doc.sha256)
        self.assertEqual(values["Kind"], "transformation")
        self.assertEqual(values["Directory"], "/d")
        self.assertEqual(values["Connections"], "1: DB_Cinnamon_Dev")
        self.assertEqual(values["Hosts"], "10.23.30.74")
        self.assertEqual(formatting.card_rows(None), [])

    def test_card_rows_never_show_a_credential(self):
        from pdi_promoter import formatting

        doc = helpers.make_doc(self.tmp)
        rendered = "\n".join("%s=%s" % pair for pair in formatting.card_rows(doc))
        self.assertNotIn("Encrypted", rendered)
        self.assertNotIn("pentaho", rendered)

    def test_real_job_card(self):
        from pdi_promoter import document, formatting

        path = paths.work_source_dir() / "WOOD_RED0_UPLOAD_JOB.xml"
        if not path.is_file():
            self.skipTest("%s is not present" % path)
        doc = document.load_source(path, "single")
        values = dict(formatting.card_rows(doc))
        self.assertEqual(values["Kind"], "job")
        self.assertEqual(values["Directory"], "/home/admin/repo cinnamon/S-Invest")
        self.assertEqual(values["Connections"], "1: DB_Cinnamon")
        self.assertEqual(values["Hosts"], "10.23.30.74")
        self.assertEqual(values["Jobs"], "1")
        self.assertEqual(values["Transformations"], "0")
        self.assertEqual(values["Steps/Entries"], "0 / 8")


class _WorkerApp:
    """Synchronous stand-in for App, so the frame is tested without threads."""

    def __init__(self, state, home=None):
        self.state = state
        self.home = home
        self.shown = []
        self.workers = 0

    def run_worker(self, fn, on_done, on_error=None):
        self.workers += 1
        try:
            result = fn(lambda: False)
        except Exception as exc:  # noqa: BLE001 - mirrors App.run_worker
            if on_error is None:
                raise
            on_error(exc)
        else:
            on_done(result)

    def show(self, name):
        self.shown.append(name)

    def refresh_header(self):
        pass

    def log(self, line):
        pass


class _QueuedApp(_WorkerApp):
    """Holds worker callbacks so a stale result can be replayed deliberately."""

    def __init__(self, state, home=None):
        super().__init__(state, home)
        self.pending = []

    def run_worker(self, fn, on_done, on_error=None):
        self.pending.append((fn, on_done, on_error))

    def complete(self):
        fn, on_done, on_error = self.pending.pop(0)
        try:
            on_done(fn(lambda: False))
        except Exception as exc:  # noqa: BLE001 - mirrors App.run_worker
            if on_error is None:
                raise
            on_error(exc)


class InputsFrameTest(helpers.TempDirTest):
    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_refresh_without_inputs_tolerates_none(self):
        import tkinter as tk

        from pdi_promoter.gui import inputs

        state = AppState(settings=Settings(), profiles=[], profile=profiles.Profile(name=""))
        app = _WorkerApp(state, home=self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = inputs.InputsFrame(root, app)
            frame.refresh()
            self.assertIsNone(state.inputs)
            self.assertEqual(frame.source_card.values, {})
            self.assertIn("load the source and target",
                          frame.confirm_button.cget("text"))
            self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
            self.assertEqual(str(frame.audit_button.cget("state")), "disabled")
            self.assertEqual(frame.source_var.get(), "")
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_load_fills_cards_and_confirm_text(self):
        import tkinter as tk

        from pdi_promoter.gui import inputs

        profile = profiles.Profile(name="dev2uat", source_env="dev", target_env="uat",
                                   expected_source_hosts=["10.23.30."],
                                   expected_target_hosts=["10.23.20."],
                                   connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
        state = AppState(settings=Settings(), profiles=[profile], profile=profile)
        app = _WorkerApp(state, home=self.tmp)
        source = helpers.make_doc(self.tmp, connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))
        target = helpers.make_target(self.tmp, connections=(("DB_Cinnamon", "10.23.20.230"),))
        root = tk.Tk()
        root.withdraw()
        try:
            frame = inputs.InputsFrame(root, app)
            frame.refresh()
            frame.source_var.set(str(source.path))
            frame.target_var.set(str(target.path))
            frame._load_inputs()
            self.assertIsNotNone(state.inputs)
            self.assertEqual(frame.source_card.values["Kind"], "transformation")
            self.assertTrue(frame.source_card.values["Environment"].startswith("dev"))
            self.assertTrue(frame.target_card.values["Environment"].startswith("uat"))
            text = frame.confirm_button.cget("text")
            self.assertIn(source.path.name, text)
            self.assertIn(target.path.name, text)
            self.assertIn(source.sha256[:12], text)
            self.assertIn("1 connection", text)
            self.assertEqual(str(frame.audit_button.cget("state")), "normal")

            frame.confirm_button.invoke()
            self.assertTrue(state.confirmed)
            self.assertEqual(str(frame.promote_button.cget("state")), "normal")
            frame.confirm_button.invoke()
            self.assertFalse(state.confirmed)
            self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_mapping_errors_do_not_block_the_review_navigation(self):
        import tkinter as tk

        from pdi_promoter import flow
        from pdi_promoter.gui import inputs

        # An empty profile maps nothing, so every connection is an unmapped
        # error: exactly what the Review Mapping tab exists to fix.
        profile = profiles.Profile(name="p")
        state = AppState(settings=Settings(), profiles=[profile], profile=profile)
        app = _WorkerApp(state, home=self.tmp)
        source = helpers.make_doc(self.tmp, connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))
        target = helpers.make_target(self.tmp)
        state.set_inputs(flow.load_inputs("single", source.path, target.path, profile))
        self.assertIn("unmapped", [finding.code for finding in state.findings])
        state.confirmed = True
        root = tk.Tk()
        root.withdraw()
        try:
            frame = inputs.InputsFrame(root, app)
            frame.refresh()
            self.assertEqual(str(frame.promote_button.cget("state")), "normal")
            self.assertEqual(frame.promote_button.cget("text"), "Promote")

            # The input guards are not Review's to fix and stay disabled.
            state.set_inputs(flow.load_inputs("single", source.path, source.path, profile))
            state.confirmed = True
            frame.refresh()
            self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
            self.assertIn("same_file", frame.promote_button.cget("text"))
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_target_card_has_the_full_fr11_fields_and_no_credential(self):
        import tkinter as tk

        from pdi_promoter import formatting
        from pdi_promoter.gui import inputs

        profile = profiles.Profile(name="dev2uat",
                                   connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
        state = AppState(settings=Settings(), profiles=[profile], profile=profile)
        app = _WorkerApp(state, home=self.tmp)
        source = helpers.make_doc(self.tmp)
        target_file = helpers.make_target_file(
            self.tmp, connections=(("DB_Cinnamon", "10.23.20.230"),))
        root = tk.Tk()
        root.withdraw()
        try:
            frame = inputs.InputsFrame(root, app)
            frame.source_var.set(str(source.path))
            frame.target_var.set(str(target_file))
            frame._load_inputs()
            values = frame.target_card.values
            self.assertEqual(values["Size"],
                             formatting.human_size(target_file.stat().st_size))
            self.assertEqual(values["SHA-256"],
                             hashlib.sha256(target_file.read_bytes()).hexdigest())
            self.assertEqual(values["Directory"], "/d")
            self.assertEqual(values["Created by"], "(none)")
            self.assertEqual(values["Steps/Entries"], "0 / 0")
            self.assertEqual(values["Connections"], "1: DB_Cinnamon")
            rendered = "\n".join("%s=%s" % pair for pair in values.items())
            self.assertNotIn("Encrypted", rendered)
            self.assertNotIn("pentaho", rendered)
            self.assertNotIn("2be98afc", rendered)
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_invoking_the_selected_mode_radio_keeps_the_loaded_run(self):
        import tkinter as tk

        from pdi_promoter.gui import inputs

        profile = profiles.Profile(name="dev2uat",
                                   connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
        state = AppState(settings=Settings(), profiles=[profile], profile=profile)
        app = _WorkerApp(state, home=self.tmp)
        source = helpers.make_doc(self.tmp)
        target = helpers.make_target(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = inputs.InputsFrame(root, app)
            frame.source_var.set(str(source.path))
            frame.target_var.set(str(target.path))
            frame._load_inputs()
            frame.confirm_button.invoke()
            loaded = state.inputs
            self.assertIsNotNone(loaded)
            frame.mode_buttons["single"].invoke()
            self.assertIs(state.inputs, loaded)
            self.assertTrue(state.confirmed)
            self.assertEqual(frame.source_var.get(), str(source.path))
            self.assertEqual(frame.target_var.get(), str(target.path))
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_repository_promote_is_enabled_on_inputs_but_review_waits_for_diff(self):
        import tkinter as tk

        from pdi_promoter import flow
        from pdi_promoter.gui import inputs, review

        profile = profiles.Profile(name="dev2uat",
                                   connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
        state = AppState(settings=Settings(mode="repository"),
                         profiles=[profile], profile=profile, mode="repository")
        app = _WorkerApp(state, home=self.tmp)
        source = helpers.make_doc(
            self.tmp, mode="repository",
            connections=(("DB_Cinnamon_Dev", "10.23.30.74"),))
        target = helpers.make_target(self.tmp)
        state.set_inputs(flow.load_inputs("repository", source.path, target.path, profile))
        state.confirmed = True
        root = tk.Tk()
        root.withdraw()
        try:
            self.assertEqual(flow.promote_blockers(state.inputs, True, False),
                             ["open the Diff tab before promoting"])
            frame = inputs.InputsFrame(root, app)
            frame.refresh()
            self.assertEqual(str(frame.promote_button.cget("state")), "normal")

            frame = review.ReviewFrame(
                root, SimpleNamespace(state=state, show=lambda name: None))
            frame.refresh()
            self.assertEqual(str(frame.promote_button.cget("state")), "disabled")
            self.assertIn("Diff tab", frame.promote_button.cget("text"))
            state.diff_viewed = True
            frame.refresh()
            self.assertEqual(str(frame.promote_button.cget("state")), "normal")
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_stale_audit_result_does_not_reenable_audit(self):
        import tkinter as tk

        from pdi_promoter.gui import inputs

        profile = profiles.Profile(name="dev2uat",
                                   connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
        state = AppState(settings=Settings(), profiles=[profile], profile=profile)
        app = _QueuedApp(state, home=self.tmp)
        source = helpers.make_doc(self.tmp)
        target = helpers.make_target(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = inputs.InputsFrame(root, app)
            frame.source_var.set(str(source.path))
            frame.target_var.set(str(target.path))
            frame._load_inputs()
            self.assertEqual(len(app.pending), 1)
            app.complete()  # finish the load
            frame._audit()
            self.assertEqual(len(app.pending), 1)
            state.set_inputs(None)
            app.complete()  # audit result belongs to the discarded inputs
            self.assertIsNone(state.inputs)
            self.assertEqual(str(frame.audit_button.cget("state")), "disabled")
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_prepare_run_receives_a_progress_callback(self):
        import tkinter as tk

        from pdi_promoter.gui import inputs as inputs_module
        from pdi_promoter import flow

        profile = profiles.Profile(name="dev2uat",
                                   connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
        state = AppState(settings=Settings(), profiles=[profile], profile=profile)
        app = _WorkerApp(state, home=self.tmp)
        source = helpers.make_doc(self.tmp)
        target = helpers.make_target(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = inputs_module.InputsFrame(root, app)
            frame.source_var.set(str(source.path))
            frame.target_var.set(str(target.path))
            frame._load_inputs()
            frame.confirm_button.invoke()
            captured = {}
            real = flow.prepare_run

            def spy(inputs, progress=None, cancel=None):
                captured["progress"] = progress
                if progress is not None:
                    progress(3, 10, "artifact")
                return real(inputs, progress=None, cancel=cancel)

            with mock.patch.object(inputs_module.flow, "prepare_run", side_effect=spy):
                frame.on_promote()
            self.assertTrue(callable(captured["progress"]))
            self.assertEqual(frame._progress_queue.get_nowait()[1:],
                             (3, 10, "artifact"))
            self.assertIsNotNone(state.run)
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_mode_switch_clears_incompatible_picker_and_inputs(self):
        import tkinter as tk

        from pdi_promoter.gui import inputs

        profile = profiles.Profile(name="dev2uat", connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
        state = AppState(settings=Settings(), profiles=[profile], profile=profile)
        app = _WorkerApp(state, home=self.tmp)
        source = helpers.make_doc(self.tmp)
        target = helpers.make_target(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = inputs.InputsFrame(root, app)
            frame.source_var.set(str(source.path))
            frame.target_var.set(str(target.path))
            frame._load_inputs()
            self.assertIsNotNone(state.inputs)
            frame.mode_var.set("repository")
            frame._mode_changed()
            self.assertEqual(state.mode, "repository")
            self.assertIsNone(state.inputs)
            self.assertEqual(frame.source_var.get(), "")
            self.assertEqual(frame.target_var.get(), "")
            self.assertIsNone(state.run)
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_changing_profile_reloads_the_inputs(self):
        import tkinter as tk

        from pdi_promoter.gui import inputs

        first = profiles.Profile(name="dev2uat", connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
        second = profiles.Profile(name="uat2prod", connection_map={})
        state = AppState(settings=Settings(), profiles=[first, second], profile=first)
        app = _WorkerApp(state, home=self.tmp)
        source = helpers.make_doc(self.tmp)
        target = helpers.make_target(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = inputs.InputsFrame(root, app)
            frame.source_var.set(str(source.path))
            frame.target_var.set(str(target.path))
            frame._load_inputs()
            self.assertIsNotNone(state.inputs)
            frame.profile_var.set("uat2prod")
            frame._select_profile()
            self.assertEqual(state.profile.name, "uat2prod")
            self.assertIsNotNone(state.inputs)
            self.assertEqual(state.inputs.profile.name, "uat2prod")
            self.assertEqual(state.inputs.mapping.effective(), {})
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_a_stale_load_never_lands_after_a_mode_switch(self):
        import tkinter as tk

        from pdi_promoter.gui import inputs

        profile = profiles.Profile(name="dev2uat")
        state = AppState(settings=Settings(), profiles=[profile], profile=profile)
        app = _QueuedApp(state, home=self.tmp)
        source = helpers.make_doc(self.tmp)
        target = helpers.make_target(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = inputs.InputsFrame(root, app)
            frame.source_var.set(str(source.path))
            frame.target_var.set(str(target.path))
            frame._load_inputs()
            self.assertEqual(len(app.pending), 1)
            frame.mode_var.set("repository")
            frame._mode_changed()
            app.complete()  # the single-mode load finishes after the switch
            self.assertIsNone(state.inputs)
            self.assertIsNone(state.run)
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_audit_and_promote_use_the_worker(self):
        import tkinter as tk

        from pdi_promoter.gui import inputs

        profile = profiles.Profile(name="dev2uat", connection_map={"DB_Cinnamon_Dev": "DB_Cinnamon"})
        state = AppState(settings=Settings(), profiles=[profile], profile=profile)
        app = _WorkerApp(state, home=self.tmp)
        source = helpers.make_doc(self.tmp)
        target = helpers.make_target(self.tmp)
        root = tk.Tk()
        root.withdraw()
        try:
            frame = inputs.InputsFrame(root, app)
            frame.source_var.set(str(source.path))
            frame.target_var.set(str(target.path))
            frame._load_inputs()
            seen = []
            with mock.patch.object(inputs.messagebox, "showinfo",
                                   side_effect=lambda _title, text, **_kw: seen.append(text)):
                frame._audit()
            self.assertTrue(any(text.startswith("Renamed") for text in seen))
            self.assertIn("DB_Cinnamon_Dev", seen[0])

            frame.confirm_button.invoke()
            self.assertEqual(str(frame.promote_button.cget("state")), "normal")
            frame.on_promote()
            self.assertIsNotNone(state.run)
            self.assertEqual(app.shown, ["review"])
            self.assertEqual(state.findings, list(state.run.findings))
        finally:
            root.destroy()


class ProfileDialogTest(helpers.TempDirTest):
    def _app(self):
        return SimpleNamespace(home=self.tmp,
                               state=SimpleNamespace(profiles=[], profile=None,
                                                    inputs=None),
                               show=lambda name: None)

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_new_profile_saves_all_fields_and_rules(self):
        import tkinter as tk

        from pdi_promoter import matching
        from pdi_promoter.gui import profile_dialog

        root = tk.Tk()
        root.withdraw()
        try:
            dialog = profile_dialog.ProfileDialog(root, self._app(), None, "new")
            dialog.name_var.set("dev2uat")
            dialog.description_var.set("Development to UAT")
            dialog.source_env_var.set("dev")
            dialog.target_env_var.set("uat")
            dialog.source_hosts_var.set("10.23.30., 10.23.30.75")
            dialog.target_hosts_var.set("10.23.20.")
            dialog.default_patterns_var.set(False)
            dialog.patterns_var.set("10.23.30.74, appcnndev")
            dialog.source_dir_var.set("work/source")
            dialog.target_dir_var.set("work/target")
            dialog.table.load(matching.MappingModel(["A"], ["B"], {"A": "B"}))
            dialog._save()
            self.assertEqual(dialog.result.name, "dev2uat")
            stored = profiles.load_profile(
                paths.profiles_dir(self.tmp) / "dev2uat.json")
            self.assertEqual(stored.description, "Development to UAT")
            self.assertEqual(stored.source_env, "dev")
            self.assertEqual(stored.expected_source_hosts,
                             ["10.23.30.", "10.23.30.75"])
            self.assertEqual(stored.forbid_patterns, ["10.23.30.74", "appcnndev"])
            self.assertEqual(stored.connection_map, {"A": "B"})
            self.assertEqual(stored.default_source_dir, "work/source")
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_saving_a_duplicate_never_touches_the_sibling(self):
        import tkinter as tk

        from pdi_promoter.gui import profile_dialog

        directory = paths.profiles_dir(self.tmp)
        profiles.save_profile(profiles.Profile(
            name="dev2uat", description="keep", connection_map={"A": "B"},
            extra={"scheduled_paths": ["/d"]}), directory)
        profiles.save_profile(profiles.Profile(name="uat2prod"), directory)
        seeded = (directory / "dev2uat.json").read_bytes()
        sibling = (directory / "uat2prod.json").read_bytes()
        root = tk.Tk()
        root.withdraw()
        try:
            dialog = profile_dialog.ProfileDialog(
                root, self._app(), profiles.load_profile(directory / "dev2uat.json"),
                "duplicate")
            dialog.name_var.set("dev2prod")
            dialog._save()
            self.assertEqual(dialog.result.name, "dev2prod")
            self.assertEqual(dialog.result.description, "keep")
            self.assertEqual(dialog.result.connection_map, {"A": "B"})
            self.assertIsNone(dialog.result.forbid_patterns)
            self.assertEqual(dialog.result.extra, {"scheduled_paths": ["/d"]})
            self.assertEqual((directory / "dev2uat.json").read_bytes(), seeded)
            self.assertEqual((directory / "uat2prod.json").read_bytes(), sibling)
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_unsafe_or_duplicate_names_are_refused(self):
        import tkinter as tk

        from pdi_promoter.gui import profile_dialog

        directory = paths.profiles_dir(self.tmp)
        profiles.save_profile(profiles.Profile(name="dev2uat"), directory)
        seeded = (directory / "dev2uat.json").read_bytes()
        root = tk.Tk()
        root.withdraw()
        try:
            errors = []
            with mock.patch.object(profile_dialog.messagebox, "showerror",
                                   side_effect=lambda _title, text, **_kw: errors.append(text)):
                dialog = profile_dialog.ProfileDialog(root, self._app(), None, "new")
                dialog.name_var.set("dev2uat")
                dialog._save()
                self.assertIsNone(dialog.result)
                dialog.name_var.set("bad/name")
                dialog._save()
                self.assertIsNone(dialog.result)
                dialog.name_var.set("")
                dialog._save()
            self.assertIn("already exists", errors[0])
            self.assertIn("not filesystem-safe", errors[1])
            self.assertIn("needs a name", errors[2])
            self.assertEqual((directory / "dev2uat.json").read_bytes(), seeded)
            self.assertFalse((directory / "bad").exists())
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_corrupt_sibling_surfaces_instead_of_bypassing_the_duplicate_check(self):
        import tkinter as tk

        from pdi_promoter.gui import profile_dialog

        directory = paths.profiles_dir(self.tmp)
        profiles.save_profile(profiles.Profile(name="dev2uat"), directory)
        (directory / "broken.json").write_text("{not json", encoding="utf-8")
        seeded = (directory / "dev2uat.json").read_bytes()
        root = tk.Tk()
        root.withdraw()
        try:
            errors = []
            with mock.patch.object(profile_dialog.messagebox, "showerror",
                                   side_effect=lambda _title, text, **_kw: errors.append(text)):
                dialog = profile_dialog.ProfileDialog(root, self._app(), None, "new")
                dialog.name_var.set("dev2uat")
                dialog._save()
            self.assertIn("not valid JSON", errors[0])
            self.assertIsNone(dialog.result)
            self.assertEqual((directory / "dev2uat.json").read_bytes(), seeded)
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_target_folder_browse_starts_in_work_target(self):
        import tkinter as tk

        from pdi_promoter.gui import profile_dialog

        root = tk.Tk()
        root.withdraw()
        try:
            dialog = profile_dialog.ProfileDialog(root, self._app(), None, "new")
            seen = []
            with mock.patch.object(profile_dialog.filedialog, "askdirectory",
                                   side_effect=lambda **kw: seen.append(kw["initialdir"]) or ""):
                dialog._browse(dialog.target_dir_var, source=False)
            self.assertEqual(seen, [str(paths.work_target_dir())])
        finally:
            root.destroy()

    @unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
    def test_edit_cannot_rename_a_profile_file(self):
        import tkinter as tk

        from pdi_promoter.gui import profile_dialog

        directory = paths.profiles_dir(self.tmp)
        profiles.save_profile(profiles.Profile(
            name="dev2uat", description="before", connection_map={"A": "B"}), directory)
        profiles.save_profile(profiles.Profile(name="uat2prod"), directory)
        sibling = (directory / "uat2prod.json").read_bytes()
        original = profiles.load_profile(directory / "dev2uat.json")
        root = tk.Tk()
        root.withdraw()
        try:
            dialog = profile_dialog.ProfileDialog(root, self._app(), original, "edit")
            self.assertEqual(str(dialog.name_entry.cget("state")), "readonly")
            dialog.name_var.set("renamed")
            dialog.description_var.set("after")
            dialog._save()
            self.assertEqual(dialog.result.name, "dev2uat")
            self.assertTrue((directory / "dev2uat.json").is_file())
            self.assertFalse((directory / "renamed.json").exists())
            self.assertEqual(profiles.load_profile(
                directory / "dev2uat.json").description, "after")
            self.assertEqual((directory / "uat2prod.json").read_bytes(), sibling)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
