import copy
import json
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from card_import import stand_in_id
from dd import DDRequestError, LocalProfile, TEAM_ID, load_catalog
from server import LocalSession
from test_cpu import game_data


class AprilContentTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parent
        catalogue = root / "catalogue-local.json"
        if not catalogue.is_file():
            self.skipTest("locally built game catalogue required")
        self.catalogue = load_catalog(catalogue)
        folder = tempfile.TemporaryDirectory(prefix="show20-content-014-")
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "player.json"
        self.open()
        self.request("arena_team.create", name="April fixture")

    def open(self, *, enabled=("april-content",), version="1.00", difficulty="All-Star", art_108=False):
        self.profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0,
                                    collection="fresh", catalog=self.catalogue)
        self.session = LocalSession(None, 10200, profile=self.profile, log=lambda _: None,
                                    enabled=enabled, version=version, innings=3, cpu_difficulty=difficulty,
                                    art_108=art_108)

    def request(self, route, *, blob=None, **query):
        blobs = {} if blob is None else {"game_data": blob}
        wire = self.session.service_reply(route, json.dumps(query), blobs, None)
        doc = ET.fromstring(wire)
        self.assertEqual(doc.findtext("status/id"), "0")
        return doc.find("response")

    def program(self, program_id):
        return self.request("program.view", program_id=program_id).find("program")

    def play_cpu(self, club, **report_fields):
        self.request("game_player.create_game_and_join_server_cpu")
        self.request("game_option.view", game_type="ARENA")
        self.request("arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=club)
        payload = game_data(str(uuid.uuid4()), club=club, innings=3, **report_fields)
        self.request("mlb_game.create", blob=payload)
        return payload

    def clear_moment(self, mission):
        definition = self.request("singles_mission.view_missions_by_ids", moment_ids=mission).find(
            "SinglesMissionSet/SinglesMission")
        options = json.loads(definition.get("PerGameOptions"))["OptionsList"][0]
        self.request("singles_mission.view_teams", team_ids=options["UsersTeamData"]["TeamId"])
        winners = json.loads(definition.get("WinningCriteriaDetail"))["stat_conditions"]
        losers = json.loads(definition.get("LosingCriteriaDetail"))["stat_conditions"]
        payload = dict(
            mission_id=mission, game_id=0,
            winning_criteria_achieved=",".join(str(goal["id"]) for goal in winners),
            losing_criteria_achieved="",
            data={
                "winning_totals": [dict(id=goal["id"], value=goal["value"], success=1) for goal in winners],
                "losing_totals": [dict(id=goal["id"], value=0, success=0) for goal in losers],
            },
        )
        self.request("singles_mission.score_post", **payload)
        return payload

    def test_player_groups_and_version_art(self):
        for version, art_108, gibson_art in (("1.00", False, "PROGRAM_SM"), ("1.08", False, "PRO_PLAYER_INN_2_GIBSON"),
                                             ("1.00", True, "PRO_PLAYER_INN_2_GIBSON")):
            with self.subTest(version=version, art_108=art_108):
                self.open(version=version, art_108=art_108)
                featured = self.request("program.list", program_group_id=10000)
                self.assertEqual(featured.find("programs/program[@id='10102']").get("texture_name"),
                                 "PRO_TILE_2NDINN" if version == "1.08" or art_108 else "COLLECT_2NDINNING")
                rows = self.request("program.list", program_group_id=10005).findall("programs/program")
                self.assertEqual([row.get("name") for row in rows],
                                 ["Curtis Granderson", "Al Kaline", "Bob Gibson", "Jorge Posada"])
                self.assertEqual(rows[2].get("texture_name"), gibson_art)
                for row in rows[1:]:
                    detail = self.program(row.get("id"))
                    self.assertEqual(detail.get("max_program_tickets"), "50")
                    point_goals = detail.findall("stages/stage/goals/goal")
                    self.assertEqual(sum(int(goal.get("tickets")) for goal in point_goals), 50)

    def test_gibson_award_and_cpu_replay(self):
        program_id = 10203
        detail = self.program(program_id)
        self.assertIsNotNone(detail)
        club = 24
        self.open(difficulty="Veteran")
        self.play_cpu(club)
        self.assertEqual(self.program(program_id).get("tickets_earned"), "0")
        self.open(difficulty="Hall of Fame")
        self.play_cpu(club, complete=0, outcome="QUIT")
        self.assertEqual(self.program(program_id).get("tickets_earned"), "0")
        moments = detail.findall("stages/stage/goals/goal[@type='1']")
        self.assertTrue(moments)
        for goal in moments:
            last_score = self.clear_moment(goal.get("id"))
        self.assertEqual(self.program(program_id).get("tickets_earned"), "42")
        self.play_cpu(2)
        self.assertEqual(self.program(program_id).get("tickets_earned"), "42")
        payload = self.play_cpu(club)
        self.assertEqual(self.program(program_id).get("tickets_earned"), "50")
        reward = detail.find("rewards/reward/item").get("id")
        self.assertEqual(self.profile.data["inventory"][reward], 1)
        self.assertIn(f"{program_id}:50", self.profile.data["progression"]["claimed"])
        before = self.path.read_bytes()
        self.open()
        self.request("mlb_game.create", blob=payload)
        self.request("singles_mission.score_post", **last_score)
        self.assertEqual(self.path.read_bytes(), before)

    def test_player_routes_are_hidden_with_switch_disabled(self):
        self.open(enabled=())
        self.assertIsNone(self.program(10203))
        rows = self.request("program.list", program_group_id=10005).findall("programs/program")
        self.assertEqual([row.get("name") for row in rows], ["Curtis Granderson"])
        self.assertIsNone(self.program(10102))
        self.assertIsNone(self.program(10301))

    def test_kaline_and_posada_award_once_and_credit_the_second_inning(self):
        for program_id, club, item in ((10202, 7, "1003056"), (10204, 2, "1000133")):
            detail = self.program(program_id)
            before = self.profile.data["inventory"].get(item, 0)
            self.play_cpu(club)
            self.assertEqual(self.program(program_id).get("tickets_earned"), "8")
            before_moments = int(self.program(10102).get("tickets_earned"))
            for goal in detail.findall("stages/stage/goals/goal[@type='1']"):
                payload = self.clear_moment(goal.get("id"))
            self.assertEqual(self.program(program_id).get("tickets_earned"), "50")
            self.assertEqual(self.profile.data["inventory"][item], before + 1)
            self.assertEqual(int(self.program(10102).get("tickets_earned")), before_moments + 20)
            self.request("singles_mission.score_post", **payload)
            self.assertEqual(self.profile.data["inventory"][item], before + 1)

    def test_second_inning_details_and_repeat_reward(self):
        featured = self.request("program.list", program_group_id=10000)
        self.assertEqual([row.get("id") for row in featured.findall("programs/program")], ["10101", "10102"])
        archived = self.request("program.list", program_group_id=10001)
        self.assertEqual([row.get("id") for row in archived.findall("programs/program")], ["10101", "10102"])
        program = self.program(10102)
        cutoffs = [row.get("tickets_required") for row in program.findall("rewards/reward")]
        self.assertEqual(cutoffs, ["100", "150", "200", "300", "350", "500", "600", "700"])
        progression = self.session.progression
        state = copy.deepcopy(self.profile.data)
        receipts = progression.award_second_inning(state, 800)
        self.assertEqual([receipt["threshold"] for receipt in receipts],
                         [100, 150, 200, 300, 350, 500, 600, 700, 800])
        self.profile.save(state)
        self.open()
        self.assertEqual(self.program(10102).get("max_program_tickets"), "900")
        self.assertEqual(self.session.progression.award_second_inning(self.profile.data, 0), [])
        boss = next(receipt for receipt in receipts if receipt["threshold"] == 300)
        boss_offer = self.request("inventory.draft_pack_open", item_id=boss["item"])
        self.assertEqual({row.get("id") for row in boss_offer.findall("draft/picks_current/item")},
                         {"1016857", "166595569", "705564818"})
        henchman = next(receipt for receipt in receipts if receipt["threshold"] == 150)
        hench_offer = self.request("inventory.draft_pack_open", item_id=henchman["item"])
        self.assertEqual({row.get("id") for row in hench_offer.findall("draft/picks_current/item")},
                         {"323994451", "1017147", "1015888"})
        keep = boss_offer.find("draft/picks_current/item").get("id")
        before = self.profile.data["inventory"].get(keep, 0)
        self.request("inventory.draft_pack_submit_picks", item_draft_pack_id=boss["item"],
                     current_round=0, item_pick_ids=keep)
        self.assertEqual(self.profile.data["inventory"][keep], before + 1)

    def test_cpu_games_credit_both_innings_and_starter_moment_credits_first_only(self):
        payload = self.play_cpu(1)
        self.assertEqual([self.program(program).get("tickets_earned") for program in (10101, 10102)], ["10", "10"])
        self.request("mlb_game.create", blob=payload)
        self.clear_moment(61012)
        self.assertEqual([self.program(program).get("tickets_earned") for program in (10101, 10102)], ["20", "10"])

    def test_april_stages_lock_and_award_the_named_cards(self):
        months = self.request("program.list", program_group_id=10006)
        self.assertEqual([row.get("id") for row in months.findall("programs/program")], ["10301"])
        detail = self.program(10301)
        stages = detail.findall("stages/stage")
        self.assertEqual([stage.get("is_unlocked") for stage in stages], ["1", "0", "0", "0"])
        with self.assertRaisesRegex(DDRequestError, "stage"):
            self.clear_moment(61521)
        for index, (stage, club) in enumerate(zip(stages, (17, 25, 5, 3)), 1):
            for goal in stage.findall("goals/goal[@type='1']"):
                self.clear_moment(goal.get("id"))
            self.play_cpu(club)
            self.assertEqual(self.program(10301).get("tickets_earned"), str(25 * index - 5))
            self.play_cpu(club)
            self.assertEqual(self.program(10301).get("tickets_earned"), str(25 * index))
        inventory = self.profile.data["inventory"]
        for item in ("1003631", "1014892", "1016117", "1015663", "1015029"):
            self.assertGreaterEqual(inventory[item], 1)
        self.assertEqual(self.profile.data["progression"]["claimed"].count("10301:100"), 1)
        self.play_cpu(17)
        self.play_cpu(17)
        self.assertEqual(self.program(10301).get("tickets_earned"), "110")
        self.assertEqual(self.program(10301).get("max_program_tickets"), "120")
        self.open()
        self.assertEqual(self.program(10301).get("tickets_earned"), "110")

    def test_monthly_prefers_import_and_can_finish_stage_in_a_moment(self):
        archive = stand_in_id("746fa5b27a8a3fdef80f4425117c31aa")
        card = self.catalogue["1003631"][0]
        self.catalogue[archive] = (dict(card, id=archive, series="Monthly Awards"), False)
        self.open()
        first = self.program(10301).find("stages/stage")
        goals = first.findall("goals/goal[@type='1']")
        self.assertEqual(len(goals), 5)
        self.play_cpu(17)
        self.play_cpu(17)
        self.assertEqual(self.program(10301).get("tickets_earned"), "10")
        self.play_cpu(17)
        self.play_cpu(25)
        self.assertEqual(self.program(10301).get("tickets_earned"), "10")
        for goal in goals:
            payload = self.clear_moment(goal.get("id"))
        reply = self.request("singles_mission.score_post", **payload)
        self.assertEqual(reply.find("SinglesMissionProgress/MomentsRewardsAchieved").get("item"), archive)
        self.assertEqual(self.profile.data["inventory"][archive], 1)
        self.assertEqual(self.program(10301).get("current_stage"), "1")

    def test_each_moment_group_has_one_row_and_keeps_all_sets(self):
        groups = self.request("singles_mission.get_groups_list").find("SinglesMissionGroups").get("ids").split(",")
        self.assertEqual(len(groups), len(set(groups)))
        for group, expected_sets in ((61200, [61210, 61410, 61420, 61430]), (61500, [61510, 61520, 61530, 61540])):
            sets = self.request("singles_mission.view_sets", group_ids=group).findall("SinglesMissionGroup/Set")
            self.assertEqual([int(entry.get("Id")) for entry in sets], expected_sets)

    def test_native_update_lists_all_programs(self):
        updated = Path(__file__).with_name("catalogue-108.json")
        if not updated.is_file():
            self.skipTest("locally built 1.08 catalogue required")
        self.catalogue = load_catalog(updated)
        self.open(version="1.08")
        featured = self.request("program.list", program_group_id=10000)
        self.assertEqual(featured.find("programs/program[@id='10102']").get("texture_name"), "PRO_TILE_2NDINN")
        self.assertEqual(self.program(10102).get("texture_name_bkg"), "PRO_2NDINN")
        self.assertEqual(self.program(10301).get("texture_name_bkg"), "BKG_MONTHLYAWARDS")
