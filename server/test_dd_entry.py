import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from dd import DDRequestError, LocalProfile, load_catalog
from server import LocalSession


class DDEntryTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".dd-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.addCleanup(self.folder.rmdir)
        self.addCleanup(self.remove_fixture_files)

    def remove_fixture_files(self):
        for fixture in self.folder.iterdir():
            fixture.unlink()

    def open_profile(self, name="player", collection="all", catalog=None, stubs=1000):
        return LocalProfile(self.folder / f"{name}.json", starting_stubs=stubs, starting_tickets=0,
                            collection=collection, catalog={} if catalog is None else catalog)

    def reply(self, profile, name, params=None, blobs=None):
        listener = LocalSession(None, 10200, profile=profile)
        xml = listener.service_reply(name, json.dumps(params or {}), blobs or {}, None)
        self.assertIsNotNone(xml, name)
        root = ET.fromstring(xml)
        self.assertEqual(root.findtext("status/id"), "0")
        return root.find("response")

    def test_fresh_team_creation_and_restart(self):
        p = self.open_profile()
        state = self.reply(p, "arena_team.check_arena_state").find("container/hash")
        self.assertEqual(state.get("has_team"), "0")
        self.assertEqual(state.get("needs_draft"), "0")
        team = self.reply(p, "arena_team.create", {
            "name": "Local & Friends", "abbreviation": "LAF", "location": "Chicago",
            "primary_hue": 180, "audio_comm_name": -1,
        }).find("arena_team")
        self.assertEqual(team.get("id"), "10001")
        self.assertEqual(team.get("name"), "Local & Friends")
        self.reply(p, "arena_team.create", {"name": "Duplicate"})
        p = self.open_profile(stubs=7000)
        self.assertEqual(self.reply(p, "arena_team.view").find("arena_team").get("name"), "Local & Friends")
        state = self.reply(p, "arena_team.check_arena_state").find("container/hash")
        self.assertEqual((state.get("has_team"), state.get("onramp_done")), ("1", "1"))
        self.assertEqual(self.reply(p, "universal_profile.update_currency").find("wallet").get("currency"), "1000")
        self.assertEqual(self.reply(self.open_profile("second"), "arena_team.check_arena_state")
                         .find("container/hash").get("has_team"), "0")

    def test_uniform_stadium_and_logo_persist(self):
        p = self.open_profile()
        self.reply(p, "arena_team.create")
        self.reply(p, "arena_team.update_uniform", {"uniform_cap_home": [4, -1, 7], "home_uniform_id": 3})
        self.reply(p, "arena_team.update_home_stadium", {"home_stadium_id": 8})
        for _ in range(2):
            self.reply(p, "arena_team.upload_creation", {"logo_version": 0}, {"data": b"logo fixture"})
        p = self.open_profile()
        team = self.reply(p, "arena_team.view").find("arena_team")
        self.assertEqual(team.get("uniform_cap_home"), "4,-1,7,")
        self.assertEqual(p.data["team"]["home_uniform_id"], 3)
        self.assertNotIn("home_uniform_team_id", team.attrib)
        self.assertEqual(team.get("stadium_id"), "8")
        self.assertEqual(team.get("logo_version"), "1")

    def test_empty_inventory_lineup_and_tutorial(self):
        p = self.open_profile()
        self.reply(p, "arena_team.create")
        self.assertEqual(list(self.reply(p, "inventory.view").find("items")), [])
        lineup = self.reply(p, "arena_squad.generate_lineup").find("arena_lineups")
        self.assertEqual([child.tag for child in lineup], ["stats", "lineup", "bench", "starters", "relief"])
        for route in ("arena_squad.generate_lineup", "arena_squad.view_lineup", "arena_squad.change"):
            attrs = self.reply(p, route).find("arena_lineups").attrib
            self.assertEqual([int(attrs[key]) for key in ("draft_state", "wins", "losses")], [0, 0, 0])
        self.reply(p, "arena_squad.rename", {"name": "Bench & Staff"})
        self.assertEqual(self.reply(self.open_profile(), "arena_squad.view_lineup").find("arena_lineups").get("name"),
                         "Bench & Staff")
        progress = self.reply(p, "arena_tutorial.get_user_progress")
        self.assertEqual(progress.find("dd_tutorial_tasks/task").get("complete"), "1")

    def test_playnow_preserves_default_coefficients(self):
        p = self.open_profile()
        self.assertIsNone(self.reply(p, "playnow_settings.view").find("playnow_settings"))

    def test_empty_mission_lists_have_no_refresh_or_timed_fields(self):
        p = self.open_profile()
        for route in ("mission.view_slots", "mission.view_group"):
            missions = self.reply(p, route).find("missions")
            self.assertIsNotNone(missions)
            self.assertEqual(missions.attrib, {})
            self.assertEqual(list(missions), [])

    def test_collection_modes_grant_idempotently(self):
        path = self.folder / "catalogue.json"
        records = [
            {"id": 100, "roster_player_id": 20, "team_id": 0, "position": 6,
             "rarity_id": 0, "name": "Test starter", "starter": True},
            {"id": 200, "roster_player_id": 30, "team_id": 1, "position": 0,
             "rarity_id": 3, "name": "Test reserve"},
        ]
        path.write_text(json.dumps(records), encoding="utf-8")
        catalog = load_catalog(path)
        all_cards = self.open_profile("all", catalog=catalog)
        fresh_cards = self.open_profile("fresh", collection="fresh", catalog=catalog)
        self.assertEqual(all_cards.data["inventory"], {"100": 1, "200": 1})
        self.assertEqual(fresh_cards.data["inventory"], {})
        self.reply(fresh_cards, "arena_team.create")
        self.assertEqual(self.open_profile("fresh", collection="fresh", catalog=catalog).data["inventory"],
                         {"100": 1})
        self.assertEqual(len(self.reply(all_cards, "arena_squad.filter_inventory").find("arena_cards")), 2)
        self.assertEqual(self.reply(all_cards, "arena_squad.rarity_counts")
                         .find("counts/position[@id='8']/rarity[@id='0']").get("amount"), "1")

    def test_content_actions_refused_without_changing_state(self):
        p = self.open_profile()
        before = p.path.read_bytes()
        listener = LocalSession(None, 10200, profile=p)
        with self.assertRaises(DDRequestError):
            listener.service_reply("inventory.quick_sell", '{"id":123}', {}, None)
        self.assertIsNone(listener.service_reply("unknown.route", "{}", {}, None))
        self.assertEqual(p.path.read_bytes(), before)
