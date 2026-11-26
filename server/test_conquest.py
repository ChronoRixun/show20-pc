import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from dd import DDRequestError, LocalProfile, TEAM_ID
from server import LocalSession
from test_cpu import catalogue, game_data


class ConquestTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".conquest-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.path = self.folder / "fixture.json"
        self.addCleanup(self.folder.rmdir)
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.log = []
        self.open()
        self.rpc("arena_team.create", name="Fixture")

    def open(self, enabled=("conquest",)):
        self.profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0,
                                    collection="all", catalog=catalogue())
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
