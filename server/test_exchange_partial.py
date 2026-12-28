"""A smaller trade keeps its value, as in the original game (a recording of the real game, 2026-12-23).

Every card is worth 100 and every goal is a multiple of 100, so the goal can be met exactly: only the copies
still needed are taken, and extra copies stay with the player.
"""
import copy
import importlib.util
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from test_exchanges import ExchangeTests


class PartialExchangeTests(ExchangeTests):
    def setUp(self):
        super().setUp()
        self.spare, self.last, self.locked = self.seed("fresh")
        self.mission = self.offer()

    def progress(self):
        return self.feed(self.mission).find("mission").get("current_progress")

    def inventory(self, item=None):
        return self.profile.data["inventory"][item or self.spare]

    def test_a_partial_trade_takes_the_cards_and_keeps_the_value(self):
        self.assertEqual(self.progress(), "0")
        self.assertEqual(self.advance(self.mission, self.spare, "2").get("state_id"), "0")
        self.assertEqual(self.inventory(), 5)
        self.assertEqual(self.packs(), [])
        self.assertEqual(self.progress(), "200")
        self.assertTrue(any("exchange_partial" in line and "spent=2 progress=200/300" in line for line in self.log))

    def test_several_partial_trades_finish_the_exchange(self):
        for expected in ("100", "200"):
            self.assertEqual(self.advance(self.mission, self.spare, "1").get("state_id"), "0")
            self.assertEqual(self.progress(), expected)
        self.assertEqual(self.advance(self.mission, self.spare, "1").get("state_id"), "1")
        self.assertEqual(self.inventory(), 4)
        self.assertEqual(len(self.packs()), 1)
        self.assertEqual(self.progress(), "300")
        self.assertNotEqual(self.offer(), self.mission, "a new offer starts from 0")

    def test_exactly_the_goal_in_one_trade_is_unchanged(self):
        self.assertEqual(self.advance(self.mission, self.spare, "3").get("state_id"), "1")
        self.assertEqual(self.inventory(), 4)
        self.assertEqual(len(self.packs()), 1)

    def test_extra_copies_are_never_taken(self):
        self.assertEqual(self.advance(self.mission, self.spare, "5").get("state_id"), "1")
        self.assertEqual(self.inventory(), 4, "only the three needed copies go")
        self.assertEqual(len(self.packs()), 1)

    def test_extra_copies_after_a_partial_trade_are_never_taken(self):
        self.advance(self.mission, self.spare, "2")
        self.feed(self.mission)
        self.assertEqual(self.advance(self.mission, self.spare, "3").get("state_id"), "1")
        self.assertEqual(self.inventory(), 4, "two before, then the one still needed")
        self.assertEqual(len(self.packs()), 1)

    def test_extra_copies_of_a_second_card_stay(self):
        state = copy.deepcopy(self.profile.data)
        state["inventory"][self.last] = 4
        self.profile.save(state)
        first, second = sorted((self.spare, self.last), key=int)
        self.assertEqual(self.advance(self.mission, f"{first},{second}", "2,3").get("state_id"), "1")
        self.assertEqual(self.inventory(first) + self.inventory(second), 7 + 4 - 3)
        self.assertEqual(len(self.packs()), 1)

    def test_the_same_request_again_takes_nothing_until_the_page_reloads(self):
        self.advance(self.mission, self.spare, "1")
        self.assertEqual(self.advance(self.mission, self.spare, "1").get("state_id"), "0")
        self.assertEqual(self.inventory(), 6, "a repeat before the reload takes nothing")
        self.assertEqual(self.progress(), "100")
        self.advance(self.mission, self.spare, "1")
        self.assertEqual(self.inventory(), 5, "after the reload the same selection is a new trade")
        self.assertEqual(self.progress(), "200")

    def test_the_last_trade_replays_as_complete(self):
        self.advance(self.mission, self.spare, "2")
        self.feed(self.mission)
        paid = self.advance(self.mission, self.spare, "1")
        self.assertEqual(paid.get("state_id"), "1")
        self.assertEqual(self.advance(self.mission, self.spare, "1").get("state_id"), "1")
        self.assertEqual(self.inventory(), 4)
        self.assertEqual(len(self.packs()), 1)

    def test_progress_survives_a_restart(self):
        self.advance(self.mission, self.spare, "2")
        self.open("fresh")
        self.assertEqual(self.progress(), "200")
        self.assertEqual(self.advance(self.mission, self.spare, "1").get("state_id"), "1")
        self.assertEqual(len(self.packs()), 1)

    def test_a_failed_save_takes_nothing(self):
        snapshot = self.path.read_bytes()
        with patch.object(self.profile, "save", side_effect=OSError("fixture write failed")):
            with self.assertRaises(OSError):
                self.advance(self.mission, self.spare, "2")
        self.assertEqual(self.path.read_bytes(), snapshot)
        self.open("fresh")
        self.assertEqual(self.progress(), "0")

    def test_a_profile_from_before_the_change_starts_at_zero(self):
        offer = self.profile.data["exchanges"]["offers"][self.mission]
        self.assertNotIn("progress", offer)
        self.assertEqual(self.progress(), "0")
        self.assertEqual(self.advance(self.mission, self.spare, "3").get("state_id"), "1")

    def test_a_saved_value_never_reaches_the_goal_by_itself(self):
        state = copy.deepcopy(self.profile.data)
        state["exchanges"]["offers"][self.mission]["progress"] = 5000
        self.profile.save(state)
        self.assertEqual(self.progress(), "200")
        self.assertEqual(self.packs(), [])
        self.assertEqual(self.advance(self.mission, self.spare, "1").get("state_id"), "1")
        self.assertEqual(self.inventory(), 6)

    def test_the_released_server_opens_a_new_save_unharmed(self):
        # 0.1.5's exchanges.py (tag set-v0.1.5; main moved on with 0.1.6-beta.1) on a save with partial progress: it ignores the value and still trades.
        old = subprocess.run(["git", "show", "set-v0.1.5:server/exchanges.py"], capture_output=True,
                             cwd=Path(__file__).resolve().parent, check=False)
        if old.returncode:
            self.skipTest("git history is not available")
        self.advance(self.mission, self.spare, "1")
        module_path = self.folder / "exchanges_015.py"
        module_path.write_bytes(old.stdout)
        self.addCleanup(module_path.unlink, missing_ok=True)
        spec = importlib.util.spec_from_file_location("exchanges_015", module_path)
        released = importlib.util.module_from_spec(spec)
        sys.modules["exchanges_015"] = released
        self.addCleanup(sys.modules.pop, "exchanges_015", None)
        spec.loader.exec_module(released)
        self.session.exchanges = released.Exchanges(self.profile, self.session.shop, self.log.append)
        self.assertEqual(self.progress(), "0")
        self.assertEqual(self.advance(self.mission, self.spare, "3").get("state_id"), "1")
        self.assertEqual(self.inventory(), 3)
        self.assertEqual(len(self.packs()), 1)


del ExchangeTests  # its tests run from test_exchanges.py
