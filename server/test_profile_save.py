"""Saving the local profile through the shared progress file (progress_file.py), checked from Show 20's side.

These tests check behaviour, not the shared module's inside: what the game would hear, what is in memory,
and what is on the disk after held files, a full disk, damage, a reset and a second server.
"""

import copy
import errno
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import progress_file
from dd import LocalProfile


def make(path):
    return LocalProfile(path, starting_stubs=1000, starting_tickets=0, collection="fresh", catalog={})


def stubs_in(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))["wallet"]["stubs"]


def earn(profile, amount):
    state = copy.deepcopy(profile.data)
    state["wallet"]["stubs"] += amount
    profile.save(state)


def full_disk(path, data, tries=1):
    return OSError(errno.ENOSPC, "No space left on device")


COPY_PATTERNS = ("*.backup.json", "*.previous.json", "*.unsaved.json", "*.unsaved-*", "*.damaged-*",
                 "*.before-reset-*", "*.lock", "*.part")


def remove_profile_copies(folder):
    """The shared module's copies a test profile leaves beside it (nothing else)."""
    progress_file.forget()
    for pattern in COPY_PATTERNS:
        for copy_path in folder.glob(pattern):
            copy_path.unlink()


def remove_copies_of(path):
    """The same, for one profile file kept outside a test folder."""
    progress_file.forget()
    for pattern in COPY_PATTERNS:
        for copy_path in path.parent.glob(f"{path.stem}{pattern[1:]}"):
            copy_path.unlink()


class ProfileSaveTests(unittest.TestCase):
    def setUp(self):
        progress_file.forget()
        self.folder = Path(tempfile.mkdtemp())
        self.path = self.folder / "player.json"
        self.addCleanup(shutil.rmtree, self.folder)
        self.addCleanup(progress_file.forget)

    def restart(self):
        """Act like a newly started server and load the profile again."""
        progress_file.forget()
        return make(self.path)

    def test_a_briefly_held_file_still_keeps_the_change(self):
        profile = make(self.path)
        held = self.path.open("rb")  # Python's open does not share delete access on Windows.
        try:
            earn(profile, 500)  # the game hears "done"
        finally:
            held.close()
        self.assertEqual(profile.data["wallet"]["stubs"], 1500)
        progress_file.flush_all()
        self.assertEqual(stubs_in(self.path), 1500)
        self.assertEqual(self.restart().data["wallet"]["stubs"], 1500)

    def test_a_change_waiting_while_the_server_is_stopped_comes_back(self):
        profile = make(self.path)
        held = self.path.open("rb")
        try:
            earn(profile, 500)
            # The server is killed here: nothing else runs, and the main file still holds the old progress.
        finally:
            held.close()
        self.assertEqual(stubs_in(self.path), 1000)
        self.assertEqual(self.restart().data["wallet"]["stubs"], 1500)

    def test_a_full_disk_refuses_the_change_and_never_charges_it_later(self):
        profile = make(self.path)
        with mock.patch.object(progress_file, "_put", side_effect=full_disk):
            with self.assertRaises(OSError):
                earn(profile, 500)
        self.assertEqual(profile.data["wallet"]["stubs"], 1000)
        progress_file.flush_all()  # the disk has room again
        self.assertEqual(stubs_in(self.path), 1000)
        self.assertEqual(self.restart().data["wallet"]["stubs"], 1000)

    def test_saves_are_flushed_to_disk_before_they_replace_the_file(self):
        profile = make(self.path)
        order = []
        real_fsync, real_replace = os.fsync, os.replace
        with mock.patch.object(os, "fsync", side_effect=lambda fd: (order.append("fsync"), real_fsync(fd))[1]), \
                mock.patch.object(os, "replace", side_effect=lambda a, b: (order.append("replace"), real_replace(a, b))[1]):
            earn(profile, 500)
        self.assertIn("fsync", order)
        self.assertLess(order.index("fsync"), order.index("replace"))

    def test_a_backup_follows_each_save(self):
        profile = make(self.path)
        earn(profile, 100)
        earn(profile, 100)
        self.assertEqual(stubs_in(self.folder / "player.backup.json"), 1200)

    def test_a_damaged_profile_comes_back_from_a_good_copy(self):
        profile = make(self.path)
        earn(profile, 100)
        earn(profile, 100)
        self.path.write_bytes(b"")
        restored = self.restart()
        self.assertEqual(restored.data["wallet"]["stubs"], 1200)
        self.assertEqual(stubs_in(self.path), 1200)
        kept = list(self.folder.glob("player.damaged-*"))
        self.assertEqual(len(kept), 1)
        self.assertEqual(kept[0].read_bytes(), b"")

    def test_a_readable_profile_that_fails_validation_is_not_replaced(self):
        profile = make(self.path)
        earn(profile, 100)
        state = json.loads(self.path.read_text(encoding="utf-8"))
        state["wallet"]["stubs"] = -5
        self.path.write_text(json.dumps(state), encoding="utf-8")
        before = self.path.read_bytes()
        with self.assertRaises(ValueError):
            self.restart()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.folder.glob("player.damaged-*")), [])

    def test_a_failed_restore_leaves_the_damaged_file_for_the_next_start(self):
        profile = make(self.path)
        earn(profile, 100)
        self.path.write_bytes(b"{")
        progress_file.forget()
        with mock.patch.object(progress_file, "_put", side_effect=full_disk):
            with self.assertRaises(progress_file.StateUnreadable):
                make(self.path)
        self.assertEqual(self.path.read_bytes(), b"{")
        self.assertEqual(self.restart().data["wallet"]["stubs"], 1100)

    def test_no_good_copy_stops_and_changes_nothing(self):
        profile = make(self.path)
        earn(profile, 100)
        for name in ("player.json", "player.backup.json", "player.previous.json"):
            if (self.folder / name).exists():
                (self.folder / name).write_bytes(b"{")
        with self.assertRaises(progress_file.StateUnreadable):
            self.restart()
        self.assertEqual(self.path.read_bytes(), b"{")

    def test_starting_over_never_brings_back_the_earlier_progress(self):
        profile = make(self.path)
        for _ in range(3):
            earn(profile, 1000)
        progress_file.forget()
        progress_file.start_over(self.path)
        fresh = self.restart()
        self.assertEqual(fresh.data["wallet"]["stubs"], 1000)
        self.assertTrue(list(self.folder.glob("player.before-reset-*")))
        # Damage after the reset: the new profile's own copy comes back, never the 4,000 Stubs from before.
        self.path.write_bytes(b"")
        self.assertEqual(self.restart().data["wallet"]["stubs"], 1000)

    def test_other_progress_in_the_file_never_costs_the_backup(self):
        """Ported from Show 26's test_dd_saves (12-26, shared progress_file 3e84e1cb): an older version started without
        the file and made a new team, an older copy was put back, or the file is empty. The good copy must survive."""
        fresh = self.folder / "fresh.json"
        new_team = json.loads(json.dumps(make(fresh).data))
        progress_file.forget()
        for name, content in (("new team", dict(new_team, wallet=dict(new_team["wallet"], stubs=0))),
                              ("older copy", dict(new_team, wallet=dict(new_team["wallet"], stubs=5))),
                              ("empty", {})):
            with self.subTest(name):
                progress_file.forget()
                for leftover in self.folder.glob("player*"):   # dated backups of the last subtest too
                    leftover.unlink()
                rich = make(self.path)
                earn(rich, 89001)                      # 90,001 Stubs saved, with its backup
                progress_file.flush_all(last=True)
                progress_file.forget()
                self.path.write_text(json.dumps(content), encoding="utf-8")
                for _ in range(3):                     # each later start leaves the good copy alone
                    try:
                        earn(self.restart(), 7)
                    except Exception:                  # an empty file is not accepted, as before
                        pass
                    progress_file.flush_all(last=True)
                    progress_file.forget()
                copies = {path.name: stubs_in(path) for path in self.folder.glob("player*.json")
                          if json.loads(path.read_text(encoding="utf-8") or "{}").get("wallet")}
                self.assertEqual(sum(1 for stubs in copies.values() if stubs == 90001), 1, copies)

    def test_a_missing_profile_comes_back_from_its_copy(self):
        profile = make(self.path)
        earn(profile, 300)
        self.path.unlink()
        self.assertEqual(self.restart().data["wallet"]["stubs"], 1300)

    def test_a_second_server_on_the_same_profile_is_refused(self):
        progress_file.hold(self.path)
        first = progress_file._locks.pop(os.path.abspath(self.path))  # as if another process held it
        try:
            with self.assertRaises(progress_file.StateUnreadable):
                progress_file.hold(self.path, wait=0.3)
        finally:
            first.close()

    def test_another_programs_change_wins_and_this_server_follows_it(self):
        profile = make(self.path)
        held = self.path.open("rb")
        try:
            earn(profile, 500)  # waits in player.unsaved.json
            other = json.loads(self.path.read_text(encoding="utf-8"))
            other["wallet"]["stubs"] = 7777
            with open(self.path, "r+b") as out:  # another program rewrites player.json in place
                out.truncate(0)
                out.write(json.dumps(other).encode("utf-8"))
        finally:
            held.close()
        progress_file.flush_all()
        self.assertEqual(stubs_in(self.path), 7777)
        state = copy.deepcopy(profile.data)
        state["wallet"]["stubs"] += 1
        try:
            profile.save(state)
        except OSError:
            pass
        self.assertEqual(stubs_in(self.path), profile.data["wallet"]["stubs"])


    def test_a_copy_put_back_while_a_change_waits_is_not_overwritten(self):
        # Show 26's case (12-22): save 500; a held file makes the next change wait; the player puts back a
        # copy with 9,000; the 5-second retry gives way to it; the next request's save must not write the
        # server's old progress over it.
        profile = make(self.path)
        earn(profile, -500)  # 500 Stubs saved
        held = self.path.open("rb")
        try:
            earn(profile, -300)  # 200 waits
        finally:
            held.close()
        copy_back = json.loads(self.path.read_text(encoding="utf-8"))
        copy_back["wallet"]["stubs"] = 9000
        self.path.write_text(json.dumps(copy_back), encoding="utf-8")
        progress_file.flush_all()
        profile.sync()  # what the server does after each retry
        state = copy.deepcopy(profile.data)
        state["squad_name"] = "After the copy"
        profile.save(state)
        self.assertEqual(stubs_in(self.path), 9000)
        self.assertEqual(profile.data["wallet"]["stubs"], 9000)

    def test_a_refused_first_save_writes_nothing_later(self):
        with mock.patch.object(progress_file, "_put", side_effect=full_disk):
            with self.assertRaises(OSError):
                make(self.path)  # the server stops here and never answers the game
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.folder.glob("player.unsaved*")), [])

    def test_the_server_retry_follows_a_put_back_file(self):
        import asyncio
        import server
        calls = []
        profile = mock.Mock(sync=lambda: calls.append("sync"))
        sleeps = iter([None, asyncio.CancelledError()])

        async def one_round(_):
            step = next(sleeps)
            if step is not None:
                raise step

        with mock.patch.object(server.asyncio, "sleep", one_round), \
                mock.patch.object(progress_file, "flush_all", side_effect=lambda *a, **k: calls.append("flush")):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(server.retry_waiting_saves(profile))
        self.assertEqual(calls, ["flush", "sync"])

if __name__ == "__main__":
    unittest.main()
