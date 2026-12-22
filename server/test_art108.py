import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from dd import LocalProfile
from pack_types import BY_KEY, PACK_ART_108
from server import LocalSession
from test_cpu import catalogue
from test_profile_save import remove_profile_copies


class ArtOverlayResponses(unittest.TestCase):
    def setUp(self):
        folder = Path(__file__).resolve().parent / f".art-test-{uuid.uuid4().hex}"
        folder.mkdir()
        self.path = folder / "fixture.json"
        self.addCleanup(folder.rmdir)
        self.addCleanup(remove_profile_copies, folder)
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.cards = catalogue()
        for index, (card, _) in enumerate(self.cards.values()):
            card["rarity_id"] = str(index % 5)

    def session(self, art_108=False):
        profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0, collection="all", catalog=self.cards)
        return LocalSession(None, 10200, profile=profile, log=lambda _: None,
                            enabled=("conquest", "showdown"), art_108=art_108)

    def reply(self, session, route, **params):
        value = session.service_reply(route, json.dumps(params), {}, None)
        doc = ET.fromstring(value)
        self.assertEqual(doc.findtext("status/id"), "0", route)
        return doc.find("response")

    def test_pack_faces_use_known_keys_and_do_not_change_offers_or_saved_packs(self):
        self.assertEqual(len(PACK_ART_108), 27)
        self.assertLessEqual(PACK_ART_108.keys(), BY_KEY.keys())
        old, new = self.session(), self.session(art_108=True)
        for key, texture in PACK_ART_108.items():
            self.assertEqual(old.shop.pack_texture(BY_KEY[key]), BY_KEY[key]["texture"])
            self.assertEqual(new.shop.pack_texture(BY_KEY[key]), texture)
        self.assertEqual(new.shop.pack_texture(BY_KEY["headliners-26"]), "PACK_SET1")

        def product(session):
            shelf = self.reply(session, "show_shop_product.view", filter="PACKS")
            return shelf.find("products/product[@name='Headliners Set 2']")

        old_offer = product(old)
        snapshot = self.path.read_bytes()
        new = self.session(art_108=True)
        self.assertEqual(product(new).attrib, dict(old_offer.attrib, texture_name="PACK_SET2"))
        self.assertEqual(self.path.read_bytes(), snapshot)

        self.reply(new, "show_shop_product.buy", product_id=old_offer.get("id"), quantity=1)
        snapshot = self.path.read_bytes()
        remaining = self.session()
        for route in ("inventory.view_packs", "inventory.check_pending_items"):
            new_item = self.reply(new, route).find("items/item").attrib
            old_item = self.reply(remaining, route).find("items/item").attrib
            self.assertEqual(new_item, dict(old_item, texture_name="PACK_SET2"))
            self.assertEqual(old_item["texture_name"], "PACK_SET1")
        self.assertEqual(self.path.read_bytes(), snapshot)

    def test_mode_art_and_moment_cache_key_follow_the_switch(self):
        old, new = self.session(), self.session(art_108=True)
        program = self.reply(new, "program.view", program_id=10101).find("program")
        self.assertEqual((program.get("texture_name"), program.get("texture_name_bkg")),
                         ("COLLECT_1STINNING", "PRO_1STINN"))
        listed = self.reply(new, "program.list", program_group_id=10000).find(".//program[@id='10101']")
        self.assertEqual(listed.get("texture_name"), "PRO_TILE_1STINN")

        browser = self.reply(new, "singles_mission.view_groups").find("SinglesMissionGroups/Group")
        moment_set = self.reply(new, "singles_mission.view_sets").find("SinglesMissionGroup/Set")
        moment = self.reply(new, "singles_mission.view_missions").find("SinglesMissionSet/SinglesMission")
        self.assertEqual((browser.get("textureLarge"), browser.get("textureSmall")), ("MOM_1STINN", "MOM_1STINN_SM"))
        self.assertEqual((moment_set.get("TextureLarge"), moment_set.get("TextureSmall")),
                         ("MOM_1STINN", "MOM_1STINN_SM"))
        self.assertEqual(moment.get("Large_Texture"), "MOM_1STINN")
        self.assertNotEqual(self.reply(new, "singles_mission.get_checksum").find("Checksum").attrib,
                            self.reply(old, "singles_mission.get_checksum").find("Checksum").attrib)

        conquest = self.reply(new, "arena_quests.view_challenges").find("challenges/challenge")
        self.assertEqual((conquest.get("preview_texture"), conquest.get("texture_name")),
                         ("CONQUEST_STARTER_PREVIEW", "CONQUEST_STARTER"))
        self.assertEqual(self.reply(old, "arena_quests.view_challenges").find("challenges/challenge").get("texture_name"),
                         "CONQUEST_STARTER_PREVIEW")
        self.assertEqual(self.reply(new, "raids.enter").find("AvailableRaids/Raid").get("CoverTexture"),
                         "SHOWDOWN_1STINNING")
        self.assertEqual(self.reply(old, "raids.enter").find("AvailableRaids/Raid").get("CoverTexture"),
                         "SHOWDOWN_STARTER")
