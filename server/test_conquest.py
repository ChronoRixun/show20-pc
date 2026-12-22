import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from dd import DDRequestError, LocalProfile, TEAM_ID
from server import LocalSession
from shop import INSTANCE_BASE, OFFER_BASE
from test_cpu import catalogue, game_data
from test_profile_save import remove_profile_copies


class ConquestTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".conquest-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.path = self.folder / "fixture.json"
        self.addCleanup(self.folder.rmdir)
        self.addCleanup(remove_profile_copies, self.folder)
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.log = []
        self.catalog = catalogue()
        self.open()
        self.rpc("arena_team.create", name="Fixture")

    def open(self, enabled=("conquest",)):
        self.profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0,
                                    collection="all", catalog=self.catalog)
        self.session = LocalSession(None, 10200, profile=self.profile, log=self.log.append, enabled=enabled)

    def rpc(self, route, *, blob=None, **params):
        wire = self.session.service_reply(route, json.dumps(params), {"game_data": blob} if blob else {}, None)
        self.assertIsNotNone(wire, route)
        reply = ET.fromstring(wire)
        self.assertEqual(reply.findtext("status/id"), "0")
        return reply.find("response")

    def cq(self, route, **params):
        return self.rpc("arena_quests." + route, **params)

    def map(self):
        return self.cq("view").find("quests/quest")

    def cell(self, tile):
        word = int(self.map().get("bits").split(",")[tile])
        return (word >> 14) & 63, (word >> 7) & 127

    def select_attack(self):
        self.cq("challenge_team_view", terr_id_from=108, terr_id_to=109)
        options = self.rpc("game_option.view", game_type="ARENACONQ").find("game_options")
        self.assertEqual(options.get("innings"), "3")
        return options

    def fight(self, key, source=108):
        return self.cq("fight", terr_id=109, terr_from=source, action=1, uuid=key, skill_level=0)

    def upload(self, key, **fields):
        return self.rpc("mlb_game.create", blob=game_data(key, sub_mode=7, innings=3, local_away=True, **fields))

    def test_board_turn_and_transport_independent_mutation_replay(self):
        ch = self.cq("view_challenges").find("challenges/challenge")
        self.cq("update_active", challenge_id=ch.get("id"))
        initial = self.map()
        words = list(map(int, initial.get("bits").split(",")))
        self.assertEqual((len(words), sum(bool(word & (1 << 21)) for word in words)), (387, 4))
        self.assertEqual((initial.get("start_hex"), initial.get("phase")), ("108", "0"))
        with self.assertRaises(DDRequestError):
            self.cq("sim", attacker_id=108, defender_id=109, attacker_score=3, defender_score=0)
        self.cq("skip_phase")
        self.cq("skip_phase")
        self.assertEqual(self.map().get("phase"), "3")
        skills = self.cq("steal_fans_view").findall("steal_fans/teams/team/skill")
        self.assertEqual(len(skills), 5)
        self.cq("skip_phase")
        self.assertEqual(self.map().get("phase"), "4")
        self.assertIn("108", {row.get("id") for row in self.cq("get_connected_capital").findall("connected/con")})
        previous = self.cell(108)[1]
        self.cq("reinforce", terr_id=108, amount=1)
        self.cq("reinforce", terr_id=108, amount=1)
        self.assertEqual(self.cell(108), (30, previous + 1))
        self.cq("skip_phase")
        self.assertEqual(self.map().get("phase"), "5")
        self.cq("move", terr_from_id=108, terr_to_id=107, amount=1)
        self.assertEqual(self.cell(108), (30, previous))
        self.cq("skip_phase")
        self.open()
        board = self.map()
        self.assertEqual((board.get("turn"), board.get("phase")), ("2", "0"))

    def test_capture_requires_both_messages_and_pays_again_after_reset(self):
        first = str(uuid.uuid4())
        self.select_attack()
        self.upload(first)
        self.assertEqual(self.profile.wallet["stubs"], 1000)
        self.assertEqual(self.cell(109)[0], 1)
        self.open()
        self.fight(first)
        self.assertEqual((self.cell(109)[0], self.map().get("phase")), (30, "8"))
        self.assertEqual(self.profile.wallet["stubs"], 1500)
        summary = self.rpc("arena_game.summary", uuid=first).find("arena_game_summary")
        self.assertEqual((summary.get("sub_mode"), summary.get("game_type")), ("7", "Conquest"))
        post = self.rpc("mlb_game.view_post_game").find("post_game")
        self.assertEqual((post.get("stubs_earned"), post.get("xp_earned")), ("500", "500"))
        self.open()
        self.upload(first)
        self.assertEqual(self.profile.wallet["stubs"], 1500)
        self.cq("restart")
        self.assertEqual(self.cell(109)[0], 1)
        self.select_attack()
        self.fight(first)
        self.upload(first, runs=6)
        self.assertEqual((self.cell(109)[0], self.map().get("phase")), (30, "8"))
        self.assertEqual(self.profile.wallet["stubs"], 2000)
        latest = self.rpc("arena_game.summary", uuid=first).find("arena_game_summary/game")
        self.assertEqual((latest.get("id"), latest.get("away_runs")), ("2", "6"))
        self.upload(first, runs=6)
        self.upload(first)
        self.assertEqual(self.profile.wallet["stubs"], 2000)

    def test_wrong_match_loss_quit_and_fan_steal(self):
        self.select_attack()
        key = str(uuid.uuid4())
        self.fight(key)
        with self.assertRaises(DDRequestError):
            self.upload(str(uuid.uuid4()))
        with self.assertRaises(DDRequestError):
            self.upload(key, club=0)
        self.upload(key, runs=1)
        self.assertEqual(self.cell(109)[0], 1)
        self.assertEqual(self.profile.wallet["stubs"], 1200)
        self.select_attack()
        quit_id = str(uuid.uuid4())
        self.fight(quit_id)
        self.upload(quit_id, complete=0, outcome="QUIT")
        self.assertEqual(self.cell(109)[0], 1)
        self.assertEqual(self.profile.wallet["stubs"], 1200)
        self.cq("skip_phase")
        self.assertEqual(self.map().get("phase"), "3")
        before = self.cell(109)[1]
        self.rpc("game_option.view", game_type="ARENACONQ")
        steal = str(uuid.uuid4())
        self.fight(steal, source=-1)
        self.upload(steal)
        self.assertEqual(self.cell(109), (1, before - 1))
        self.assertEqual((self.map().get("phase"), self.map().get("reinforcements")), ("4", "2"))
        self.assertEqual(self.profile.wallet["stubs"], 1400)

    def test_conquest_preview_does_not_consume_normal_cpu_pending(self):
        self.select_attack()
        loading = self.rpc("arena_squad.get_loading_screen", home_team_id=1, away_team_id=TEAM_ID)
        self.assertEqual(len(loading.findall("cards/player")), 36)
        self.assertIsNone(self.profile.data.get("cpu", {}).get("pending"))
        self.rpc("game_player.create_game_and_join_server_cpu")
        self.rpc("arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=0)
        normal = self.profile.data["cpu"]["pending"].copy()
        key = str(uuid.uuid4())
        self.fight(key)
        self.upload(key)
        self.assertEqual(self.profile.data["cpu"]["pending"], normal)

    def test_failed_result_save_leaves_the_fight_replayable(self):
        key = str(uuid.uuid4())
        self.select_attack()
        self.fight(key)
        snapshot = self.path.read_bytes()
        with patch.object(self.profile, "save", side_effect=OSError("fixture write failed")):
            with self.assertRaises(OSError):
                self.upload(key)
        self.assertEqual(self.path.read_bytes(), snapshot)
        self.assertEqual(self.profile.wallet["stubs"], 1000)
        self.open()
        self.upload(key)
        self.assertEqual((self.profile.wallet["stubs"], self.cell(109)[0]), (1500, 30))

    def select_run_it_back(self):
        base = catalogue()
        for club in (2, 6, 15, 24, 27):
            for card, _ in base.values():
                if card["team_id"] == "0":
                    player = card.copy()
                    for key in ("id", "roster_player_id"):
                        player[key] = str(int(player[key]) + club * 100)
                    player["team_id"] = str(club)
                    self.catalog[player["id"]] = player, False
        for item in range(1, 6):
            player = dict(next(iter(base.values()))[0], id=str(item), roster_player_id=str(item),
                          rank="96", rarity_id="4", series="Awards", team_id="30")
            self.catalog[str(item)] = player, False
        player = dict(next(iter(base.values()))[0], id="6", roster_player_id="6", rank="81", rarity_id="3")
        self.catalog["6"] = player, False
        self.open()
        choices = self.cq("view_challenges").findall("challenges/challenge")
        self.assertEqual([row.get("name") for row in choices], ["Fenway Foothold", "Run It Back"])
        self.assertEqual([(row.get("cover_texture"), row.get("preview_texture")) for row in choices],
                         [("CONQUEST_STARTER", "CONQUEST_STARTER_PREVIEW"), ("", "")])
        self.assertTrue(all(row.get("description").startswith(row.get("name") + ": ") for row in choices))
        self.cq("update_active", challenge_id=choices[1].get("id"))
        return choices[1].get("id")

    def play_run_it_back(self, target, club, *, source=None, skill=0, upload_first=False):
        source = target - 1 if source is None else source
        if source != -1:
            self.cq("challenge_team_view", terr_id_from=source, terr_id_to=target)
        self.assertEqual(self.rpc("game_option.view", game_type="ARENACONQ").find("game_options").get("innings"), "3")
        self.assertEqual(len(self.rpc("arena_squad.get_loading_screen", home_team_id=club, away_team_id=TEAM_ID)
                             .findall("cards/player")), 36)
        key = str(uuid.uuid4())
        params = dict(terr_id=target, terr_from=source, action=1, uuid=key, skill_level=skill)
        if upload_first:
            self.upload(key, club=club)
            self.open()
        self.cq("fight", **params)
        self.upload(key, club=club)
        return key

    def test_run_it_back_persists_and_awards_goals_atomically_across_two_clears(self):
        challenge = self.select_run_it_back()
        board = self.map()
        self.assertEqual(board.get("chal_id"), challenge)
        self.assertEqual(sum(bool(int(word) & (1 << 20)) for word in board.get("bits").split(",")), 7)
        self.cq("skip_phase")
        self.assertEqual(len(self.cq("steal_fans_view").findall("steal_fans/teams/team")), 6)
        self.play_run_it_back(108, 15, source=-1, skill=1, upload_first=True)
        self.assertEqual(self.cell(108)[0], 15)
        self.assertEqual(len(self.profile.data["shop"]["offers"]), 2)
        self.cq("skip_phase")
        self.map()
        self.cq("skip_phase")
        self.play_run_it_back(107, 2)
        self.cq("update_active", challenge_id=62001)
        self.assertEqual(self.cell(109)[0], 1)
        self.open()
        self.cq("update_active", challenge_id=challenge)
        self.assertEqual(self.cell(107)[0], 30)

        opponents = list(zip(range(107, 113), (2, 15, 1, 6, 24, 27)))
        for target, club in opponents[1:-1]:
            self.play_run_it_back(target, club)
        target, club = opponents[-1]
        self.cq("challenge_team_view", terr_id_from=target - 1, terr_id_to=target)
        key = str(uuid.uuid4())
        self.cq("fight", terr_id=target, terr_from=target - 1, action=1, uuid=key, skill_level=0)
        before = self.path.read_bytes()
        with patch.object(self.profile, "save", side_effect=OSError("fixture write failed")):
            with self.assertRaises(OSError):
                self.upload(key, club=club)
        self.assertEqual(self.path.read_bytes(), before)
        self.open()
        self.upload(key, club=club)
        view = self.cq("view")
        self.assertEqual(view.find("quests/quest").get("phase"), "8")
        notices = view.findall("quests/completed_goals/goal")
        self.assertEqual(len(notices), 5)
        self.assertEqual(notices[-1].find("item").get("type_id"), "6")
        claims = dict(self.profile.data["conquest"]["rib_first_awards"])
        first_choice = self.profile.data["conquest"]["run_it_back"]["awards"]["5"][0]
        offers = self.profile.data["shop"]["offers"]
        earned_ids = [item for ids in claims.values() for item in ids] + [first_choice]
        packs = [offers[str(int(item) - INSTANCE_BASE + OFFER_BASE)]["pack"]["key"] for item in earned_ids]
        self.assertEqual(len(packs), 7)
        self.assertTrue(all(1 <= int(key.removeprefix("headliners-")) <= 31 for key in packs[:4]))
        self.assertEqual(packs[4:], ["headliners-45", "ballin", "rib"])
        self.assertGreaterEqual(self.profile.wallet["stubs"], 2400)
        draft = self.rpc("inventory.draft_pack_open", item_id=first_choice).find("draft")
        choices = draft.findall("picks_current/item")
        self.assertEqual(len(choices), 5)
        self.assertEqual(draft.get("picks_total"), "1")
        self.rpc("inventory.draft_pack_submit_picks", item_draft_pack_id=first_choice, current_round=0,
                 item_pick_ids=choices[0].get("id"))
        self.cq("restart")
        for target, club in opponents:
            self.play_run_it_back(target, club)
        self.upload(key, club=opponents[-1][1])
        view = self.cq("view")
        self.assertEqual(view.find("quests/quest").get("phase"), "8")
        self.assertEqual(self.profile.data["conquest"]["rib_first_awards"], claims)
        second_choice, = view.findall("quests/completed_goals/goal")
        self.assertEqual(second_choice.get("number"), "5")
        self.assertNotEqual(second_choice.get("item_id"), first_choice)
