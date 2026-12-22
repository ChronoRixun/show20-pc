import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from dd import DDRequestError, LocalProfile, load_catalog
from moment_content import TOPPS_GROUP, TOPPS_SET
from server import LocalSession
from test_cpu import catalogue
from test_profile_save import remove_profile_copies


GROUP, SET, OPENER, HOME_RUN = 61000, 61010, 61011, 61012


def score_payload(moment=OPENER, *, won=True, value=1, lost=0):
    stats = {
        "winning_totals": [{"id": -1, "value": value, "success": won}],
        "losing_totals": [{"id": -1, "value": lost, "success": not won and bool(lost)}],
    }
    return dict(mission_id=str(moment), game_id="0", data=json.dumps(stats),
                winning_criteria_achieved="-1" if won else "", losing_criteria_achieved="-1" if lost else "")



def installed_catalogue(test, name):
    """A catalogue built from the player's own game files; a fresh checkout has none, so skip."""
    path = Path(__file__).with_name(name)
    if not path.is_file():
        test.skipTest(f"{name} has not been built from the game files")
    return load_catalog(path)

class MomentTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".moments-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.path = self.folder / "player.json"
        self.addCleanup(self.folder.rmdir)
        self.addCleanup(remove_profile_copies, self.folder)
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.catalog = catalogue()
        self.logs = []

    def start(self, mode="fresh"):
        self.profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0,
                                    collection=mode, catalog=self.catalog)
        self.session = LocalSession(None, 10200, profile=self.profile, log=self.logs.append)

    def request(self, name, **params):
        wire = self.session.service_reply(name, json.dumps(params), {}, None)
        self.assertIsNotNone(wire, name)
        doc = ET.fromstring(wire)
        self.assertEqual(doc.findtext("status/id"), "0")
        return doc.find("response")

    def mission(self, mission=OPENER):
        return self.request("singles_mission.view_missions_by_ids", moment_ids=str(mission)
                            ).find("SinglesMissionSet/SinglesMission")

    def launch(self, mission=OPENER):
        options = json.loads(self.mission(mission).get("PerGameOptions"))["OptionsList"][0]
        return self.request("singles_mission.view_teams", team_ids=str(options["UsersTeamData"]["TeamId"]))

    def score(self, **params):
        return self.request("singles_mission.score_post", **params).find("SinglesMissionProgress")

    def xp(self):
        xp = self.request("universal_profile.update").find("universal_profile")
        return int(xp.get("xp"))

    def test_legacy_browser_rows_include_every_required_attribute(self):
        self.start()
        group = self.request("singles_mission.view_groups", group_ids=str(GROUP)).find("SinglesMissionGroups/Group")
        # The 01.00 cache reader walks past the attribute list if a key is missing.
        self.assertLessEqual({
            "id", "Description", "ddOnly", "name", "order", "textureLarge", "textureSmall",
            "unlockCriteriaType", "unlockCriteriaInitialState", "unlockCriteriaDesc", "unlockCriteriaDetail",
        }, group.attrib.keys())
        self.assertEqual([group.get(key) for key in ("ddOnly", "order", "unlockCriteriaType", "unlockCriteriaInitialState")],
                         ["False", "0", "0", "2"])
        self.assertEqual(json.loads(group.get("unlockCriteriaDetail")), {})
        row = self.request("singles_mission.view_sets", group_ids=str(GROUP)).find("SinglesMissionGroup/Set")
        self.assertLessEqual({
            "Id", "Name", "Description", "GroupId", "DdOnly", "RewardsItemNoSell", "RewardsItem", "RewardsItemQty",
            "RewardsStubs", "RewardsXp", "RewardsTix", "Order", "NumGames", "UnlockCriteriaType",
            "UnlockCriteriaInitialState", "UnlockCriteriaDesc", "UnlockCriteriaDetail", "TextureLarge", "TextureSmall",
        }, row.attrib.keys())
        self.assertEqual((row.get("GroupId"), row.get("Id"), row.get("NumGames")),
                         (str(GROUP), str(SET), str(len(self.session.moments.moments))))
        self.assertEqual([row.get(key) for key in ("DdOnly", "Order", "UnlockCriteriaType", "UnlockCriteriaInitialState")],
                         ["False", "0", "0", "2"])
        self.assertEqual(json.loads(row.get("UnlockCriteriaDetail")), {})

    def test_group_and_set_progress_keep_first_selection_visible(self):
        self.start()
        # The guest can derive an empty set_ids string from its filtered view
        # before the initial progress has been applied.
        for route, path, selector, key, selected in (
            ("view_group_progress", "SinglesGroupProgress/Group", "group_ids", "group_id", GROUP),
            ("view_set_progress", "SinglesSetProgress/Set", "set_ids", "set_id", SET),
        ):
            for selection in ("", str(selected)):
                with self.subTest(route=route, selection=selection):
                    row = self.request(f"singles_mission.{route}", **{selector: selection}).find(path)
                    self.assertIsNotNone(row)
                    self.assertEqual(row.attrib, {key: str(selected), "state": "2", "repeats_completed": "0"})
            self.assertIsNone(self.request(f"singles_mission.{route}", **{selector: "9999"}).find(path))

    def test_mission_list_has_native_fields_and_reward_item(self):
        card = next(iter(self.catalog.values()))[0]
        self.catalog["1003011"] = (dict(card, id="1003011", bat_hand="2", throw_hand="1"), False)
        self.start()
        root = self.request("singles_mission.view_missions", set_ids=str(SET)).find("SinglesMissionSet")
        self.assertEqual(root.get("set_id"), str(SET))
        rows = root.findall("SinglesMission")
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0].get("Id"), str(OPENER))
        for row in rows:
            self.assertLessEqual({
                "Id", "GroupId", "SetsId", "StartDate", "EndDate", "Name", "Description", "Large_Texture",
                "UnlockCriteriaDesc", "UnlockCriteriaDetail", "WinningCriteriaDetail", "LosingCriteriaDetail",
                "WinningCriteriaType", "LosingCriteriaType", "PerGameOptions", "UnlockCriteriaInitialState",
                "Order", "NumGames", "NumRepeats", "UnlockCriteriaType", "BuyInCostStubs", "BuyInCostTix",
                "RewardsItem", "RewardsItemQty", "RewardsStubs", "RewardsXp", "RewardsTix", "Repeatable",
                "Timed", "ShowBeforeStart", "RewardsItemNoSell", "UserJerseyTeamId", "OppJerseyTeamId",
                "UserAbbreviation", "OppAbbreviation",
            }, row.attrib.keys())
            self.assertEqual((row.get("GroupId"), row.get("SetsId"), row.get("UnlockCriteriaInitialState")),
                             (str(GROUP), str(SET), "2"))
            self.assertEqual([row.get(key) for key in ("Repeatable", "Timed", "ShowBeforeStart", "RewardsItemNoSell")],
                             ["True", "False", "True", "True"])
            reward = row.find("item")
            if row.get("RewardsItem") == "0":
                self.assertIsNone(reward)
            else:
                self.assertIsNotNone(reward)
                self.assertEqual(reward.get("id"), row.get("RewardsItem"))
                self.assertEqual(reward.get("quantity"), row.get("RewardsItemQty"))
                self.assertEqual([reward.get(key) for key in ("type_id", "rarity_id", "bat_hand", "throw_hand")],
                                 ["0", "2", "2", "1"])
        self.assertEqual(root.find("SinglesMission[@Id='61013']/item").get("id"), "1003011")
        progress = self.request("singles_mission.view_progress", mission_ids="").findall("SinglesMissionProgress/Mission")
        self.assertEqual([item.get("mission_id") for item in progress], [row.get("Id") for row in rows])
        for item in progress:
            self.assertEqual((item.get("state"), item.get("games_completed")), ("2", "0"))
            self.assertEqual(json.loads(item.get("data")), {"winning_totals": [], "losing_totals": []})

    def test_situation_json_sends_accented_names_as_utf8(self):
        self.start()
        moments = self.session.moments.moments
        name = "Suárez Finds the Gap"
        moments[OPENER] = replace(moments[OPENER], name=name)
        self.request("singles_mission.view_missions_by_ids", moment_ids=str(OPENER))

        for route in ("singles_mission.view_situations", "arena_tutorial.singles_mission.view_situations"):
            with self.subTest(route=route):
                row = self.request(route).find(f"Situation[@id='{OPENER}']")
                data = row.get("data")
                self.assertEqual(json.loads(data)["name"], name)
                # The guest's situation JSON reader stops on backslash escapes.
                self.assertIn(name, data)

    def test_browser_and_opening_situation(self):
        self.start()
        self.assertEqual(len(self.request("singles_mission.get_checksum").find("Checksum").get("value")), 64)
        self.assertEqual(self.request("singles_mission.get_groups_list", raid_groups=False)
                         .find("SinglesMissionGroups").get("ids"), str(GROUP))
        self.assertEqual(self.request("singles_mission.get_groups_list", raid_groups=True)
                         .find("SinglesMissionGroups").get("ids"), "")
        groups = self.request("singles_mission.view_groups", group_ids=str(GROUP))
        self.assertEqual(groups.find("SinglesMissionGroups/Group").get("id"), str(GROUP))
        sets = self.request("singles_mission.view_sets", group_ids=str(GROUP))
        self.assertEqual(sets.find("SinglesMissionGroup/Set").get("Id"), str(SET))
        missions = self.request("singles_mission.view_missions", set_ids=str(SET))
        rows = missions.findall("SinglesMissionSet/SinglesMission")
        self.assertGreaterEqual(len(rows), 4)
        self.assertTrue(all(e.get("Repeatable") == "True" and e.get("BuyInCostStubs") == "0" for e in rows))
        options = json.loads(rows[0].get("PerGameOptions"))["OptionsList"][0]
        self.assertEqual(options["GameplaySetupData"]["HittingDifficulty"], "0")
        target = options["StartingSituationData"]["situationId"]
        situations = self.request("singles_mission.view_situations")
        setup = json.loads(situations.find(f"Situation[@id='{target}']").get("data"))
        self.assertEqual((setup["inning"], setup["inningIsTop"], setup["scoreUser"], setup["scoreCPU"]),
                         (9, False, 0, 0))
        self.assertFalse(any(setup[key] for key in ("runnerOnFirst", "runnerOnSecond", "runnerOnThird")))
        roster = self.launch()
        self.assertEqual(roster.find("arena_team").get("jersey_team_id"), "1")
        self.assertEqual(len(roster.findall("arena_players/arena_player")), 26)
        opp = self.request("arena_team.view", team_id=0, squad_type=4)
        self.assertEqual(len(opp.findall("arena_players/arena_player")), 26)

    def test_august_topps_set_grants_two_series_choices_once(self):
        self.catalog = installed_catalogue(self, "catalogue-108.json")
        self.start()
        group = self.request("singles_mission.view_groups", group_ids=TOPPS_GROUP).find("SinglesMissionGroups/Group")
        self.assertEqual(group.get("name"), "Topps Now")
        entry = self.request("singles_mission.view_sets", group_ids=TOPPS_GROUP).find("SinglesMissionGroup/Set")
        self.assertEqual((entry.get("Name"), entry.get("NumGames"), entry.get("Repeatable")), ("August 17–23", "6", "false"))
        rows = self.request("singles_mission.view_missions", set_ids=TOPPS_SET).findall("SinglesMissionSet/SinglesMission")
        self.assertEqual([row.get("Name") for row in rows],
                         ["Lieutenant Dansby", "King Kenta", "Welcome to Slam Diego",
                          "Dr. Sticks Shoves", "Grish for Three", "Bombs Away"])

        def post(row, *, hit_limit=False):
            criteria = json.loads(row.get("WinningCriteriaDetail"))["stat_conditions"]
            totals = [{"id": c["id"], "value": c["value"], "success": 1} for c in criteria]
            return self.score(mission_id=row.get("Id"), game_id=0,
                              winning_criteria_achieved=",".join(str(c["id"]) for c in criteria),
                              losing_criteria_achieved="-1" if hit_limit else "",
                              data={"winning_totals": totals,
                                    "losing_totals": [{"id": -1, "value": 2, "success": 1}] if hit_limit else []})

        self.assertEqual(post(rows[1], hit_limit=True).get("state"), "0")
        for row in rows[:-1]:
            self.assertEqual(post(row).find("SetRewardsAchieved").get("item"), "0")
        with patch.object(self.profile, "save", side_effect=OSError("test write failure")):
            with self.assertRaisesRegex(OSError, "test write failure"):
                post(rows[-1])
        self.assertFalse(self.request("inventory.view_packs").findall("items/item"))
        reply = post(rows[-1]).find("SetRewardsAchieved")
        pack = reply.get("item")
        self.assertNotEqual(pack, "0")
        self.assertEqual(reply.get("item_quantity"), "1")
        self.start()
        self.assertEqual(post(rows[-1]).find("SetRewardsAchieved").get("item"), pack)
        owned = self.request("inventory.view_packs").findall("items/item")
        self.assertEqual([(item.get("id"), item.get("type_id")) for item in owned], [(pack, "6")])
        opened = self.request("inventory.draft_pack_open", item_id=pack).find("draft")
        self.assertEqual(opened.get("picks_total"), "2")
        options = [item.get("id") for item in opened.findall("picks_current/item")]
        self.assertCountEqual(options, ["394739980", "929053102", "137951794", "937400671"])
        picks = dict(item_draft_pack_id=pack, current_round=0, item_pick_ids=",".join(options[:2]))
        self.request("inventory.draft_pack_submit_picks", **picks)
        self.start()
        self.request("inventory.draft_pack_submit_picks", **picks)
        self.assertEqual({item: self.profile.data["inventory"].get(item) for item in options},
                         {item: 1 if item in options[:2] else None for item in options})

    def test_starter_moments_publish_live_stats_in_the_correct_lanes(self):
        self.start()
        rows = self.request("singles_mission.view_missions", set_ids=str(SET)).findall("SinglesMissionSet/SinglesMission")
        criteria = {}
        for row in rows:
            win, loss = (json.loads(row.get(f"{kind}CriteriaDetail"))["stat_conditions"][0]
                         for kind in ("Winning", "Losing"))
            criteria[int(row.get("Id"))] = (win["mode"], win["field"], win["value"],
                                           loss["mode"], loss["field"], loss["value"])
        self.assertEqual(criteria, {
            61011: ("batting", "R", 1, "batting", "OUTS", 3),
            61012: ("batting", "HR", 1, "batting", "OUTS", 3),
            61013: ("batting", "H", 2, "batting", "OUTS", 3),
            61014: ("batting", "HR", 1, "batting", "OUTS", 3),
            61015: ("pitching", "K", 2, "pitching", "RUNS", 1),
        })

    def test_native_score_flags_and_zero_totals(self):
        self.start()
        self.launch()
        zero = '{"winning_totals":[{"id":-1,"value":0,"success":0}],"losing_totals":[{"id":-1,"value":0,"success":0}]}'
        params = dict(mission_id=str(OPENER), game_id="0", data=zero,
                      winning_criteria_achieved="", losing_criteria_achieved="")
        before = self.path.read_bytes()
        with self.assertRaises(DDRequestError):
            self.score(**dict(params, winning_criteria_achieved="-1"))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.score(**params).get("state"), "0")
        self.assertEqual((self.profile.wallet["stubs"], self.xp()), (1000, 0))

        self.launch()
        loss = ('{"winning_totals":[{"id":-1,"value":0,"success":0}],'
                '"losing_totals":[{"id":-1,"value":3,"success":1}]}')
        self.assertEqual(self.score(**dict(params, data=loss, losing_criteria_achieved="-1")).get("state"), "0")
        self.assertEqual((self.profile.wallet["stubs"], self.xp()), (1000, 0))

        self.launch()
        params["data"] = ('{"winning_totals":[{"id":-1,"value":1,"success":1}],'
                          '"losing_totals":[{"id":-1,"value":0,"success":0}]}')
        with self.assertRaises(DDRequestError):
            self.score(**params)
        params["winning_criteria_achieved"] = "-1"
        self.assertEqual(self.score(**params).get("state"), "4")
        self.assertEqual((self.profile.wallet["stubs"], self.xp()), (1100, 150))

    def test_fail_retry_success_and_replay_after_restart(self):
        self.start()
        self.launch()
        fail = score_payload(won=False, value=0, lost=3)
        self.assertEqual(self.score(**fail).get("state"), "0")
        self.assertEqual((self.profile.wallet["stubs"], self.xp()), (1000, 0))
        self.start()
        self.assertEqual(self.score(**fail).get("state"), "0")
        self.request("singles_mission.reset_mission", mission_id=OPENER)
        self.launch()
        win = score_payload()
        first = self.score(**win)
        self.assertEqual((first.get("state"), first.get("games_completed"), first.get("repeats_completed")),
                         ("4", "1", "1"))
        self.assertEqual((self.profile.wallet["stubs"], self.xp()), (1100, 150))
        self.start()
        before = self.path.read_bytes()
        self.assertEqual(ET.tostring(self.score(**win)), ET.tostring(first))
        self.assertEqual(self.path.read_bytes(), before)
        view = self.request("singles_mission.view_progress", mission_ids=str(OPENER))
        row = view.find("SinglesMissionProgress/Mission")
        self.assertEqual((row.get("state"), row.get("games_completed")), ("4", "0"))
        self.launch()
        self.assertEqual(self.score(**win).get("repeats_completed"), "2")
        self.assertEqual((self.profile.wallet["stubs"], self.xp()), (1200, 300))

    def test_unknown_mission_and_fabricated_criteria_leave_state_unchanged(self):
        self.start()
        self.launch()
        before = self.path.read_bytes()
        for params in (score_payload(999999), score_payload(value=0), dict(score_payload(), game_id="1")):
            with self.subTest(params=params), self.assertRaises(DDRequestError):
                self.score(**params)
        self.assertEqual(self.path.read_bytes(), before)
        with patch.object(self.profile, "save", side_effect=OSError("failed write")):
            with self.assertRaisesRegex(OSError, "failed write"):
                self.score(**score_payload())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.score(**score_payload()).get("state"), "4")

    def test_first_score_can_start_and_settle_without_roster(self):
        self.start()
        result = self.score(**score_payload(HOME_RUN))
        self.assertEqual((result.get("state"), result.get("stubs_earned"), result.get("xp_earned")),
                         ("4", "150", "200"))
        self.assertEqual(self.profile.data["progression"]["stars"], 10)
        saved = self.path.read_bytes()
        self.start()
        self.assertEqual(ET.tostring(self.score(**score_payload(HOME_RUN))), ET.tostring(result))
        self.assertEqual(self.path.read_bytes(), saved)

    def test_retry_signal_and_duplicate_roster_share_the_same_attempt(self):
        self.start()
        self.launch()
        self.assertEqual(self.request("raids.start_node").find("raid").get("started"), "1")
        self.assertEqual(self.profile.data["moments"]["active"]["attempt"], 1)
        self.score(**score_payload(won=False, value=0, lost=3))
        self.assertEqual(self.request("raids.start_node").find("raid").get("started"), "1")
        active = dict(self.profile.data["moments"]["active"])
        self.request("raids.start_node")
        self.launch()
        self.assertEqual(self.profile.data["moments"]["active"], active)
        self.assertEqual(active["attempt"], 2)
        self.assertEqual(self.score(**score_payload()).get("state"), "4")

    def test_set_rewards_repeat_and_program_credit_is_atomic(self):
        self.start("all")
        rows = self.request("singles_mission.view_missions", set_ids=str(SET)).findall("SinglesMissionSet/SinglesMission")
        prog = self.request("program.view", program_id=10101)
        goal = prog.find(f"program/stages/stage/goals/goal[@id='{HOME_RUN}']")
        self.assertEqual((goal.get("type"), goal.get("progress_current")), ("1", "0"))
        self.mission(HOME_RUN)
        self.assertIsNotNone(self.request("arena_tutorial.singles_mission.view_situations")
                             .find(f"Situation[@id='{HOME_RUN}']"))
        for cycle in (1, 2):
            for mission in rows:
                mid = int(mission.get("Id"))
                win = json.loads(mission.get("WinningCriteriaDetail"))["stat_conditions"][0]["value"]
                self.launch(mid)
                result = self.score(**score_payload(mid, value=win))
            self.assertEqual(result.find("SetRewardsAchieved").get("item_quantity"), "1")
            packs = self.request("inventory.view_packs").findall("items/item")
            reward = result.find("SetRewardsAchieved").get("item")
            self.assertIn(reward, [row.get("id") for row in packs])
            self.start("all")
            for route, path in (("view_group_progress", "SinglesGroupProgress/Group"),
                                ("view_set_progress", "SinglesSetProgress/Set")):
                row = self.request(f"singles_mission.{route}").find(path)
                self.assertEqual((row.get("state"), row.get("repeats_completed")), ("4", str(cycle)))
        featured = self.request("program.view", program_id=10101).find("program")
        self.assertEqual(featured.get("tickets_earned"), "20")
        self.assertGreaterEqual(self.xp(), 1500)
        self.assertTrue(any("xp_tier " in line for line in self.logs))
