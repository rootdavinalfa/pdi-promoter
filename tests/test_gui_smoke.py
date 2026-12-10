from __future__ import annotations

import time
import unittest

from pdi_promoter import profiles, settings
from pdi_promoter.gui import app as gui_app
from pdi_promoter.gui import state as gui_state
from pdi_promoter.gui import widgets as gui_widgets
from tests import helpers


class ScrubTest(unittest.TestCase):
    def test_credentials_scrubbed(self):
        self.assertEqual(gui_widgets.scrub("password=SECRET Encrypted 2be98afc"),
                         "password=*** Encrypted ***")

    def test_plain_text_untouched(self):
        self.assertEqual(gui_widgets.scrub("loaded 5 of 787 artifacts"),
                         "loaded 5 of 787 artifacts")

    def test_credential_shapes(self):
        # One row per measured leak shape from the fix-round review.
        table = [
            ("password=Encrypted 2be98afc86aa7f2e4", "password=***"),
            ("password = SECRET", "password = ***"),
            ("Password: SECRET", "Password: ***"),
            ('password="two words"', "password=***"),
            ("password=SECRET", "password=***"),
            ('password="SECRET"', "password=***"),
            ("jdbc:mysql://host/db?user=pentaho&password=SECRET",
             "jdbc:mysql://host/db?user=pentaho&password=***"),
            ("Encrypted 2be98afc86aa7f2e4", "Encrypted ***"),
        ]
        for text, expected in table:
            with self.subTest(text=text):
                self.assertEqual(gui_widgets.scrub(text), expected)

    def test_json_shaped_credentials(self):
        # A profile or target dictionary may be logged as JSON.
        self.assertEqual(gui_widgets.scrub('{"password": "SECRET"}'),
                         '{"password": "***"}')
        self.assertEqual(gui_widgets.scrub('  "password": "SECRET",'),
                         '  "password": "***",')
        self.assertEqual(gui_widgets.scrub('{"password": "se\\"cret"}'),
                         '{"password": "***"}')
        self.assertEqual(gui_widgets.scrub('{"user": "pentaho"}'),
                         '{"user": "pentaho"}')
        # _ENCRYPTED runs first and its greedy token match also consumes the
        # JSON closing quote and brace; the guarantee here is absence only.
        encrypted = gui_widgets.scrub(
            '{"password": "Encrypted 2be98afc86aa7f2e4"}')
        self.assertNotIn("2be98afc", encrypted)
        self.assertNotIn("Encrypted", encrypted)
        self.assertIn('"password"', encrypted)


class AppStateTest(unittest.TestCase):
    def test_new_inputs_clear_the_previous_run(self):
        state = gui_state.AppState(
            settings=settings.Settings(),
            profiles=[],
            profile=profiles.Profile(name="dev2uat"))
        state.run = object()
        state.confirmed = True
        state.diff_viewed = True
        state.set_inputs(None)
        self.assertIsNone(state.run)
        self.assertFalse(state.confirmed)
        self.assertFalse(state.diff_viewed)
        self.assertIn("confirm the inputs", state.blockers)


def _pump(app, done, timeout=2.0):
    deadline = time.time() + timeout
    while time.time() < deadline and not done():
        app.update()
        time.sleep(0.01)


@unittest.skipUnless(helpers.have_tk(), "Tk display unavailable")
class GuiSmokeTest(helpers.TempDirTest):
    def make_app(self):
        app = gui_app.App(home=self.tmp)
        self.addCleanup(self._destroy, app)
        return app

    # Kept trivial so addCleanup never raises after an assertion failure.
    @staticmethod
    def _destroy(app):
        try:
            app.destroy()
        except Exception:
            pass

    def test_screens_and_worker(self):
        app = self.make_app()
        app.show("review")
        app.show("inputs")
        app.show("write")                     # also a placeholder until its task lands
        results = []
        app.run_worker(lambda cancel: "done", results.append)
        _pump(app, lambda: bool(results))
        self.assertEqual(results[-1], "done")

    def test_corrupt_settings_and_profile_do_not_kill_the_window(self):
        (self.tmp / "settings.json").write_text("{", encoding="utf-8")
        profiles = self.tmp / "profiles"
        profiles.mkdir()
        (profiles / "broken.json").write_text("{", encoding="utf-8")
        app = self.make_app()
        self.assertEqual(app.state.profile.name, "")
        self.assertEqual(app.state.mode, "single")
        self.assertIn("not valid JSON", app.header_var.get())

    def test_worker_reports_errors_and_cancels(self):
        app = self.make_app()
        errors = []
        app.run_worker(lambda cancel: 1 / 0, lambda value: None, errors.append)
        _pump(app, lambda: bool(errors))
        self.assertIn("division by zero", str(errors[0]))

        def wait_for_cancel(cancel):
            deadline = time.time() + 5
            while time.time() < deadline:
                if cancel():
                    return "cancelled"
                time.sleep(0.005)
            return "timeout"

        results = []
        app.run_worker(wait_for_cancel, results.append)
        app.cancel_worker()
        _pump(app, lambda: bool(results))
        self.assertEqual(results[-1], "cancelled")

    def test_log_pane_scrubs_and_copies(self):
        app = self.make_app()
        pane = gui_widgets.LogPane(app)
        pane.append("password=SECRET Encrypted 2be98afc")
        copied = pane.copy()
        self.assertRegex(copied, r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00 ")
        self.assertIn("password=***", copied)
        self.assertNotIn("SECRET", copied)
        self.assertNotIn("2be98afc", copied)

    def test_window_close_saves_settings(self):
        app = self.make_app()
        app.state.settings.operator = "smoke"
        app.tk.call(app.protocol("WM_DELETE_WINDOW"))
        saved = (self.tmp / "settings.json").read_text(encoding="utf-8")
        self.assertIn('"operator": "smoke"', saved)
