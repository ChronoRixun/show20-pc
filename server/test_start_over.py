"""The launcher's "Start over in Diamond Dynasty": start_over_command() sets the profile aside and deletes nothing."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import progress_file
import start_over

GOOD, BAD = '{"schema": 1, "wallet": {"stubs": 1}}', '{"sch'
WAITING = '{"base": "other", "state": {"schema": 1, "wallet": {"stubs": 2}}}'


class StartOverTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.state = Path(folder.name)
        self.root = self.state / "profiles"
        self.root.mkdir()
        progress_file.forget()
        self.addCleanup(progress_file.forget)
        waiting = patch.object(start_over.time, "sleep")
        waiting.start()
        self.addCleanup(waiting.stop)

    def put(self, folder=None, **files):
        for name, text in files.items():
            ((folder or self.root) / (name.replace("_", ".") + ".json")).write_text(text)

    def contents(self, folder=None):
        return {p.name: p.read_text() for p in (folder or self.root).iterdir()
                if p.is_file() and p.suffix != ".lock"}

    def run_command(self, profile="player", version="1.00"):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code, answer = start_over.start_over_command(self.state, profile, version, wait=0)
        self.assertEqual(out.getvalue(), "", "nothing may go to stdout: the launcher prints the one line")
        self.assertNotIn(self.state.name, json.dumps(answer))
        self.assertEqual(code, 0 if answer["ok"] else 1)
        return answer

    def test_everything_is_kept_and_the_next_start_is_new(self):
        for profile in (GOOD, BAD):  # damaged progress must not stand in the way
            with self.subTest(profile=profile):
                for file in self.root.iterdir():
                    if file.is_file():
                        file.unlink()
                self.put(player=profile, player_backup=GOOD, player_previous=GOOD, player_unsaved=WAITING)
                before = sorted(self.contents().values())
                answer = self.run_command()
                self.assertTrue(answer["ok"])
                self.assertFalse(answer["nothing_to_reset"])
                self.assertEqual(sorted(answer["kept"]), sorted(self.contents()))
                self.assertTrue(all("before-reset" in name for name in answer["kept"]))
                self.assertEqual(sorted(self.contents().values()), before)
                progress_file.forget()
                path = str(start_over.profile_path(self.state, "player"))
                self.assertEqual(progress_file.progress(path).read(), {})

    def test_other_profiles_are_not_touched(self):
        self.put(player=GOOD, walk=GOOD, players=GOOD)
        answer = self.run_command()
        self.assertEqual(len(answer["kept"]), 1)
        self.assertEqual({"walk.json", "players.json"} & set(self.contents()), {"walk.json", "players.json"})

    def test_1_08_keeps_its_profiles_in_a_subfolder(self):
        sub = self.root / "1.08"
        sub.mkdir()
        self.put(sub, player=GOOD)
        self.put(player=GOOD)
        answer = self.run_command(version="1.08")
        self.assertTrue(answer["ok"] and answer["kept"])
        self.assertEqual(self.contents(), {"player.json": GOOD}, "the 1.00 profile stays")
        self.assertNotIn("player.json", self.contents(sub))

    def test_without_progress_there_is_nothing_to_do(self):
        answer = self.run_command()
        self.assertTrue(answer["ok"] and answer["nothing_to_reset"])
        self.assertEqual(answer["kept"], [])

    def test_a_strange_profile_name_changes_nothing(self):
        self.put(player=GOOD)
        for profile in ("../player", "player.json", "", "a" * 65):
            with self.subTest(profile=profile):
                answer = self.run_command(profile=profile)
                self.assertFalse(answer["ok"])
        self.assertFalse(self.run_command(version="1.05")["ok"])
        self.assertEqual(self.contents(), {"player.json": GOOD})

    def test_a_running_server_keeps_its_progress(self):
        self.put(player=GOOD)
        with patch.object(progress_file, "hold", side_effect=progress_file.StateUnreadable("in use")):
            answer = self.run_command()
        self.assertEqual((answer["ok"], answer["error"]), (False, "in use"))
        self.assertEqual(self.contents(), {"player.json": GOOD})

    def test_a_file_in_use_for_a_moment_is_tried_again(self):
        self.put(player=GOOD, player_backup=GOOD)
        real, calls = os.rename, []

        def rename(source, target):
            calls.append(source)
            if len(calls) < 4:
                raise PermissionError(13, "Permission denied", source)
            real(source, target)
        with patch.object(progress_file.os, "rename", rename):
            self.assertTrue(self.run_command()["ok"])

    def test_a_file_in_use_for_good_changes_nothing(self):
        self.put(player=GOOD, player_backup=GOOD)
        before, real = self.contents(), os.rename

        def rename(source, target):
            if os.path.basename(source) == "player.json":
                raise PermissionError(13, "Permission denied", source)
            real(source, target)
        with patch.object(progress_file.os, "rename", rename):
            answer = self.run_command()
        self.assertIn("Nothing was changed", answer["error"])
        self.assertEqual(self.contents(), before)

    def test_a_reset_that_cannot_be_undone_says_so(self):
        self.put(player=GOOD, player_backup=GOOD)
        real, calls = os.rename, []

        def rename(source, target):
            calls.append(source)
            if len(calls) > 1:
                raise PermissionError(13, "Permission denied", source)
            real(source, target)
        with patch.object(progress_file.os, "rename", rename):
            answer = self.run_command()
        self.assertIn("halfway", answer["error"])
        self.assertEqual(sorted(self.contents().values()), [GOOD, GOOD])

    def test_the_launchers_imports_come_first_and_do_not_read_the_profile(self):
        # launcher_server.py imports cards and server before any action; a damaged profile must not stop them.
        self.put(player=BAD)
        import cards  # noqa: F401
        import server  # noqa: F401
        self.assertTrue(self.run_command()["ok"])


if __name__ == "__main__":
    unittest.main()
