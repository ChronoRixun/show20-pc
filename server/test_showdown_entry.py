import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from dd import LocalProfile
from protocol import ACCOUNT_ID
from server import LocalSession, parse_enabled
from test_cpu import catalogue


class ShowdownEntryTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".showdown-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.path = self.folder / "fixture.json"
        self.addCleanup(self.folder.rmdir)
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.catalog = catalogue()
        player = next(iter(self.catalog.values()))[0]
        self.catalog["1003011"] = (
            dict(player, id="1003011", roster_player_id="3011", name="Jackie Robinson", first_name="Jackie",
                 last_name="Robinson", actionshot_handle="ROBINSON_JACKIE", has_actionshot="true",
                 rank="99", rarity_id="4", series="Disc Legends"), False,
        )
        self.log = []

    def open(self, enabled=("showdown",)):
        self.profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0,
                                    collection="fresh", catalog=self.catalog)
        self.session = LocalSession(None, 10200, profile=self.profile, enabled=enabled, log=self.log.append)

    def request(self, route, **params):
        return self.session.service_reply(route, json.dumps(params), {}, None)

    def test_select_contains_native_catalogue_and_featured_card(self):
        self.open()
        before = self.path.read_bytes()
        body = self.request("raids.enter", player_id=ACCOUNT_ID)
        root = ET.fromstring(body)
        self.assertEqual(root.findtext("status/id"), "0")
        available = root.findall("response/AvailableRaids/Raid")
        self.assertEqual(len(available), 1)
        raid = available[0]
        self.assertEqual((raid.get("Id"), raid.get("Name"), raid.get("CoverTexture")),
                         ("64001", "Starter Showdown", "SHOWDOWN_STARTER"))
        self.assertEqual((raid.get("IsCoop"), raid.get("Timed"), raid.get("EntryPrice")),
                         ("false", "false", "0"))
        self.assertEqual(json.loads(raid.get("DraftData")), {})
        self.assertEqual(root.findall("response/InProgressRaids/Raid"), [])
        self.assertIsNotNone(root.find("response/InProgressRaids"))
        self.assertIsNone(raid.find("RaidProgress"))
        nodes = raid.findall("Node")
        self.assertEqual([row.get("type") for row in nodes], ["3", "4"])
        self.assertEqual([row.find("Rewards").get("score_modifier") for row in nodes], ["1", "0"])
        self.assertTrue(all(row.find("Rewards/RaidItems") is not None for row in nodes))
        card, = raid.findall("Node/Rewards/PlayerItems/item")
        self.assertEqual((card.get("id"), card.get("roster_player_id"), card.get("type_id")), ("1003011", "3011", "0"))
        self.assertEqual((card.get("actionshot_handle"), card.get("quantity")), ("ROBINSON_JACKIE", "1"))
        self.assertEqual(card.get("has_actionshot"), "true")
        self.assertTrue(card.get("bat_hand").isdigit() and card.get("throw_hand").isdigit())
        self.open()
        self.assertEqual(self.request("raids.enter", player_id=str(ACCOUNT_ID)), body)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertNotIn("1003011", self.profile.data["inventory"])
        self.assertTrue(any("showdown_select raid=64001 available=1 in_progress=0 featured=1" in l for l in self.log))

    def test_no_featured_card_without_catalogue_still_has_cover(self):
        self.catalog = {}
        self.open()
        raid = ET.fromstring(self.request("raids.enter", player_id=ACCOUNT_ID)).find("response/AvailableRaids/Raid")
        self.assertEqual(raid.get("CoverTexture"), "SHOWDOWN_STARTER")
        self.assertEqual(raid.findall("Node/Rewards/PlayerItems/item"), [])

    def test_post_select_requests_remain_unanswered_and_options_are_independent(self):
        self.assertEqual(parse_enabled("showdown,conquest,exchanges"), {"showdown", "conquest", "exchanges"})
        self.open(enabled=("conquest", "exchanges"))
        self.assertIsNone(self.request("raids.enter", player_id=ACCOUNT_ID))
        self.open()
        self.assertIsNone(self.request("arena_quests.view_challenges"))
        self.assertEqual(ET.fromstring(self.request("mission.view_groups", mission_group_category="exchange"))
                         .findall("response/mission_groups/mission_group"), [])
        self.request("raids.enter", player_id=ACCOUNT_ID)
        before = self.path.read_bytes()
        blank = "00000000-0000-0000-0000-000000000000"
        for route, query in (
                ("raids.get_progress", {"team_id": blank}), ("raids.join_team", {"team_id": blank}),
                ("raids.create_team", {"raid_id": 64001}), ("raids.pay_entry_fees", {"raid_id": 64001}),
                ("raids.view_lineup", {"raid_team_id": blank}), ("raids.get_picks", {"raid_team_id": blank}),
                ("raids.start_node", {"team_id": blank, "node_index": 0})):
            with self.subTest(route=route):
                self.assertIsNone(self.request(route, **query))
        self.assertEqual(self.path.read_bytes(), before)
