import copy
import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from dd import DDRequestError, TEAM_ID, LocalProfile, load_catalog
from pack_types import BY_KEY
from protocol import ACCOUNT_ID
from shop import OFFER_BASE, grant_pack, instance_id
from server import LocalSession
from test_cpu import catalogue, game_data
from test_profile_save import remove_profile_copies



def installed_catalogue(test, name):
    """A catalogue built from the player's own game files; a fresh checkout has none, so skip."""
    path = Path(__file__).with_name(name)
    if not path.is_file():
        test.skipTest(f"{name} has not been built from the game files")
    return load_catalog(path)

class PackShopTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".shop-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.path = self.folder / "player.json"
        self.addCleanup(self.folder.rmdir)
        self.addCleanup(remove_profile_copies, self.folder)
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.catalog = catalogue()
        for index, (attrs, _) in enumerate(self.catalog.values()):
            attrs["rarity_id"] = str(index % 5)
        self.log = []

    def open(self, *, collection="all", stubs=1000):
        self.profile = LocalProfile(self.path, starting_stubs=stubs, starting_tickets=0,
                                    collection=collection, catalog=self.catalog)
        self.session = LocalSession(None, 10200, profile=self.profile, log=self.log.append)

    def dispatch(self, route, *, blob=None, **params):
        xml = self.session.service_reply(route, json.dumps(params), {} if blob is None else {"game_data": blob}, None)
        self.assertIsNotNone(xml, route)
        doc = ET.fromstring(xml)
        self.assertEqual(doc.findtext("status/id"), "0", route)
        return doc.find("response")

    def shelf(self):
        return self.dispatch("show_shop_product.view", filter="PACKS").findall("products/product")

    def buy(self, product):
        return self.dispatch("show_shop_product.buy", product_id=int(product.get("id")), quantity=1).find("purchase")

    def packs(self, route="inventory.view_packs"):
        return self.dispatch(route).findall("items/item")

    def test_low_wallet_keeps_offer_and_leaves_save_intact(self):
        self.open(stubs=199)
        product = self.shelf()[0]
        self.assertEqual(product.get("cost"), "200")
        snapshot = self.path.read_bytes()
        with self.assertRaisesRegex(DDRequestError, "Not enough Stubs"):
            self.buy(product)
        self.assertEqual(self.path.read_bytes(), snapshot)
        self.assertEqual(self.packs(), [])
        self.assertEqual(self.shelf()[0].get("id"), product.get("id"))

    def test_offer_replays_across_restart_and_shelf_refresh(self):
        self.open()
        products = self.shelf()
        self.assertEqual([row.get("texture_name") for row in products[:2]], ["PACK_THESHOW", "PACK_BALLINHABIT"])
        product = products[0]
        bought = self.buy(product)
        self.assertEqual(bought.get("item_type_id"), "4")
        self.open()
        self.assertEqual(self.buy(product).attrib, bought.attrib)
        owned, = self.packs()
        self.assertEqual(owned.get("quantity"), "1")
        self.assertEqual(owned.get("type_id"), "4")
        self.assertNotEqual(owned.get("id"), product.get("id"))
        pending = self.dispatch("inventory.check_pending_items")
        self.assertEqual(pending.find("items/item").get("id"), owned.get("id"))
        self.assertEqual(pending.find("final_result").attrib, {
            "winning_index": "-1", "last_index": "0", "has_more": "false",
        })
        self.dispatch("show_shop_product.purchase_complete", purchase_uuid=bought.get("uuid"))
        self.dispatch("show_shop_product.purchase_complete", purchase_uuid=bought.get("uuid"))
        refreshed = self.shelf()[0]
        self.assertNotEqual(refreshed.get("id"), product.get("id"))
        self.assertEqual(self.buy(product).attrib, bought.attrib)
        self.assertEqual(self.profile.wallet["stubs"], 800)
        self.assertNotEqual(self.buy(refreshed).get("uuid"), bought.get("uuid"))
        self.assertEqual(self.profile.wallet["stubs"], 600)
        self.assertEqual(len({item.get("id") for item in self.packs()}), 2)

    def test_open_replay_keeps_duplicate_quantities_and_wallet(self):
        self.open()
        premium = self.shelf()[1]
        self.buy(premium)
        pack_id = self.packs()[0].get("id")
        first = self.dispatch("inventory.open_pack", item_id=pack_id)
        reveal = first.findall("items/item")
        self.assertEqual(len({item.get("id") for item in reveal}), 4)
        self.assertIn(reveal[-1].get("rarity_id"), ("3", "4"))
        for item in reveal:
            self.assertEqual((item.get("quantity"), item.get("is_new"), item.get("quick_sell_value")),
                             ("2", "0", "0"))
        self.open()
        saved = self.path.read_bytes()
        self.assertEqual(ET.tostring(self.dispatch("inventory.open_pack", item_id=pack_id)), ET.tostring(first))
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(self.profile.wallet["stubs"], 500)
        self.assertEqual(self.packs(), [])
        self.assertEqual(self.packs("inventory.check_pending_items"), [])
        owned = self.dispatch("inventory.view")
        for item in reveal:
            self.assertEqual(owned.find(f"items/item[@id='{item.get('id')}']").get("quantity"), "2")

    def test_first_pack_management_entry_uses_the_owned_shelf(self):
        self.open()
        first_list = "arena_tutorial.inventory.view_packs"
        first_open = "arena_tutorial.inventory.open_pack"
        self.assertEqual(self.packs(first_list), [])
        product = self.shelf()[0]
        purchase = self.buy(product)
        self.dispatch("show_shop_product.purchase_complete", purchase_uuid=purchase.get("uuid"))
        first, = self.packs(first_list)
        normal, = self.packs()
        self.assertEqual(ET.tostring(first), ET.tostring(normal))
        self.assertEqual(first.get("texture_name"), "PACK_THESHOW")
        with self.assertRaisesRegex(DDRequestError, "item ID"):
            self.dispatch(first_open)
        revealed = self.dispatch(first_open, item_id=first.get("id"))
        self.assertEqual(len(revealed.findall("items/item")), 4)
        self.assertEqual(self.packs(first_list), [])
        self.assertEqual(self.profile.wallet["stubs"], 800)

    def test_fresh_can_earn_first_pack_and_add_new_cards(self):
        self.open(collection="fresh", stubs=0)
        self.assertFalse(self.profile.data["inventory"])
        self.dispatch("arena_team.create", name="Home Club")
        starter = set(self.profile.data["inventory"])
        self.assertEqual(len(starter), 27)
        self.assertEqual(len(self.profile.data["squad"]["bench"]), 5)
        roster = self.dispatch("arena_team.view", player_id=ACCOUNT_ID).find("arena_players")
        self.assertEqual(len(roster), 26)
        self.dispatch("game_player.create_game_and_join_server_cpu")
        self.dispatch("arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=1)
        self.dispatch("mlb_game.create", blob=game_data(str(uuid.uuid4()), innings=1))
        self.assertEqual(self.profile.wallet["stubs"], 200)
        self.buy(self.shelf()[0])
        pack = self.packs()[0].get("id")
        with patch("shop.RANDOM.choice", side_effect=lambda items: next(
                (item for item in items if item not in starter), items[0])):
            reveal = self.dispatch("inventory.open_pack", item_id=pack).findall("items/item")
        newly_owned = {item.get("id") for item in reveal if item.get("is_new") == "1"}
        self.assertTrue(newly_owned)
        self.open(collection="fresh")
        collection = {item.get("id") for item in self.dispatch("inventory.view_collection").findall("items/item")}
        self.assertEqual(collection, starter | newly_owned)
        self.assertEqual(self.profile.wallet["stubs"], 0)

    def test_market_and_paid_checkout_remain_disabled(self):
        self.open()
        self.assertEqual(self.dispatch("show_shop_product.view_psn").findall("products/product"), [])
        self.assertEqual(self.dispatch("show_shop_product.view", filter="STUBS").findall("products/product"), [])
        self.assertEqual(self.dispatch("marketplace.view").findall("items/item"), [])
        before = self.path.read_bytes()
        for route in ("show_shop_product.redeem", "marketplace.submit_order", "marketplace.cancel_order",
                      "inventory.quick_sell"):
            with self.subTest(route=route), self.assertRaises(DDRequestError):
                self.dispatch(route)
        self.assertEqual(self.path.read_bytes(), before)

    def product(self, name):
        return next(row for row in self.shelf() if row.get("name") == name)

    def test_bundle_bulk_and_rotating_offer_keep_every_purchase(self):
        self.open(stubs=100_000)
        bundle = self.product("The Show 5-Pack Box")
        key = int(bundle.get("id"))
        price = int(bundle.get("cost"))
        self.assertEqual((bundle.get("purchase_limit"), bundle.get("time_remaining")), ("0", "0"))
        first = self.dispatch("show_shop_product.buy", product_id=key, quantity=2).find("purchase")
        self.assertEqual(len(self.packs()), 10)
        self.open()
        self.assertEqual(self.dispatch("show_shop_product.buy", product_id=key, quantity=2).find("purchase").attrib,
                         first.attrib)
        self.assertEqual(self.profile.wallet["stubs"], 100_000 - 2 * price)
        with self.assertRaisesRegex(DDRequestError, "different quantity"):
            self.dispatch("show_shop_product.buy", product_id=key, quantity=1)
        self.buy(self.product("The Show 5-Pack Box"))
        self.assertEqual(len(self.packs()), 15)
        self.assertEqual(self.profile.wallet["stubs"], 100_000 - 3 * price)

    def test_team_pack_keeps_club_and_copies_above_999(self):
        self.open()
        state = dict(self.profile.data, inventory={key: 999 for key in self.catalog})
        self.profile.save(state)
        self.buy(self.product("Baltimore Orioles Team Pack"))
        cards = self.dispatch("inventory.open_pack", item_id=self.packs()[0].get("id")).findall("items/item")
        self.assertEqual(len(cards), 4)
        self.assertTrue(all(card.get("team_id") == "0" and card.get("quantity") == "1000" for card in cards))

    def test_choice_candidates_and_receipt_survive_two_restarts(self):
        players = (("Luis Robert", 99), ("Nolan Ryan", 99), ("Rogers Hornsby", 99),
                   ("Kenny Lofton", 98), ("Eric Gagne", 98), ("Jorge Posada", 96))
        for index, (name, rating) in enumerate(players, 3000):
            card = next(iter(self.catalog.values()))[0]
            first, last = name.split()
            self.catalog[str(index)] = (dict(card, id=str(index), roster_player_id=str(index), name=name,
                                             first_name=first, last_name=last, series="Awards",
                                             rarity_id="4", rank=str(rating)), False)
        self.open(stubs=50_000)
        product = self.product("Beach Ball Choice Pack")
        self.assertEqual(product.get("item_type_id"), "6")
        receipt = self.buy(product)
        self.assertEqual(receipt.get("item_type_id"), "6")
        owned = self.packs()[0]
        key = owned.get("id")
        self.assertEqual((owned.get("type_id"), owned.get("item_draft_pack_id")), ("6", key))
        before = dict(self.profile.data["inventory"])
        first = self.dispatch("inventory.draft_pack_open", item_id=key)
        cards = first.findall("draft/picks_current/item")
        self.assertEqual(len(cards), 3)
        self.assertTrue(all(card.get("rank") == "99" for card in cards)
                        or all(96 <= int(card.get("rank")) <= 98 for card in cards))
        self.assertEqual(self.profile.data["inventory"], before)
        self.open()
        self.assertEqual(ET.tostring(self.dispatch("inventory.draft_pack_open", item_id=key)), ET.tostring(first))
        selected = cards[0].get("id")
        params = dict(item_draft_pack_id=key, current_round=0, item_pick_ids=selected)
        with self.assertRaises(DDRequestError):
            self.dispatch("inventory.draft_pack_submit_picks", **dict(params, item_pick_ids="1"))
        done = self.dispatch("inventory.draft_pack_submit_picks", **params)
        self.assertEqual(done.find("draft").get("picks_total"), "0")
        self.assertEqual(done.find("draft/picks_previous/item").get("id"), selected)
        self.assertEqual(self.profile.data["inventory"], dict(before, **{selected: 2}))
        self.open()
        self.assertEqual(ET.tostring(self.dispatch("inventory.draft_pack_submit_picks", **params)), ET.tostring(done))
        self.assertEqual(self.packs(), [])
        self.assertEqual(self.profile.wallet["stubs"], 10_000)

    def test_original_unopened_pack_survives_catalogue_expansion(self):
        self.open()
        offer_id = str(OFFER_BASE + 1)
        state = dict(self.profile.data, shop={"offers": {offer_id: {
            "receipt": str(uuid.uuid4()),
            "pack": {"name": "Legacy Show Pack", "texture": "PACK_THESHOW", "cost": 200,
                     "draws": [[50, 32, 12, 5, 1]] * 4},
        }}})
        self.profile.save(state)
        self.open()
        self.assertEqual(self.packs()[0].get("id"), instance_id(offer_id))
        self.assertEqual(len(self.dispatch("inventory.open_pack", item_id=instance_id(offer_id))
                             .findall("items/item")), 4)

    def test_multiple_picks_are_distinct_and_replay_in_any_order(self):
        for index in range(3):
            item = str(4000 + index)
            card = next(iter(self.catalog.values()))[0]
            self.catalog[item] = (dict(card, id=item, roster_player_id=item, rarity_id="4", rank="91",
                                       series="Topps Now"), False)
        self.open(stubs=2000)
        self.buy(self.product("Topps Now Launch Choice Pack"))
        key = self.packs()[0].get("id")
        opened = self.dispatch("inventory.draft_pack_open", item_id=key).find("draft")
        self.assertEqual(opened.get("picks_total"), "2")
        ids = [row.get("id") for row in opened.findall("picks_current/item")]
        query = dict(item_draft_pack_id=key, current_round=0)
        with self.assertRaises(DDRequestError):
            self.dispatch("inventory.draft_pack_submit_picks", **query, item_pick_ids=f"{ids[0]},{ids[0]}")
        first = self.dispatch("inventory.draft_pack_submit_picks", **query, item_pick_ids=",".join(ids[:2]))
        again = self.dispatch("inventory.draft_pack_submit_picks", **query, item_pick_ids=",".join(ids[1::-1]))
        self.assertEqual(ET.tostring(first), ET.tostring(again))
        self.assertEqual(len(first.findall("draft/picks_previous/item")), 2)

    def test_level_80_offers_the_five_documented_players(self):
        for filename in ("catalogue-local.json", "catalogue-108.json"):
            with self.subTest(catalogue=filename):
                self.catalog = installed_catalogue(self, filename)
                self.open()
                state = copy.deepcopy(self.profile.data)
                item_id = grant_pack(state, BY_KEY["xp-high"])
                self.profile.save(state)
                draft = self.dispatch("inventory.draft_pack_open", item_id=item_id).find("draft")
                self.assertEqual(draft.get("picks_total"), "1")
                names = [item.get("name") for item in draft.findall("picks_current/item")]
                self.assertCountEqual(names, ["Corey Kluber", "Hal Newhouser", "Rollie Fingers", "Rickey Henderson",
                                              "Willie McCovey"])

    def test_headliners_remain_available_after_five_purchases(self):
        self.open(stubs=10_000)
        paid = set()
        for _ in range(6):
            product = self.product("Headliners Set 2")
            self.assertEqual(product.get("purchase_limit"), "0")
            paid.add(self.buy(product).get("uuid"))
        self.assertEqual(len(paid), 6)
        self.assertEqual(len(self.packs()), 6)
        self.assertEqual(self.profile.wallet["stubs"], 10_000 - 6 * 900)
