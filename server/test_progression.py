import copy
import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from cards import DISC_ITEM_OFFSET
from cpu import decode_result
from dd import TEAM_ID, LocalProfile, load_catalog
from moment_content import GRANDERSON_CARD, GRANDERSON_PROGRAM, GRANDERSON_SET
from progression import REPEAT_START, REPEAT_STEP, XP_LADDER
from server import LocalSession
from test_cpu import catalogue, game_data
from test_profile_save import remove_profile_copies



def installed_catalogue(test, name):
    """A catalogue built from the player's own game files; a fresh checkout has none, so skip."""
    path = Path(__file__).with_name(name)
    if not path.is_file():
        test.skipTest(f"{name} has not been built from the game files")
    return load_catalog(path)

class ProgressionTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".progression-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.path = self.folder / "player.json"
        self.addCleanup(self.folder.rmdir)
        self.addCleanup(remove_profile_copies, self.folder)
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.catalog = catalogue()
        for item, name in (("1003011", "Jackie Robinson"), ("1001085", "Adam Dunn"), ("486221200", "Roy Oswalt")):
            template = self.catalog[str(DISC_ITEM_OFFSET + 401)][0]
            first, last = name.split()
            self.catalog[item] = (dict(template, id=item, first_name=first, last_name=last, series="Disc Legends"), False)
        self.logs = []

    def open(self, collection="fresh", **options):
        self.profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0,
                                    collection=collection, catalog=self.catalog)
        self.session = LocalSession(None, 10200, profile=self.profile, log=self.logs.append, **options)

    def request(self, route, *, blob=None, **params):
        xml = self.session.service_reply(route, json.dumps(params), {} if blob is None else {"game_data": blob}, None)
        self.assertIsNotNone(xml, route)
        doc = ET.fromstring(xml)
        self.assertEqual(doc.findtext("status/id"), "0")
        return doc.find("response")

    def profile_xp(self):
        return int(self.request("universal_profile.update").find("universal_profile").get("xp"))

    def disc_only_catalogue(self, name):
        path = Path(__file__).with_name(name)
        if not path.is_file():
            self.skipTest(f"{name} has not been built from the game files")
        records = json.loads(path.read_text(encoding="utf-8"))
        disc = [row for row in records if row["id"] == DISC_ITEM_OFFSET + row["roster_player_id"]]
        fixture = self.folder / "disc-catalogue.json"
        fixture.write_text(json.dumps(disc), encoding="utf-8")
        self.addCleanup(fixture.unlink, missing_ok=True)
        return fixture

    def matches(self, payload, *, away=False):
        self.request("game_player.create_game_and_join_server_cpu")
        home_team, away_team = (1, TEAM_ID) if away else (TEAM_ID, 1)
        self.request("arena_squad.get_loading_screen", home_team_id=home_team, away_team_id=away_team)
        self.request("mlb_game.create", blob=payload)

    def test_views_match_the_base_client_shapes(self):
        self.open()
        self.request("arena_team.create", name="Tester")
        panel = self.request("arena_home.panels").find("program")
        featured = self.request("program.list", program_group_id=10000)
        self.assertEqual(featured.find("active_program").get("id"), panel.get("id"))
        self.assertEqual(featured.find("programs/program").get("name"), "1st Inning Program")
        self.assertEqual(self.request("program.list", program_group_id=10002).findall("programs/program"), [])
        path = self.request("program.view", program_id=10029).find("program")
        self.assertEqual((path.get("current_stage"), path.get("tickets_earned")), ("0", "1"))
        rewards = path.findall("rewards/reward")
        # Reward headers read "LEVEL <tickets_required>", so the path is sent in levels.
        ladder = [str(level) for level, _, _ in XP_LADDER] + [str(1 + (REPEAT_START + REPEAT_STEP) // 500)]
        self.assertEqual([row.get("tickets_required") for row in rewards], ladder)
        self.assertEqual(ladder[:3] + ladder[-2:], ["4", "5", "6", "100", "110"])
        self.assertEqual([row.get("type_id") for row in rewards[:3]], ["-1", "4", "0"])
        self.assertEqual([row.get("display_index") for row in rewards[:3]], ["2", "1", "1"])
        self.assertTrue(all(row.find("item") is not None for row in rewards))
        self.assertEqual(rewards[-1].get("name"), "Repeatable every 10 levels: The Show 5-Pack Box")
        self.assertEqual((path.get("max_program_tickets"), path.get("tickets_earned"), path.get("xp_earned")),
                         ("100", "1", "0"))
        featured = self.request("program.view", program_id=panel.get("id")).find("program")
        stage = featured.find("stages/stage")
        self.assertEqual((stage.get("current_tickets"), stage.get("max_tickets")), ("0", "1000"))
        self.assertEqual(len(featured.findall("stages/stage/goals/goal[@type='2']")), 4)
        self.assertEqual([row.get("tickets_required") for row in featured.findall("rewards/reward")],
                         ["100", "150", "200", "300", "400", "600", "700", "750", "800", "900", "950", "1000"])
        self.assertIsNone(self.request("program.view", program_id=10069).find("program"))
        self.assertEqual(self.profile_xp(), 0)
        for route in ("mission.view_client", "mission.view_slots", "mission.view_group"):
            rows = self.request(route, mission_group_id=10000).findall("missions/mission")
            self.assertEqual([row.get("current_progress") for row in rows], ["0"] * 4)
            self.assertEqual([row.find("reward/extras/extra").get("amount") for row in rows],
                             ["500", "1000", "500", "1000"])
        self.assertEqual(self.request("mission.view_groups", mission_group_category="exchange")
                         .findall("mission_groups/mission_group"), [])

    def test_one_game_crosses_all_xp_tiers_and_restart_does_not_pay_twice(self):
        self.open()
        self.request("arena_team.create", name="Tester")
        identifier = str(uuid.uuid4())
        payload = game_data(identifier, hits=20, home_runs=3, strikeouts=6, innings=1, local_away=True)
        self.assertEqual(decode_result(payload)["mission_stats"]["away"],
                         {"hits": 20, "home_runs": 3, "strikeouts": 6})
        self.assertNotIn("1003011", self.profile.data["inventory"])
        self.matches(payload, away=True)
        self.assertEqual(self.profile_xp(), 2500)
        self.assertEqual(self.profile.wallet["stubs"], 1450)
        self.assertEqual(self.profile.data["inventory"]["1003011"], 1)
        pending = self.request("inventory.view_packs").findall("items/item")
        self.assertEqual([row.get("name") for row in pending], ["The Show Pack"])
        post = self.request("mlb_game.view_post_game", uuid=identifier).find("post_game")
        self.assertEqual((post.get("xp_earned"), post.get("stubs_earned")), ("2500", "450"))
        self.assertEqual([row.get("type_id") for row in post.findall("rewards/reward")], ["4", "0"])
        self.assertEqual([row.get("current_progress") for row in post.findall("missions/mission")],
                         ["0", "0", "0", "1"])
        snapshot = self.path.read_bytes()
        self.open()
        self.request("mlb_game.create", blob=payload)
        rewards = self.request("program.view", program_id=10029).findall("program/rewards/reward")
        self.assertEqual([row.get("is_claimed") for row in rewards], ["1"] * 3 + ["0"] * (len(rewards) - 3))
        self.request("mlb_game.view_post_game", uuid=identifier)
        self.assertEqual(self.path.read_bytes(), snapshot)
        self.assertEqual(len(self.request("inventory.view_packs").findall("items/item")), 1)
        self.assertEqual(len([line for line in self.logs if "xp_tier " in line]), 3)
        reveal = self.request("inventory.open_pack", item_id=pending[0].get("id"))
        self.assertEqual(len(reveal.findall("items/item")), 4)
        self.assertEqual(self.profile.wallet["stubs"], 1450)
        self.assertEqual(self.request("inventory.view_packs").findall("items/item"), [])

    def test_cycles_and_inning_rewards_preserve_duplicates_in_all_mode(self):
        self.catalog = installed_catalogue(self, "catalogue-local.json")
        self.open("all")
        self.request("arena_team.create", name="Tester")
        jackie_before = self.profile.data["inventory"]["1003011"]
        dunn_before = self.profile.data["inventory"]["1001085"]
        for _ in range(3):
            self.matches(game_data(str(uuid.uuid4()), hits=20, home_runs=3, strikeouts=6))
        panel = self.request("arena_home.panels").find("program")
        featured = self.request("program.view", program_id=panel.get("id")).find("program")
        self.assertEqual(featured.get("tickets_earned"), "180")
        stage = featured.find("stages/stage")
        self.assertEqual((stage.get("current_tickets"), stage.get("max_tickets")), ("180", "1000"))
        self.assertEqual([row.get("is_claimed") for row in featured.findall("rewards/reward")],
                         ["1", "1"] + ["0"] * 10)
        self.assertEqual(self.profile.data["inventory"]["1003011"], jackie_before + 1)
        self.assertEqual(self.profile.data["inventory"]["1001085"], dunn_before)
        packs = [row.get("name") for row in self.request("inventory.view_packs").findall("items/item")]
        self.assertCountEqual(packs, ["The Show Pack"] * 6 + ["XP Silver Player Choice", "Headliners Set 1",
                                                            "1st Inning Henchman Choice Pack", "Ballin' Is a Habit Pack"])
        self.assertEqual(self.profile_xp(), 8500)

    def test_inning_ladder_and_legacy_claim_receipt(self):
        self.catalog = installed_catalogue(self, "catalogue-local.json")
        self.open()
        self.request("arena_team.create", name="Tester")
        identifier = str(uuid.uuid4())
        payload = game_data(identifier)
        self.matches(payload)
        legacy_receipt = {"program": 10101, "threshold": 150, "kind": "card", "value": "1001085", "amount": 1}
        state = copy.deepcopy(self.profile.data)
        state["progression"].update(stars=300, claimed=["10101:100", "10101:150", "10101:200", "10101:300"])
        stored_id = state["cpu"]["last"]
        state["cpu"]["games"][stored_id]["tier_rewards"].append(legacy_receipt)
        self.profile.save(state)
        self.open()
        _, receipts = self.session.progression.award_progress(self.profile.data, 0, stars=1000)
        self.assertEqual([(r["threshold"], r["value"], r["amount"]) for r in receipts], [
            (400, "box-5", 5), (600, "prospect-1", 1), (700, 250, 250), (750, "box-10", 10),
            (800, "ballin", 1), (900, "box-10", 10), (950, "prospect-1", 1), (1000, "box-20", 20),
        ])
        self.assertEqual(self.profile.data["progression"]["stars"], 1000)
        self.assertIn(legacy_receipt, self.profile.data["cpu"]["games"][stored_id]["tier_rewards"])
        self.assertEqual(self.session.progression.award_progress(self.profile.data, 0, stars=1000), (0, []))
        fresh = copy.deepcopy(self.profile.data)
        fresh["progression"] = {}
        _, initial = self.session.progression.award_progress(fresh, 0, stars=300)
        self.assertEqual([r["value"] for r in initial], ["headliners-1", "inning-1-henchman", "ballin", "inning-1-boss"])

    def test_quit_and_failed_save_leave_awards_unpaid(self):
        self.open()
        self.request("arena_team.create", name="Tester")
        self.matches(game_data(str(uuid.uuid4()), outcome="QUIT", complete=0,
                               hits=20, home_runs=3, strikeouts=6))
        self.assertEqual(self.profile_xp(), 0)
        self.assertEqual(self.profile.wallet["stubs"], 1000)
        identifier = str(uuid.uuid4())
        payload = game_data(identifier, hits=20, home_runs=3, strikeouts=6)
        with patch.object(self.profile, "save", side_effect=OSError("test write failure")):
            with self.assertRaisesRegex(OSError, "test write failure"):
                self.request("mlb_game.create", blob=payload)
        self.assertEqual(self.profile_xp(), 0)
        self.assertEqual(self.request("inventory.view_packs").findall("items/item"), [])
        self.assertFalse(any("xp_tier " in line for line in self.logs))
        self.open()
        self.request("mlb_game.create", blob=payload)
        self.assertEqual(self.profile_xp(), 2500)

    def test_program_groups_select_their_native_layouts(self):
        self.open()
        for group, mode in ((10000, "1"), (10001, "1"), (10002, "0"), (10005, "0"), (10006, "0")):
            with self.subTest(group=group):
                reply = self.request("program.list", program_group_id=group)
                self.assertEqual(reply.find("programs").get("display_mode"), mode)

    def test_program_group_rows_match_their_details(self):
        self.open()
        for group, expected in ((10000, (10101,)), ("10001", (10101,)), (10005, ()), (10006, ())):
            with self.subTest(group=group):
                reply = self.request("program.list", program_group_id=group)
                active = reply.find("active_program")
                listing = reply.find("programs")
                self.assertEqual(int(active.get("id")), expected[0] if expected else 0)
                for field in ("name_short", "subtitle", "texture_name", "is_complete", "percent_complete"):
                    self.assertIn(field, active.attrib)
                rows = listing.findall("program")
                self.assertEqual(tuple(int(row.get("id")) for row in rows), expected)
                for row in rows:
                    self.assertEqual(row.attrib, dict(active.attrib, texture_name="PRO_TILE_1STINN"))
                    self.assertEqual(active.get("texture_name"), "PRO_1STINN")
                    detail = self.request("program.view", program_id=row.get("id")).find("program")
                    self.assertEqual(detail.get("id"), row.get("id"))
                    self.assertEqual(detail.get("texture_name"), "PRO_1STINN")
                    stage = detail.find("stages/stage")
                    self.assertEqual((detail.get("current_stage"), stage.get("stage")), ("0", "0"))
                    self.assertEqual((stage.get("current_tickets"), stage.get("max_tickets")), ("0", "1000"))

    def test_disc_catalogues_supply_the_player_program_and_keep_the_archive_edition(self):
        for name, version, art_108, texture in (
            ("catalogue-local.json", "1.00", False, "PROGRAM_SM"),
            ("catalogue-local.json", "1.00", True, "PRO_PLAYER_INN_1_GRANDERSON_CURTIS"),
            ("catalogue-108.json", "1.08", False, "PRO_PLAYER_INN_1_GRANDERSON_CURTIS"),
        ):
            with self.subTest(version=version, art_108=art_108):
                reference = installed_catalogue(self, name)[GRANDERSON_CARD]
                path = self.disc_only_catalogue(name)
                original = path.read_bytes()
                self.catalog = load_catalog(path)
                self.assertEqual(self.catalog[GRANDERSON_CARD], reference)
                self.assertEqual(load_catalog(path), self.catalog)
                self.assertEqual(path.read_bytes(), original)
                self.open(version=version, art_108=art_108)
                response = self.request("program.list", program_group_id=10005)
                self.assertEqual(response.find("programs").get("display_mode"), "0")
                row, = response.findall("programs/program")
                self.assertEqual((row.get("id"), row.get("name"), row.get("texture_name")),
                                 (str(GRANDERSON_PROGRAM), "Curtis Granderson", texture))
                self.assertEqual(response.find("active_program").get("id"), row.get("id"))
                program = self.request("program.view", program_id=row.get("id")).find("program")
                self.assertEqual(program.find("rewards/reward/item").get("id"), GRANDERSON_CARD)
                self.assertEqual(program.get("texture_name"), "PRO_1STINN")
                self.assertEqual(len(program.findall("stages/stage/goals/goal[@type='1']")), 7)
                self.assertNotIn(GRANDERSON_CARD, self.profile.data["inventory"])

    def test_missing_disc_player_hides_program_and_preserves_previous_grant(self):
        self.catalog = installed_catalogue(self, "catalogue-local.json")
        del self.catalog[str(DISC_ITEM_OFFSET + 3370)]
        self.open()
        state = copy.deepcopy(self.profile.data)
        state["inventory"][GRANDERSON_CARD] = 1
        self.profile.save(state)

        self.open()
        self.assertEqual(self.request("program.list", program_group_id=10005).findall("programs/program"), [])
        self.assertIsNone(self.request("program.view", program_id=GRANDERSON_PROGRAM).find("program"))
        state = copy.deepcopy(self.profile.data)
        self.assertEqual(self.session.progression.award_player_program(
            state, GRANDERSON_PROGRAM, "test", 50), [])
        self.assertEqual(state, self.profile.data)
        self.assertEqual(self.profile.data["inventory"][GRANDERSON_CARD], 1)

        path = self.disc_only_catalogue("catalogue-local.json")
        original = path.read_bytes()
        records = json.loads(original)
        path.write_text(json.dumps([row for row in records if row["id"] != DISC_ITEM_OFFSET + 3370]),
                        encoding="utf-8")
        self.catalog = load_catalog(path)
        self.assertNotIn(GRANDERSON_CARD, self.catalog)
        self.open()
        self.assertEqual(self.profile.data["inventory"][GRANDERSON_CARD], 1)
        path.write_bytes(original)
        self.catalog = load_catalog(path)
        self.open()
        self.assertEqual(self.profile.owned_card(GRANDERSON_CARD)["quantity"], "1")

    def test_granderson_series_and_all_star_cpu_program_pay_once(self):
        catalogue_path = self.disc_only_catalogue("catalogue-local.json")
        self.catalog = load_catalog(catalogue_path)
        self.open()
        self.request("arena_team.create", name="Tester")
        self.assertEqual(self.request("program.list", program_group_id=10005)
                         .find("programs/program").get("id"), str(GRANDERSON_PROGRAM))
        program = self.request("program.view", program_id=GRANDERSON_PROGRAM).find("program")
        self.assertEqual((program.get("tickets_earned"), program.get("max_program_tickets")), ("0", "50"))
        self.assertEqual(len(program.findall("stages/stage/goals/goal[@type='1']")), 7)
        group = self.request("singles_mission.view_sets", group_ids="61200").find("SinglesMissionGroup/Set")
        self.assertEqual((group.get("Id"), group.get("Name")), (str(GRANDERSON_SET), "Curtis Granderson"))
        missions = self.request("singles_mission.view_missions", set_ids=GRANDERSON_SET).findall(
            "SinglesMissionSet/SinglesMission")
        self.assertEqual([int(row.get("NumGames")) for row in missions], [3, 1, 3, 1, 1, 9, 5])

        def post(row, game, complete):
            criteria = json.loads(row.get("WinningCriteriaDetail"))["stat_conditions"]
            totals = [{"id": c["id"], "value": c["value"] if complete else 0, "success": int(complete)}
                      for c in criteria]
            return self.request("singles_mission.score_post", mission_id=row.get("Id"), game_id=game,
                                winning_criteria_achieved=",".join(str(c["id"]) for c in criteria) if complete else "",
                                losing_criteria_achieved="", data={"winning_totals": totals, "losing_totals": []}
                                ).find("SinglesMissionProgress")

        first = missions[0]
        option = json.loads(first.get("PerGameOptions"))["OptionsList"][0]
        self.assertEqual(option["GameplaySetupData"]["HittingDifficulty"], "1")
        team_id = option["UsersTeamData"]["TeamId"]
        lineup = self.request("singles_mission.view_teams", team_ids=team_id)
        card = lineup.find(f"arena_players/arena_player[@id='{GRANDERSON_CARD}']")
        self.assertEqual(card.get("rwdh_ord"), str(option["StartingSituationData"]["userCurrentBatter"]))
        self.assertEqual(post(first, 0, False).get("games_completed"), "1")
        snapshot = self.path.read_bytes()
        self.open()
        self.assertEqual(post(first, 0, False).get("games_completed"), "1")
        self.assertEqual(self.path.read_bytes(), snapshot)
        self.assertEqual(post(first, 1, False).get("games_completed"), "2")
        with patch.object(self.profile, "save", side_effect=OSError("test write failure")):
            with self.assertRaisesRegex(OSError, "test write failure"):
                post(first, 2, True)
        self.assertEqual(self.profile_xp(), 0)
        post(first, 2, True)
        for row in missions[1:]:
            post(row, 0, True)
        before = self.path.read_bytes()
        self.open()
        post(first, 2, True)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.profile_xp(), 6950)
        program = self.request("program.view", program_id=GRANDERSON_PROGRAM).find("program")
        self.assertEqual(program.get("tickets_earned"), "42")
        self.assertNotIn(GRANDERSON_CARD, self.profile.data["inventory"])

        def cpu_match(club, *, runs=4, outcome="FINISHED"):
            payload = game_data(str(uuid.uuid4()), club=club, runs=runs, outcome=outcome)
            self.request("arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=club)
            self.request("mlb_game.create", blob=payload)
            return payload

        cpu_match(2)  # No preset has been served.
        self.assertEqual(self.session.progression.points(GRANDERSON_PROGRAM), 42)
        self.open(cpu_difficulty="All-Star")
        options = self.request("game_option.view", game_type="ARENA").find("game_options")
        self.assertEqual((options.get("hitting_difficulty"), options.get("pitching_difficulty")), ("All-Star", "All-Star"))
        cpu_match(1)
        cpu_match(2, runs=0)
        cpu_match(2, outcome="QUIT")
        self.assertEqual(self.session.progression.points(GRANDERSON_PROGRAM), 42)
        payload = cpu_match(2)
        self.assertEqual(self.session.progression.points(GRANDERSON_PROGRAM), 50)
        self.assertEqual(self.profile.data["inventory"][GRANDERSON_CARD], 1)
        self.catalog = load_catalog(catalogue_path)
        self.open(cpu_difficulty="All-Star")
        self.request("mlb_game.create", blob=payload)
        self.request("game_option.view", game_type="ARENA")
        cpu_match(2)
        self.assertEqual(self.profile.data["inventory"][GRANDERSON_CARD], 1)

    def test_xp_track_items_use_card_and_pack_faces_from_both_catalogues(self):
        for catalogue_file in ("catalogue-local.json", "catalogue-108.json"):
            with self.subTest(catalogue=catalogue_file):
                path = Path(__file__).with_name(catalogue_file)
                if not path.is_file():
                    # Built from the player's own game files on first start; not part of a checkout.
                    self.skipTest(f"{catalogue_file} has not been built from the game files")
                self.catalog = load_catalog(path)
                self.open()
                track = self.request("program.view", program_id=10029).find("program")
                stubs, pack, card = track.findall("rewards/reward")[:3]
                self.assertEqual([row.get("display_index") for row in (stubs, pack, card)], ["2", "1", "1"])
                self.assertEqual(stubs.find("extras/extra").get("amount"), "250")
                pack = pack.find("item")
                self.assertEqual((pack.get("type_id"), pack.get("name"), pack.get("texture_name"), pack.get("quantity")),
                                 ("4", "The Show Pack", "PACK_THESHOW", "1"))
                card = card.find("item")
                expected = self.catalog["1003011"][0]
                for field in ("id", "name", "first_name", "last_name", "rank", "roster_player_id",
                              "actionshot_handle", "actionshot_id", "contact_left", "power_right"):
                    self.assertEqual(card.get(field), expected[field], field)
                self.assertEqual(card.get("quantity"), "1")

    def test_missing_reward_card_has_the_same_preview_and_wallet_credit(self):
        del self.catalog["1003011"]
        self.open()
        self.request("arena_team.create", name="Tester")
        card_tier = self.request("program.view", program_id=10029).findall("program/rewards/reward")[2]
        self.assertEqual(card_tier.find("item").get("name"), "Stubs")
        self.assertEqual(card_tier.find("extras/extra").get("amount"), "250")
        self.matches(game_data(str(uuid.uuid4()), hits=20, home_runs=3, strikeouts=6))
        self.assertEqual(self.profile.wallet["stubs"], 1700)
        self.assertNotIn("1003011", self.profile.data["inventory"])

    def test_last_tier_repeats_every_step_without_end_or_double_pay(self):
        self.open()
        # The small fixture catalogue cannot fill choice packs; the real catalogues can.
        self.enterContext(patch.object(self.session.shop, "available", return_value=True))
        self.request("arena_team.create", name="Tester")
        state = self.profile.data
        state["cpu"] = {"xp": REPEAT_START - 1}
        state["progression"] = {"claimed": [f"10029:{(level - 1) * 500}" for level, _, _ in XP_LADDER[:-1]]}
        self.profile.save(state)
        stubs = self.profile.wallet["stubs"]
        packs = len(self.request("inventory.view_packs").findall("items/item"))
        # 1 XP finishes the ladder; 3 * REPEAT_STEP more pays three repeats in rotation.
        with self.subTest("capstone"):
            self.profile.save(self.with_award(1))
            self.assertEqual(self.profile.data["progression"].get("xp_repeats", 0), 0)
        self.profile.save(self.with_award(3 * REPEAT_STEP))
        self.assertEqual(self.profile.data["progression"]["xp_repeats"], 3)
        self.assertEqual(self.profile.wallet["stubs"], stubs + 5000)
        names = [row.get("name") for row in self.request("inventory.view_packs").findall("items/item")]
        self.assertEqual(len(names), packs + 1 + 5 + 1)  # Endgame choice, a 5-pack box, an XP Reward Choice
        self.assertIn("XP Endgame Choice", names)
        self.assertIn("XP Reward Choice", names)
        self.assertEqual(sum(1 for line in self.logs if "xp_repeat " in line), 3)
        path = self.request("program.view", program_id=10029).find("program")
        last = path.findall("rewards/reward")[-1]
        nxt = str(1 + (REPEAT_START + 4 * REPEAT_STEP) // 500)
        self.assertEqual((last.get("tickets_required"), last.get("is_claimed")), (nxt, "0"))
        self.assertEqual(last.get("name"), "Repeatable every 10 levels: The Show 5-Pack Box")
        self.assertEqual((path.get("max_program_tickets"), path.get("is_complete")), (nxt, "0"))
        # Re-settling with no new XP pays nothing more.
        self.profile.save(self.with_award(0))
        self.assertEqual(self.profile.data["progression"]["xp_repeats"], 3)
        self.assertEqual(self.profile.wallet["stubs"], stubs + 5000)

    def with_award(self, xp):
        state = copy.deepcopy(self.profile.data)
        _, receipts = self.session.progression.award_progress(state, xp)
        self.session.progression.log_tiers("test", receipts)
        return state


if __name__ == "__main__":
    unittest.main()
