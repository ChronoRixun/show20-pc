"""Card import: a finished file replaces the old one even while another program reads the old one for a moment
(the launcher's import status, a virus scanner). Windows refuses os.replace while anybody has the old file open
(WinError 5), even with all sharing allowed; found by the launcher session on 12-26."""
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

from card_import import atomic_write


@unittest.skipUnless(os.name == "nt", "Windows refuses replacing an open file; other systems allow it")
class ReplaceWhileReadTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="replace-"))
        self.path = self.folder / "manifest.json"
        self.path.write_bytes(b"old")

    def tearDown(self):
        if getattr(self, "timer", None):
            self.timer.join()
        for item in self.folder.iterdir():
            item.unlink()
        self.folder.rmdir()

    def test_old_file_read_for_a_moment_is_still_replaced(self):
        reader = self.path.open("rb")
        self.timer = threading.Timer(0.5, reader.close)
        self.timer.start()
        atomic_write(self.path, b"new")
        self.assertEqual(self.path.read_bytes(), b"new")
        self.assertEqual([p.name for p in self.folder.iterdir()], ["manifest.json"])  # no .part left

    def test_old_file_held_too_long_fails_and_stays_whole(self):
        with self.path.open("rb"):
            started = time.monotonic()
            with self.assertRaises(PermissionError):
                atomic_write(self.path, b"new")
            self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.path.read_bytes(), b"old")
        self.assertEqual([p.name for p in self.folder.iterdir()], ["manifest.json"])


if __name__ == "__main__":
    unittest.main()
