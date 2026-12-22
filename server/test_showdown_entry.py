import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from dd import DDRequestError, LocalProfile
from protocol import ACCOUNT_ID
from server import LocalSession, parse_enabled
from test_cpu import catalogue
from test_profile_save import remove_profile_copies


class ShowdownEntryTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".showdown-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.path = self.folder / "fixture.json"
        self.addCleanup(self.folder.rmdir)
        self.addCleanup(remove_profile_copies, self.folder)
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

    def test_disabled_routes_and_options_are_independent(self):
        self.assertEqual(parse_enabled("showdown,conquest,exchanges"), {"showdown", "conquest", "exchanges"})
        self.open(enabled=("conquest", "exchanges"))
        self.assertIsNone(self.request("raids.enter", player_id=ACCOUNT_ID))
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
        self.open()
        self.assertIsNone(self.request("arena_quests.view_challenges"))
        self.assertEqual(ET.fromstring(self.request("mission.view_groups", mission_group_category="exchange"))
                         .findall("response/mission_groups/mission_group"), [])

    def rpc(self, route, **params):
        body = ET.fromstring(self.request(route, **params))
        self.assertEqual(body.findtext("status/id"), "0")
        return body.find("response")

    def raid(self, route, **params):
        return self.rpc("raids." + route, **params)

    def begin(self, raid_id):
        team = self.raid("create_team", raid_id=raid_id).findtext("TeamId")
        self.assertEqual(str(uuid.UUID(team)), team)
        payment = dict(team_id=team, raid_id=raid_id, player_ids=str(ACCOUNT_ID))
        for _ in range(2):
            self.assertEqual(self.raid("pay_entry_fees", **payment).findtext("StateId"), "1")
        return team

    def draft(self, team):
        for index in range(3):
            params = dict(raid_team_id=team)
            offers = self.raid("get_picks", **params)
            current = offers.findall("arena_cards/arena_card")
            self.assertEqual(len(current), 4)
            self.assertTrue(all(row.get("type_id") == ("8" if index == 2 else "0") for row in current))
            pick = dict(params, item_mlb_player_id=current[0].get("id"))
            if index == 1:
                self.open()
                self.assertEqual(ET.tostring(self.raid("get_picks", **params)), ET.tostring(offers))
            self.raid("pick_card", **pick)
            self.raid("pick_card", **pick)
        lineup = self.raid("view_lineup", raid_team_id=team).find("arena_lineups")
        self.assertEqual((lineup.get("draft_state"), lineup.get("draft_max")), ("3", "3"))
        return current[0].get("id")

    def result(self, team, raid_id, index, won):
        return self.raid("update_progress", player_id=ACCOUNT_ID, team_id=team, raid_id=raid_id,
                         node_index=index, raid_success=won)

    def full_fixture(self):
        base = catalogue()
        for club in (2, 3, 4, 9, 24):
            for card, _ in base.values():
                if card["team_id"] != "0":
                    continue
                player = dict(card, team_id=str(club))
                for key in ("id", "roster_player_id"):
                    player[key] = str(int(player[key]) + club * 100)
                self.catalog[player["id"]] = player, False
        for item, club, role in (("1008594", 9, "1"), ("1003706", 24, "0")):
            card = dict(next(iter(base.values()))[0], id=item, roster_player_id=item[3:], team_id=str(club),
                        position="0", role=role)
            self.catalog[item] = card, False
        for item in range(1, 6):
            card = dict(next(iter(base.values()))[0], id=str(item), roster_player_id=str(item),
                        rank="96", rarity_id="4", series="Awards", team_id="30")
            self.catalog[str(item)] = card, False
        self.open()
        self.rpc("arena_team.create", name="Fixture")

    def test_starter_draft_resume_roster_bank_failure_and_first_clear(self):
        self.full_fixture()
        raid_id = 64001
        team = self.begin(raid_id)
        self.assertEqual(self.profile.wallet["stubs"], 1000)
        with self.assertRaises(DDRequestError):
            self.raid("start_node", team_id=team, node_index=0)
        perk = self.draft(team)
        self.open()
        selection = self.raid("enter", player_id=ACCOUNT_ID)
        continued = selection.find(f"InProgressRaids/Raid[@Id='{raid_id}']/RaidProgress")
        self.assertEqual(continued.get("TeamId"), team)
        self.assertEqual(continued.get("EquippedPerks"), perk)
        self.raid("swap_equipped_perk", raid_team_id=team, add_item_id=0, remove_item_id=perk)
        self.raid("swap_equipped_perk", raid_team_id=team, add_item_id=perk, remove_item_id=0)
        progress = self.raid("get_progress", team_id=team).find("RaidProgress")
        mids = [row.get("MomentId") for row in progress.findall("Data/Node")]
        self.raid("start_node", team_id=team, node_index=0)
        roster = self.rpc("singles_mission.view_teams", raid_team_id=team).findall("arena_players/arena_player")
        self.assertEqual(len({row.get("roster_player_id") for row in roster}), 26)
        lost = self.result(team, raid_id, 0, False).find("RaidProgress")
        self.assertEqual(lost.get("State"), "4")
        self.assertEqual(self.profile.wallet["stubs"], 1000)
        self.assertNotEqual(team, self.begin(raid_id))
        team = self.begin(raid_id)
        self.draft(team)
        self.raid("start_node", team_id=team, node_index=0)
        self.result(team, raid_id, 0, True)
        self.result(team, raid_id, 0, False)
        self.assertEqual(self.profile.wallet["stubs"], 1100)
        mission = self.rpc("singles_mission.view_missions_by_ids", moment_ids=",".join(mids)) \
            .find(f"SinglesMissionSet/SinglesMission[@Id='{mids[-1]}']")
        self.assertIn("1-2", mission.get("Description"))
        self.raid("start_node", team_id=team, node_index=1)
        saved = self.path.read_bytes()
        with patch.object(self.profile, "save", side_effect=OSError("fixture write failed")):
            with self.assertRaises(OSError):
                self.result(team, raid_id, 1, True)
        self.assertEqual(self.path.read_bytes(), saved)
        self.open()
        win = self.result(team, raid_id, 1, True)
        self.assertEqual(win.find("RaidProgress").get("State"), "3")
        self.assertEqual(win.find("NodeRewards/PlayerItems/item").get("id"), "1003011")
        self.open()
        self.result(team, raid_id, 1, True)
        self.assertEqual(self.profile.data["inventory"]["1003011"], 1)
        self.assertEqual(self.profile.wallet["stubs"], 1400)
        self.assertEqual(self.profile.data["cpu"]["xp"], 500)

    def test_run_it_back_skip_and_clippard_start_pay_independent_choices(self):
        self.full_fixture()
        raid_id = 64100
        for skip in (False, True):
            team = self.begin(raid_id)
            self.draft(team)
            progress = self.raid("get_progress", team_id=team).find("RaidProgress")
            mids = [row.get("MomentId") for row in progress.findall("Data/Node")]
            if skip:
                self.raid("skip_ahead", team_id=team)
                self.raid("skip_ahead", team_id=team)
                with self.assertRaises(DDRequestError):
                    self.raid("start_node", team_id=team, node_index=0)
            else:
                self.raid("start_node", team_id=team, node_index=0)
                self.rpc("singles_mission.view_teams", raid_team_id=team)
                pitcher = self.rpc("arena_team.view_by_team", team_id=9).find(
                    "arena_players/arena_player[@roster_player_id='8594']")
                self.assertEqual((pitcher.get("pitching_role"), pitcher.get("pitching_position")), ("1", "0"))
                mission = self.rpc("singles_mission.view_missions_by_ids", moment_ids=mids[0]).find(
                    "SinglesMissionSet/SinglesMission")
                options, = json.loads(mission.get("PerGameOptions"))["OptionsList"]
                self.assertEqual(options["DurationData"], {"Type": "outs", "Value": 6})
                initial = options["StartingSituationData"]
                self.assertGreaterEqual(initial["secondBase"], 0)
                self.assertGreaterEqual(initial["thirdBase"], 0)
                self.result(team, raid_id, 0, True)
            self.raid("start_node", team_id=team, node_index=1)
            situation = self.rpc("arena_tutorial.singles_mission.view_situations").find(
                f"Situation[@id='{mids[-1]}']")
            self.assertEqual(json.loads(situation.get("data"))["scoreCPU"], 12)
            win = self.result(team, raid_id, 1, True)
            item = win.find("NodeRewards/PlayerItems/item")
            self.assertEqual(item.get("type_id"), "6")
            opened = self.rpc("inventory.draft_pack_open", item_id=item.get("id")).find("draft")
            self.assertEqual(opened.get("picks_total"), "1")
            before = self.path.read_bytes()
            self.result(team, raid_id, 1, True)
            self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.profile.wallet["stubs"], 3000)
