import copy
import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from dd import LocalProfile
from server import LocalSession, parse_enabled
from test_cpu import catalogue


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".exchange-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.addCleanup(self.folder.rmdir)
        self.log = []
        self.catalog = catalogue()
        for index, (card, _) in enumerate(self.catalog.values()):
            card["rarity_id"] = str(index % 5)
        template = next(iter(self.catalog.values()))[0]
        for index in range(3):
            item = str(1500100 + index)
            self.catalog[item] = (dict(template, id=item, roster_player_id=str(19000 + index),
                                       rank="99", rarity_id="4", series="Disc Legends"), False)
        for mode in ("all", "fresh"):
            self.addCleanup((self.folder / f"{mode}.json").unlink, missing_ok=True)

    def open(self, mode="fresh", enabled=("exchanges",)):
        self.path = self.folder / f"{mode}.json"
        self.profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0,
                                    collection=mode, catalog=self.catalog)
        self.session = LocalSession(None, 10200, profile=self.profile, enabled=enabled, log=self.log.append)

    def request(self, route, **params):
        reply = self.session.service_reply(route, json.dumps(params), {}, None)
        self.assertIsNotNone(reply, route)
        root = ET.fromstring(reply)
        self.assertEqual(root.findtext("status/id"), "0", route)
        return root.find("response")

    def seed(self, mode):
        self.open(mode)
        self.request("arena_team.create", name="Fixture")
        state = copy.deepcopy(self.profile.data)
        assigned = {item for slots in state["squad"].values() for item, _ in slots}
        eligible = [item for item, (card, _) in self.catalog.items()
                    if item not in assigned and card["rarity_id"] == "0" and card["position"] != "0"]
        spare, last = eligible[:2]
        locked = next(item for item in assigned if self.catalog[item][0]["rarity_id"] == "0")
        state["inventory"].update({spare: 7, last: 1, locked: 9})
        self.profile.save(state)
        return spare, last, locked

    def offer(self):
        groups = self.request("mission.view_groups", mission_group_category="exchange")
        group = groups.find("mission_groups/mission_group")
        self.assertEqual((group.get("id"), group.get("texture_name")), ("63000", "EXCHANGE_PLAYERS"))
        rows = self.request("mission.view_group", mission_group_id=group.get("id")).findall("missions/mission")
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0].get("criteria_id"), "2")
        self.assertEqual(rows[0].find("reward/item").get("texture_name"), "PACK_EXCHANGE_BRONZE_LIVE")
        return rows[0].get("id")

    def feed(self, offer, page=1):
        return self.request("mission.view_exchange", mission_id=offer, page=page).find("feed")

    def advance(self, offer, items, quantities):
        return self.request("mission.advance", mission_id=offer, item_ids=items, item_qtys=quantities
                            ).find("advancement_results")

    def packs(self):
        return self.request("inventory.view_packs").findall("items/item")

    def test_repeatable_receipts_reconcile_both_profile_modes(self):
        for mode in ("fresh", "all"):
            with self.subTest(mode=mode):
                spare, last, locked = self.seed(mode)
                first = self.offer()
                feed = self.feed(first)
                self.assertEqual((feed.get("page"), feed.get("total_pages")), ("1", "1"))
                row, = feed.findall("items/item")
                self.assertEqual(row.get("id"), spare)
                self.assertEqual((row.get("quantity"), row.get("feed_value")), ("6", "100"))
                self.assertEqual(feed.find("mission").get("max_progress"), "300")

                paid = self.advance(first, f"{spare},", "3,")
                self.assertEqual(paid.get("state_id"), "1")
                self.assertEqual(self.profile.data["inventory"][spare], 4)
                self.assertEqual(len(self.packs()), 1)
                self.open(mode)
                self.assertEqual(self.feed(first).findall("items/item"), [])
                second = self.offer()
                self.assertNotEqual(second, first)
                self.assertEqual(ET.tostring(self.advance(first, spare, "3")), ET.tostring(paid))
                self.assertEqual(self.advance(first, spare, "2").get("state_id"), "0")
                self.assertEqual(self.advance(second, spare, "3").get("state_id"), "1")
                self.assertEqual(self.profile.data["inventory"][spare], 1)
                self.assertEqual(self.profile.data["inventory"][last], 1)
                self.assertEqual(self.profile.data["inventory"][locked], 9)
                self.assertEqual(len(self.packs()), 2)
                inventory = self.request("inventory.view")
                self.assertEqual(inventory.find(f"items/item[@id='{spare}']").get("quantity"), "1")

    def test_protected_last_wrong_rarity_and_malformed_selection_refuse(self):
        spare, last, locked = self.seed("all")
        offer = self.offer()
        other = next(item for item, (card, _) in self.catalog.items() if card["rarity_id"] != "0")
        snapshot = self.path.read_bytes()
        for items, qtys in ((locked, "3"), (last, "3"), (spare, "7"), (other, "3"),
                            (f"{spare},{spare}", "1,2"), (spare, "-3"), (spare, "2"), (spare, "3,1")):
            with self.subTest(items=items, qtys=qtys):
                self.assertEqual(self.advance(offer, items, qtys).get("state_id"), "0")
                self.assertEqual(self.path.read_bytes(), snapshot)
        self.assertEqual(self.packs(), [])

    def test_new_squad_assignment_is_checked_when_confirming(self):
        spare, _, _ = self.seed("fresh")
        offer = self.offer()
        self.assertIsNotNone(self.feed(offer).find(f"items/item[@id='{spare}']"))
        self.request("arena_squad.assign_player", type="bench", slot=0, item_mlb_player_id=spare)
        self.assertEqual(self.advance(offer, spare, "3").get("state_id"), "0")
        self.assertEqual(self.profile.data["inventory"][spare], 7)
        self.assertEqual(self.packs(), [])

    def test_failed_save_does_not_consume_or_grant(self):
        spare, _, _ = self.seed("fresh")
        offer = self.offer()
        snapshot = self.path.read_bytes()
        with patch.object(self.profile, "save", side_effect=OSError("fixture write failed")):
            with self.assertRaises(OSError):
                self.advance(offer, spare, "3")
        self.assertEqual(self.path.read_bytes(), snapshot)
        self.open()
        self.assertEqual(self.advance(offer, spare, "3").get("state_id"), "1")
        self.assertEqual(len(self.packs()), 1)

    def test_multi_card_selection_replays_after_reordering(self):
        first, second, _ = self.seed("fresh")
        state = copy.deepcopy(self.profile.data)
        state["inventory"][second] = 3
        self.profile.save(state)
        offer = self.offer()
        self.assertEqual(self.offer(), offer)
        paid = self.advance(offer, f"{first},{second}", "1,2")
        self.assertEqual(paid.get("state_id"), "1")
        self.assertEqual((self.profile.data["inventory"][first], self.profile.data["inventory"][second]), (6, 1))
        self.open()
        self.assertEqual(ET.tostring(self.advance(offer, f"{second},{first}", "2,1")), ET.tostring(paid))
        self.assertEqual(len(self.packs()), 1)

    def test_modes_are_independent(self):
        self.assertEqual(parse_enabled("conquest,exchanges"), {"conquest", "exchanges"})
        self.assertEqual(parse_enabled("all"), {"conquest", "exchanges", "showdown"})
        self.assertEqual(parse_enabled("none"), set())
        from types import SimpleNamespace
        from server import OPTIONAL_MODES, enabled_modes
        defaults = SimpleNamespace(enable=frozenset(OPTIONAL_MODES), disable=frozenset())
        self.assertEqual(enabled_modes(defaults), {"conquest", "exchanges", "showdown"})
        self.assertEqual(enabled_modes(SimpleNamespace(enable=defaults.enable, disable=parse_enabled("showdown"))),
                         {"conquest", "exchanges"})
        self.assertEqual(enabled_modes(SimpleNamespace(enable=defaults.enable, disable=parse_enabled("all"))), set())
        self.open("fresh", enabled=("exchanges",))
        self.assertIsNone(self.session.service_reply("arena_quests.view_challenges", "{}", {}, None))
        self.open("fresh", enabled=("conquest",))
        self.assertEqual(self.request("mission.view_groups", mission_group_category="exchange")
                         .findall("mission_groups/mission_group"), [])
