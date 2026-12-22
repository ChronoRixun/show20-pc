"""A restarted local server still accepts the sign-in ticket the game already holds."""

import datetime
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from server import LocalSession


def session(ticket_file, lines=None):
    return LocalSession(None, 10200, log=(lines.append if lines is not None else (lambda _: None)),
                        ticket_file=ticket_file)


class ReconnectTicketTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)
        self.file = self.folder / "session-ticket.json"

    def test_a_restarted_server_accepts_the_ticket_the_game_holds(self):
        held = session(self.file).issue_ticket()
        restarted = session(self.file)
        self.assertTrue(restarted.matches_ticket(held))
        self.assertEqual(restarted.issue_ticket(), held)  # a new sign-in keeps the same ticket

    def test_without_a_ticket_file_it_works_as_before(self):
        first = session(None)
        held = first.issue_ticket()
        self.assertTrue(first.matches_ticket(held))
        self.assertFalse(session(None).matches_ticket(held))

    def test_an_expired_ticket_is_not_accepted(self):
        old = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=5)
        self.file.write_text(json.dumps({"expiry": old.isoformat()}), encoding="ascii")
        restarted = session(self.file)
        self.assertIsNone(restarted.valid_ticket)
        fresh = restarted.issue_ticket()
        self.assertTrue(restarted.matches_ticket(fresh))
        self.assertGreater(datetime.datetime.fromisoformat(json.loads(self.file.read_text())["expiry"]), old)

    def test_a_damaged_or_odd_ticket_file_is_ignored(self):
        far = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=30)
        for text in ("", "{", '{"expiry": 5}', '{"expiry": "2026-12-24T01:00:00"}', json.dumps({"expiry": far.isoformat()})):
            with self.subTest(text=text[:30]):
                self.file.write_text(text, encoding="ascii")
                restarted = session(self.file)
                self.assertIsNone(restarted.valid_ticket)
                self.assertTrue(restarted.matches_ticket(restarted.issue_ticket()))

    def test_a_ticket_that_cannot_be_kept_still_signs_in(self):
        lines = []
        first = session(self.file, lines)
        with mock.patch.object(Path, "replace", side_effect=PermissionError(13, "denied")):
            held = first.issue_ticket()
        self.assertTrue(first.matches_ticket(held))
        self.assertTrue(any("ticket not kept" in line for line in lines))
        self.assertFalse(self.file.exists())
        self.assertEqual([p.name for p in self.folder.iterdir()], [])


if __name__ == "__main__":
    unittest.main()
