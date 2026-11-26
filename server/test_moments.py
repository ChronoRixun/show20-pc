import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from dd import DDRequestError, LocalProfile
from server import LocalSession
from test_cpu import catalogue


GROUP, SET, OPENER, HOME_RUN = 61000, 61010, 61011, 61012


def score_payload(moment=OPENER, *, won=True, value=1, lost=0):
    stats = {
        "winning_totals": [{"id": -1, "value": value, "success": won}],
        "losing_totals": [{"id": -1, "value": lost, "success": not won and bool(lost)}],
    }
    return dict(mission_id=str(moment), game_id="0", data=json.dumps(stats),
                winning_criteria_achieved="-1" if won else "", losing_criteria_achieved="-1" if lost else "")


class MomentTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".moments-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.path = self.folder / "player.json"
        self.addCleanup(self.folder.rmdir)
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
        self.assertTrue(all(e.get("Repeatable") == "true" and e.get("BuyInCostStubs") == "0" for e in rows))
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
        with self.assertRaisesRegex(DDRequestError, "Launch"):
            self.score(**score_payload())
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

    def test_wrong_attempt_and_fabricated_criteria_leave_state_unchanged(self):
        self.start()
        self.launch()
        before = self.path.read_bytes()
        for params in (score_payload(HOME_RUN), score_payload(value=0), dict(score_payload(), game_id="1")):
            with self.subTest(params=params), self.assertRaises(DDRequestError):
                self.score(**params)
        self.assertEqual(self.path.read_bytes(), before)
        with patch.object(self.profile, "save", side_effect=OSError("failed write")):
            with self.assertRaisesRegex(OSError, "failed write"):
                self.score(**score_payload())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.score(**score_payload()).get("state"), "4")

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
            data = self.request("singles_mission.view_set_progress", set_ids=str(SET))
            self.assertEqual(data.find("SinglesSetProgress/Set").get("repeats_completed"), str(cycle))
        featured = self.request("program.view", program_id=10101).find("program")
        self.assertEqual(featured.get("tickets_earned"), "20")
        self.assertGreaterEqual(self.xp(), 1500)
        self.assertTrue(any("xp_tier " in line for line in self.logs))
