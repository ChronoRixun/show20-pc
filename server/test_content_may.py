import copy
import json
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from card_import import stand_in_id
from dd import DDRequestError, LocalProfile, TEAM_ID, load_catalog
from pack_types import BY_KEY
from server import LocalSession
from shop import grant_pack
from test_cpu import game_data


ROOT = Path(__file__).resolve().parent
CATALOGUES = (("1.00", "catalogue-local.json"), ("1.08", "catalogue-108.json"))
HENCHMEN = {"1008029", "1016281"}
BOSSES = {"1000761", "970870121", "1017201"}
MAY_CARDS = ("1014648", "1015571", "1015160", "1015184", "1015347")
THIRD_CUTOFFS = ["5", "100", "140", "150", "180", "200", "240", "280", "300", "350", "400", "450", "550", "600",
                 "700"]


class MayContentTests(unittest.TestCase):
    def setUp(self):
        self.use_catalogue("1.00")
        folder = tempfile.TemporaryDirectory(prefix="show20-content-may-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path = self.folder / "player.json"
        self.open()
        self.request("arena_team.create", name="May fixture")

    def use_catalogue(self, version):
        path = ROOT / dict(CATALOGUES)[version]
        if not path.is_file():
            self.skipTest(f"locally built {version} catalogue required")
        self.catalogue = load_catalog(path)

    def fresh(self, version):
        """A new profile on the given catalogue and executable version."""
        self.use_catalogue(version)
        self.path = self.folder / f"player-{version}-{uuid.uuid4().hex}.json"
        self.open(version=version)
        self.request("arena_team.create", name="May fixture")

    def open(self, *, enabled=("may-content",), version="1.00", difficulty="All-Star"):
        self.version = version
        self.profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0,
                                    collection="fresh", catalog=self.catalogue)
        self.session = LocalSession(None, 10200, profile=self.profile, log=lambda _: None,
                                    enabled=enabled, version=version, innings=3, cpu_difficulty=difficulty)

    def request(self, route, *, blob=None, **query):
        blobs = {} if blob is None else {"game_data": blob}
        wire = self.session.service_reply(route, json.dumps(query), blobs, None)
        doc = ET.fromstring(wire)
        self.assertEqual(doc.findtext("status/id"), "0")
        return doc.find("response")

    def program(self, program_id):
        return self.request("program.view", program_id=program_id).find("program")

    def earned(self, *program_ids):
        return [self.program(program_id).get("tickets_earned") for program_id in program_ids]

    def listed(self, group):
        return [row.get("id") for row in self.request("program.list", program_group_id=group).findall(
            "programs/program")]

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

    def moment_goals(self, element):
        return [goal.get("id") for goal in element.findall("goals/goal[@type='1']")]

    def offer(self, receipt):
        reply = self.request("inventory.draft_pack_open", item_id=receipt["item"])
        return reply, {row.get("id") for row in reply.findall("draft/picks_current/item")}

    def test_switches_and_lists_on_both_catalogues(self):
        for version in ("1.00", "1.08"):
            with self.subTest(version=version):
                self.fresh(version)
                for enabled, featured, players, monthly in (
                        ((), ["10101"], ["10201"], []),
                        (("april-content",), ["10101", "10102"], ["10201", "10202", "10203", "10204"], ["10301"]),
                        (("may-content",), ["10101", "10102", "10103"],
                         ["10201", "10202", "10203", "10204", "10205", "10206"], ["10301", "10302"])):
                    self.open(enabled=enabled, version=version)
                    self.assertEqual(self.listed(10000), featured)
                    self.assertEqual(self.listed(10001), featured)
                    self.assertEqual(self.listed(10005), players)
                    self.assertEqual(self.listed(10006), monthly)
                    for program_id in (10103, 10205, 10206, 10302):
                        self.assertEqual(self.program(program_id) is not None, "may-content" in enabled)
                third = self.program(10103)
                tile = "COLLECT_3RDINNING"
                for group in (10000, 10001):
                    entry = self.request("program.list", program_group_id=group).find("programs/program[@id='10103']")
                    self.assertEqual(entry.get("texture_name"), tile)
                self.assertEqual(third.get("texture_name"), tile)
                self.assertEqual([row.get("tickets_required") for row in third.findall("rewards/reward")],
                                 THIRD_CUTOFFS)
                self.assertEqual(third.get("texture_name_bkg"), "PROGRAM_SM")
                rows = self.request("program.list", program_group_id=10005).findall("programs/program")
                self.assertEqual([row.get("texture_name") for row in rows[-2:]], ["PROGRAM_SM", "PROGRAM_SM"])
                for program_id in (10205, 10206):
                    detail = self.program(program_id)
                    self.assertEqual(detail.get("max_program_tickets"), "50")
                    self.assertEqual(sum(int(goal.get("tickets")) for goal in detail.findall(
                        "stages/stage/goals/goal")), 50)
                may = self.program(10302)
                self.assertEqual(may.get("texture_name_bkg"), "BKG_MONTHLYAWARDS")
                stages = may.findall("stages/stage")
                self.assertEqual([stage.get("name") for stage in stages],
                                 ["Brandon Crawford", "Hector Neris", "Derek Dietrich", "Alex Wood"])
                self.assertEqual([stage.get("is_unlocked") for stage in stages], ["1", "0", "0", "0"])
                self.assertEqual([len(self.moment_goals(stage)) for stage in stages], [5, 5, 5, 5])
                rewards = may.findall("rewards/reward")
                self.assertEqual([row.get("tickets_required") for row in rewards if row.get("start_of_stage") == "1"],
                                 ["10", "30", "55", "80"])
                cards = [row.find("item").get("id") for row in rewards if row.get("tickets_required") in
                         ("25", "50", "75", "90", "100")]
                self.assertEqual(cards, list(MAY_CARDS))
                self.assertTrue(all(card in self.catalogue for card in cards))

    def test_disc_program_tiles_on_100(self):
        featured = self.request("program.list", program_group_id=10000)
        tiles = {row.get("id"): row.get("texture_name") for row in featured.findall("programs/program")}
        self.assertEqual(tiles, {"10101": "PRO_TILE_1STINN", "10102": "COLLECT_2NDINNING",
                                 "10103": "COLLECT_3RDINNING"})
        monthly = self.request("program.list", program_group_id=10006)
        self.assertEqual(monthly.find("active_program").get("texture_name"), "BKG_MONTHLYAWARDS")
        self.assertEqual([row.get("texture_name") for row in monthly.findall("programs/program")],
                         ["PRO_MONTHLY_APRIL", "PROGRAM_SM"])
        self.assertEqual(self.program(10301).get("texture_name_bkg"), "BKG_MONTHLYAWARDS")

    def test_cpu_game_credits_all_three_innings(self):
        payload = self.play_cpu(1)
        self.assertEqual(self.earned(10101, 10102, 10103), ["10", "10", "10"])
        self.request("mlb_game.create", blob=payload)
        self.play_cpu(1, complete=0, outcome="QUIT")
        self.assertEqual(self.earned(10101, 10102, 10103), ["10", "10", "10"])
        self.clear_moment(61012)
        self.assertEqual(self.earned(10101, 10102, 10103), ["20", "10", "10"])
        self.open(enabled=("april-content",))
        self.play_cpu(1)
        self.assertEqual(self.profile.data["progression"]["third_inning_stars"], 10)
        self.assertEqual(self.earned(10101, 10102), ["30", "20"])

    def test_third_inning_ladder_choices_and_restart_on_both_catalogues(self):
        for version in ("1.00", "1.08"):
            with self.subTest(version=version):
                self.fresh(version)
                state = copy.deepcopy(self.profile.data)
                receipts = self.session.progression.award_third_inning(state, 800)
                self.assertEqual([str(receipt["threshold"]) for receipt in receipts], THIRD_CUTOFFS + ["800"])
                self.profile.save(state)
                self.open(version=version)
                self.assertEqual(self.program(10103).get("max_program_tickets"), "900")
                self.assertEqual(self.program(10102).get("tickets_earned"), "0")
                self.assertEqual(self.session.progression.award_third_inning(self.profile.data, 0), [])
                by_threshold = {receipt["threshold"]: receipt for receipt in receipts}
                for threshold, expected in ((150, HENCHMEN), (300, BOSSES)):
                    self.assertEqual(by_threshold[threshold]["kind"], "pack")
                    _, offered = self.offer(by_threshold[threshold])
                    self.assertEqual(offered, expected)
                boss = by_threshold[300]
                reply, _ = self.offer(boss)
                keep = reply.find("draft/picks_current/item").get("id")
                before = self.profile.data["inventory"].get(keep, 0)
                self.request("inventory.draft_pack_submit_picks", item_draft_pack_id=boss["item"],
                             current_round=0, item_pick_ids=keep)
                self.assertEqual(self.profile.data["inventory"][keep], before + 1)
                self.open(version=version)
                self.assertEqual(self.profile.data["inventory"][keep], before + 1)

    def test_imported_editions_win_over_disc_stand_ins(self):
        hernandez, sutter, crawford, griffey = (stand_in_id(uuid) for uuid in (
            "35ba92dba7d4ffcb70b1815f9c0008fd", "5f68d79da98d5ad7e2fa873c8c8c0383",
            "52bba0492bf9dafb0adc932f95c72407", "5810733635b8629df4a4badaaef78f6c"))
        archives = {
            hernandez: ("1016371", "Breakout"),
            sutter: ("1008029", "Rookie"),
            crawford: ("1014648", "Monthly Awards"),
            griffey: ("1016281", "All-Star"),
        }
        for archive, (disc, series) in archives.items():
            self.catalogue[archive] = (dict(self.catalogue[disc][0], id=archive, series=series), False)
        self.open()
        rewards = (self.program(10205).find("rewards/reward/item").get("id"),
                   self.program(10302).find("rewards/reward[@tickets_required='25']/item").get("id"))
        self.assertEqual(rewards, (hernandez, crawford))
        state = copy.deepcopy(self.profile.data)
        receipts = self.session.progression.award_third_inning(state, 150)
        self.profile.save(state)
        _, offered = self.offer(receipts[-1])
        self.assertEqual(offered, {sutter, griffey})

    def test_henchman_pack_keeps_disc_griffey_without_the_import(self):
        griffey = stand_in_id("5810733635b8629df4a4badaaef78f6c")
        self.assertNotIn(griffey, self.catalogue)
        state = copy.deepcopy(self.profile.data)
        receipts = self.session.progression.award_third_inning(state, 150)
        self.profile.save(state)
        _, offered = self.offer(receipts[-1])
        self.assertEqual(offered, HENCHMEN)

    def test_existing_henchman_packs_only_update_before_first_open(self):
        key = "may-inning-henchmen"
        trammell = "1016377"
        legacy_pack = copy.deepcopy(BY_KEY[key])
        options = legacy_pack["tiers"][0]["pool"]["item_options"]
        if [trammell] not in options:
            options.insert(0, [trammell])
        legacy_pack["offers"] = 3
        state = copy.deepcopy(self.profile.data)
        unopened, shown, picked = (grant_pack(state, legacy_pack) for _ in range(3))
        self.profile.save(state)
        with patch.dict(BY_KEY, {key: legacy_pack}):
            shown_reply, _ = self.offer({"item": shown})
            self.offer({"item": picked})
            picked_reply = self.request("inventory.draft_pack_submit_picks", item_draft_pack_id=picked,
                                        current_round=0, item_pick_ids=trammell)
        self.open()
        _, offers = self.offer({"item": unopened})
        self.assertEqual(offers, HENCHMEN)
        replay, offers = self.offer({"item": shown})
        self.assertEqual(offers, HENCHMEN | {trammell})
        self.assertEqual(ET.tostring(replay), ET.tostring(shown_reply))
        replay, _ = self.offer({"item": picked})
        self.assertEqual(ET.tostring(replay), ET.tostring(picked_reply))

    def test_hernandez_and_dawson_award_once_and_credit_the_third_inning(self):
        for program_id, club, item, shared in ((10205, 24, "1016371", (10203, "8")),
                                               (10206, 17, "1015646", (10301, "5"))):
            with self.subTest(program=program_id):
                detail = self.program(program_id)
                before = self.profile.data["inventory"].get(item, 0)
                self.play_cpu(club)
                self.assertEqual(self.program(program_id).get("tickets_earned"), "8")
                # The same club win also counts for the April program that names it.
                self.assertEqual(self.program(shared[0]).get("tickets_earned"), shared[1])
                innings = [int(value) for value in self.earned(10102, 10103)]
                for goal in self.moment_goals(detail.find("stages/stage")):
                    payload = self.clear_moment(goal)
                self.assertEqual(self.program(program_id).get("tickets_earned"), "50")
                self.assertEqual(self.profile.data["inventory"][item], before + 1)
                self.assertEqual([int(value) for value in self.earned(10102, 10103)],
                                 [innings[0], innings[1] + 20])
                self.request("singles_mission.score_post", **payload)
                self.play_cpu(club)
                self.assertEqual(self.profile.data["inventory"][item], before + 1)
                self.assertEqual(self.profile.data["progression"]["claimed"].count(f"{program_id}:50"), 1)

    def test_player_moments_use_named_opponents(self):
        for mission, opponent, name in ((61442, "14", "Keith Crushes The Astros"),
                                        (61444, "15", "Hernandez Hits Braves"),
                                        (61441, "23", "Opening Series"),
                                        (61454, "20", "Dawson Drops Cubs")):
            row = self.request("singles_mission.view_missions_by_ids", moment_ids=mission).find(
                "SinglesMissionSet/SinglesMission")
            self.assertEqual((row.get("Name"), row.get("OppJerseyTeamId")), (name, opponent))

    def test_may_stages_lock_and_award_the_named_cards(self):
        detail = self.program(10302)
        stages = detail.findall("stages/stage")
        with self.assertRaisesRegex(DDRequestError, "May Awards stage"):
            self.clear_moment(61621)
        self.play_cpu(19)
        self.assertEqual(self.program(10302).get("tickets_earned"), "0")
        for index, (stage, club) in enumerate(zip(stages, (29, 19, 21, 27)), 1):
            for goal in self.moment_goals(stage):
                self.clear_moment(goal)
            self.play_cpu(club)
            self.assertEqual(self.program(10302).get("tickets_earned"), str(25 * index - 5))
            self.play_cpu(club)
            self.assertEqual(self.program(10302).get("tickets_earned"), str(25 * index))
            if index < len(stages):
                self.play_cpu(club)  # A third win in a finished stage adds nothing.
                self.assertEqual(self.program(10302).get("tickets_earned"), str(25 * index))
        inventory = self.profile.data["inventory"]
        for item in MAY_CARDS:
            self.assertGreaterEqual(inventory[item], 1)
        self.assertEqual(self.profile.data["progression"]["claimed"].count("10302:100"), 1)
        self.assertEqual(self.program(10301).get("tickets_earned"), "0")
        self.play_cpu(29)
        self.play_cpu(21)
        self.assertEqual(self.program(10302).get("tickets_earned"), "110")
        self.assertEqual(self.program(10302).get("max_program_tickets"), "120")
        repeat = self.program(10302).find("stages/stage[@stage='3']/goals[@id='4']/goal")
        self.assertEqual(repeat.get("id"), "50315")
        self.open()
        self.assertEqual(self.program(10302).get("tickets_earned"), "110")
        self.assertEqual(self.program(10302).get("current_stage"), "3")

    def test_settlement_replays_after_restart(self):
        detail = self.program(10206)
        for goal in self.moment_goals(detail.find("stages/stage")):
            moment = self.clear_moment(goal)
        game = self.play_cpu(17)
        self.assertEqual(self.program(10206).get("tickets_earned"), "50")
        stage = self.program(10302).find("stages/stage")
        for goal in self.moment_goals(stage):
            monthly_moment = self.clear_moment(goal)
        monthly_game = self.play_cpu(29)
        self.assertEqual(self.program(10302).get("tickets_earned"), "20")
        before = self.path.read_bytes()
        self.open()
        for payload in (game, monthly_game):
            self.request("mlb_game.create", blob=payload)
        for payload in (moment, monthly_moment):
            self.request("singles_mission.score_post", **payload)
        self.assertEqual(self.path.read_bytes(), before)

    def test_each_moment_group_has_one_row_and_keeps_all_sets(self):
        groups = self.request("singles_mission.get_groups_list").find("SinglesMissionGroups").get("ids").split(",")
        self.assertEqual(len(groups), len(set(groups)))
        for group, expected_sets in ((61200, [61210, 61410, 61420, 61430, 61440, 61450]),
                                     (61500, [61510, 61520, 61530, 61540]),
                                     (61600, [61610, 61620, 61630, 61640])):
            sets = self.request("singles_mission.view_sets", group_ids=group).findall("SinglesMissionGroup/Set")
            self.assertEqual([int(entry.get("Id")) for entry in sets], expected_sets)


if __name__ == "__main__":
    unittest.main()
