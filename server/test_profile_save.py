"""Saving the local profile: retries while another program holds the file, flush, backups, recovery."""

import copy
import json
import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import dd
from dd import LocalProfile


def make(path):
    return LocalProfile(path, starting_stubs=1000, starting_tickets=0, collection="fresh", catalog={})


def stubs_in(path):
    return json.loads(path.read_text(encoding="utf-8"))["wallet"]["stubs"]


def earn(profile, amount):
    state = copy.deepcopy(profile.data)
    state["wallet"]["stubs"] += amount
    profile.save(state)


def remove_profile_copies(folder):
    """Backups and kept damaged files a test profile leaves next to player.json (nothing else)."""
    for copy_path in [*folder.glob("*.bak[0-9]"), *folder.glob("*.damaged-*"), *folder.glob("*.before-reset-*")]:
        copy_path.unlink()



def remove_copies_of(path):
    """The backups and kept damaged files of one profile file, for tests that keep it outside a test folder."""
    for copy_path in [*path.parent.glob(f"{path.name}.bak[0-9]"), *path.parent.glob(f"{path.name}.damaged-*"),
                      *path.parent.glob(f"{path.name}.before-reset-*")]:
        copy_path.unlink()

class ProfileSaveTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.path = self.folder / "player.json"
        self.addCleanup(shutil.rmtree, self.folder)

    def test_save_waits_for_a_program_that_holds_the_file(self):
        profile = make(self.path)
        held = self.path.open("rb")  # Python's open does not share delete access on Windows.
        threading.Timer(0.3, held.close).start()
        earn(profile, 500)
        self.assertEqual(stubs_in(self.path), 1500)
        self.assertEqual(profile.data["wallet"]["stubs"], 1500)

    def test_a_file_held_too_long_keeps_the_old_state(self):
        profile = make(self.path)
        with mock.patch.object(dd, "SAVE_RETRY_SECONDS", 0.2), \
                mock.patch.object(dd, "replace_when_free", side_effect=PermissionError(13, "denied")):
            with self.assertRaises(PermissionError):
                earn(profile, 500)
        self.assertEqual(stubs_in(self.path), 1000)
        self.assertEqual(profile.data["wallet"]["stubs"], 1000)
        self.assertEqual([p.name for p in self.folder.glob("*.part")], [])

    def test_save_flushes_to_disk_before_replacing(self):
        profile = make(self.path)
        order = []
        real_fsync, real_replace = os.fsync, Path.replace
        with mock.patch.object(os, "fsync", side_effect=lambda fd: (order.append("fsync"), real_fsync(fd))), \
                mock.patch.object(Path, "replace", autospec=True,
                                  side_effect=lambda self, target: (order.append("replace"), real_replace(self, target))[1]):
            earn(profile, 500)
        self.assertIn("fsync", order)
        self.assertLess(order.index("fsync"), order.index("replace"))

    def test_backups_keep_the_last_states(self):
        profile = make(self.path)
        for _ in range(4):
            earn(profile, 100)
        self.assertEqual(stubs_in(self.path), 1400)
        backups = [self.folder / f"player.json.bak{n}" for n in range(1, dd.PROFILE_BACKUPS + 1)]
        self.assertEqual([stubs_in(b) for b in backups], [1300, 1200, 1100][:dd.PROFILE_BACKUPS])

    def test_failed_saves_do_not_push_out_older_backups(self):
        profile = make(self.path)
        earn(profile, 100)
        earn(profile, 100)
        with mock.patch.object(dd, "replace_when_free", side_effect=PermissionError(13, "denied")):
            for _ in range(3):
                with self.assertRaises(PermissionError):
                    earn(profile, 100)
        backups = [stubs_in(self.folder / f"player.json.bak{n}") for n in range(1, 4)]
        self.assertEqual(backups, [1200, 1100, 1000])

    def test_a_damaged_profile_falls_back_to_the_newest_good_backup(self):
        profile = make(self.path)
        earn(profile, 100)
        earn(profile, 100)
        self.path.write_bytes(b"")
        restored = make(self.path)
        self.assertEqual(restored.data["wallet"]["stubs"], 1100)
        self.assertEqual(stubs_in(self.path), 1100)
        kept = list(self.folder.glob("player.json.damaged-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_bytes(), b"")

    def test_a_damaged_newest_backup_is_skipped(self):
        profile = make(self.path)
        for _ in range(3):
            earn(profile, 100)
        self.path.write_text("{", encoding="utf-8")
        (self.folder / "player.json.bak1").write_text('{"schema": 2}', encoding="utf-8")
        restored = make(self.path)
        self.assertEqual(restored.data["wallet"]["stubs"], 1100)

    def test_no_good_copy_still_stops_with_the_original_error(self):
        make(self.path)
        self.path.write_bytes(b"")
        for backup in self.folder.glob("player.json.bak*"):
            backup.write_bytes(b"")
        with self.assertRaises(ValueError):
            make(self.path)
        self.assertEqual(self.path.read_bytes(), b"")

    def test_a_readable_profile_that_fails_validation_is_not_replaced(self):
        profile = make(self.path)
        earn(profile, 100)
        state = json.loads(self.path.read_text(encoding="utf-8"))
        state["wallet"]["stubs"] = -5
        self.path.write_text(json.dumps(state), encoding="utf-8")
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            make(self.path)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.folder.glob("player.json.damaged-*")), [])

    def test_a_failed_restore_leaves_the_damaged_file_for_the_next_start(self):
        profile = make(self.path)
        earn(profile, 100)
        earn(profile, 100)
        self.path.write_bytes(b"")
        with mock.patch.object(dd, "write_durably", side_effect=OSError(28, "disk full")):
            with self.assertRaises(OSError):
                make(self.path)
        self.assertEqual(self.path.read_bytes(), b"")
        self.assertEqual(make(self.path).data["wallet"]["stubs"], 1100)

    def test_an_interrupted_rotation_keeps_the_newer_backups(self):
        profile = make(self.path)
        for _ in range(4):
            earn(profile, 100)
        real_replace, calls = Path.replace, []

        def stop_on_second_move(self_path, target):
            calls.append(self_path.name)
            if len(calls) == 2:
                raise OSError(5, "stopped")
            return real_replace(self_path, target)

        with mock.patch.object(Path, "replace", autospec=True, side_effect=stop_on_second_move):
            earn(profile, 100)
        self.assertEqual(stubs_in(self.path), 1500)
        kept = sorted(stubs_in(b) for b in self.folder.glob("player.json.bak[0-9]"))
        self.assertIn(1300, kept)
        self.assertIn(1200, kept)

    def test_a_cleanup_error_after_saving_still_counts_as_saved(self):
        profile = make(self.path)
        with mock.patch.object(Path, "unlink", side_effect=OSError(5, "denied")):
            earn(profile, 100)
        self.assertEqual(stubs_in(self.path), 1100)
        self.assertEqual(profile.data["wallet"]["stubs"], 1100)

    def test_a_reset_never_brings_back_the_earlier_progress(self):
        profile = make(self.path)
        for _ in range(3):
            earn(profile, 1000)
        self.path.unlink()
        fresh = make(self.path)
        self.assertEqual(fresh.data["wallet"]["stubs"], 1000)
        self.assertEqual(list(self.folder.glob("player.json.bak[0-9]")), [])
        self.assertEqual(len(list(self.folder.glob("player.json.before-reset-*"))), 3)
        self.path.write_bytes(b"")
        with self.assertRaises(ValueError):
            make(self.path)

    def test_three_damaged_backups_stop_with_the_original_error(self):
        profile = make(self.path)
        for _ in range(3):
            earn(profile, 100)
        self.path.write_bytes(b"{")
        for backup in self.folder.glob("player.json.bak[0-9]"):
            backup.write_bytes(b"")
        with self.assertRaises(ValueError):
            make(self.path)
        self.assertEqual(self.path.read_bytes(), b"{")

    def test_a_new_profile_needs_no_backup(self):
        make(self.path)
        self.assertTrue(self.path.is_file())
        self.assertEqual(list(self.folder.glob("player.json.damaged-*")), [])


if __name__ == "__main__":
    unittest.main()
