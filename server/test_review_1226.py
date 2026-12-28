"""Show 21's three review findings (12-26), checked against Show 20's server.

2. A PC clock that was ahead and is corrected: does XP from play stop until real time catches up?
3. A pack from a newer version (unknown to this one): does it hide the other packs?
Fault 1 (choice offer saved before the card import) is answered by reading shop.choice_open: the offer is saved at
the first open and replayed; no Show 20 pack promises imported cards (the imported-only packs stay off the shelf until
an import supplies them). 1b doesn't apply: a pick adds one copy, no pack promises cards you don't own."""
import copy
import json
import time
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from cpu import STUBS_PER_GAME, XP_PER_GAME
from dd import LocalProfile
from pack_types import BY_KEY
from server import LocalSession
from shop import grant_pack
from test_cpu import catalogue, game_data, remove_profile_copies


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".review-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.path = self.folder / "player.json"
        self.addCleanup(self.folder.rmdir)
        self.addCleanup(remove_profile_copies, self.folder)
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.log = []
        self.catalog = catalogue()
        self.open()

    def open(self):
        self.profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0,
                                    collection="all", catalog=self.catalog)
        self.session = LocalSession(None, 10200, profile=self.profile, log=self.log.append)

    def dispatch(self, route, *, blob=None, **params):
        data = self.session.service_reply(route, json.dumps(params), {} if blob is None else {"game_data": blob}, None)
        self.assertIsNotNone(data, route)
        doc = ET.fromstring(data)
        self.assertEqual(doc.findtext("status/id"), "0", data[:300])
        return doc.find("response")

    def setup_game(self):
        self.dispatch("arena_team.create", name="Home Club")
        self.dispatch("arena_squad.swap_position", slot_from=0, slot_to=2)
        self.dispatch("game_player.create_game_and_join_server_cpu", **{"game[game_type]": "ARENA"})
        self.dispatch("arena_squad.get_loading_screen", home_team_id=10001, away_team_id=1)

    def test_2_clock_set_back_still_pays_play(self):
        """Game 1 while the PC clock is 30 days ahead, game 2 after it was corrected: both pay Stubs and XP."""
        self.setup_game()
        ahead = time.time() + 30 * 86400
        with patch("time.time", return_value=ahead):
            self.dispatch("mlb_game.create", blob=game_data(str(uuid.uuid4())))
        self.dispatch("game_player.create_game_and_join_server_cpu", **{"game[game_type]": "ARENA"})
        self.dispatch("mlb_game.create", blob=game_data(str(uuid.uuid4()), runs=6))
        wallet = self.dispatch("universal_profile.update_currency").find("wallet")
        self.assertEqual(wallet.get("currency"), str(1000 + 2 * STUBS_PER_GAME))
        xp = self.dispatch("universal_profile.update").find("universal_profile")
        self.assertEqual(xp.get("xp"), str(2 * XP_PER_GAME))

    def test_3_unknown_pack_from_newer_version_hides_no_other(self):
        """A pack this version doesn't know (key and art from a newer version) stays listed with the others."""
        state = copy.deepcopy(self.profile.data)
        known = next(pack for pack in BY_KEY.values() if "draws" in pack and "children" not in pack)
        grant_pack(state, known)
        newer = dict(copy.deepcopy(known), key="pack-from-a-newer-version", name="Newer Pack",
                     texture="PACK_FROM_A_NEWER_VERSION")
        grant_pack(state, newer)
        self.profile.save(state)
        self.open()
        items = self.dispatch("inventory.view_packs").findall("items/item")
        names = sorted(item.get("name") for item in items)
        self.assertEqual(names, sorted([known["name"], "Newer Pack"]))


if __name__ == "__main__":
    unittest.main()
