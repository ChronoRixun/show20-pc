import datetime
import json
import struct
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from cards import DISC_ITEM_OFFSET, GROUP_SIZES
from cpu import STUBS_PER_GAME, XP_PER_GAME, decode_result
from dd import DDRequestError, TEAM_ID, LocalProfile, lineup_element
from protocol import ACCOUNT_ID, string
from server import LocalSession
from test_profile_save import remove_profile_copies


def game_data(game_uuid, *, outcome="FINISHED", complete=1, local=ACCOUNT_ID, club=1, runs=4, ai=1, innings=9,
              hits=9, home_runs=0, strikeouts=0, local_away=False, sub_mode=3, update_word=None):
    """Show 20 wire order at 0x148bfd0, with a short line-score log."""
    home = [0] * 35
    home[0], home[3], home[7], home[17], home[27] = hits, home_runs, runs, 1, strikeouts
    away = [0] * 35
    away[0], away[7], away[17] = 5, 2, 0
    log = ("^c1^Inning 1:^c0^^n^Birds batting. ^n^Runs: 2 Hits: 5 Walks: 0 Errors: 1 Pitches: 13^n^"
           f"Home Club batting. ^n^Runs: {runs} Hits: {hits} Walks: 0 Errors: 0 Pitches: 17^n^")
    for inning in range(2, innings + 1):
        log += (f"^c1^Inning {inning}:^c0^^n^Birds batting. ^n^Runs: 0 Hits: 0 Walks: 0 Errors: 0 Pitches: 9^n^"
                "Home Club batting. ^n^Runs: 0 Hits: 0 Walks: 0 Errors: 0 Pitches: 9^n^")
    players, clubs = (local, 0), (TEAM_ID, club)
    if local_away:
        home, away = away, home
        players, clubs = players[::-1], clubs[::-1]
    return (string("ARENA") + string(outcome) + string(game_uuid) + struct.pack("<III", 6, sub_mode, TEAM_ID)
            + string("") + struct.pack("<I16sIIIII6B", 3, bytes(16), 0, *players, *clubs,
                                      1, 0, 1, ai, complete, 0)
            + (struct.pack("<I", update_word) if update_word is not None else b"")
            + struct.pack("<II", innings, 0)
            + struct.pack("<70I", *home, *away) + b"\x1a" + bytes(26 * 4) + string(log))


def catalogue():
    slots = ([(pos, 7) for pos in range(1, 9)] + [(1, 7)] + [(6, 7)] * 4
             + [(0, 0)] * 5 + [(0, 1)] * 7 + [(0, 2)])
    cards = {}
    for club in range(2):
        for slot, (position, role) in enumerate(slots, 1):
            if club == 1 and position == 2:
                position = 5
            pid = 400 + 100 * club + slot
            item = DISC_ITEM_OFFSET + pid
            attrs = {key: str(value) for key, value in dict(
                id=item, roster_player_id=pid, position=position, role=role, rank=82 - club,
                rarity_id=2, team_id=club, team_name="Birds" if club else "Owls",
                first_name="Casey", last_name=f"Player {pid}", bat_hand=0, throw_hand=1,
                series="Live", display_secondary_positions="1B" if club and slot == 10 else "",
                attribute_names="PLR_ATTRIBUTES", player_attributes="82",
                appearance_names="HEIGHT", player_appearances="74", stat_names="ENERGY", player_stats="255",
            ).items()}
            cards[str(item)] = (attrs, club == 0)
    return cards


class CpuGameTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".cpu-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.path = self.folder / "player.json"
        self.addCleanup(self.folder.rmdir)
        self.addCleanup(remove_profile_copies, self.folder)
        self.addCleanup(self.path.unlink, missing_ok=True)
        self.log = []
        self.catalog = catalogue()
        self.open()

    def open(self):
        self.profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0,
                                    collection="all", catalog=self.catalog)
        self.session = LocalSession(None, 10200, profile=self.profile, log=self.log.append)

    def dispatch(self, route, *, blob=None, **params):
        data = self.session.service_reply(route, json.dumps(params), {} if blob is None else {"game_data": blob}, None)
        self.assertIsNotNone(data, route)
        doc = ET.fromstring(data)
        self.assertEqual(doc.findtext("status/id"), "0")
        return doc.find("response")

    def setup_game(self):
        self.dispatch("arena_team.create", name="Home Club")
        self.dispatch("arena_squad.swap_position", slot_from=0, slot_to=2)
        created = self.dispatch("game_player.create_game_and_join_server_cpu", **{"game[game_type]": "ARENA"})
        self.assertEqual(created.find("game").get("id"), "1")
        self.dispatch("arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=1)

    def test_selection_loading_and_fielding_follow_saved_squad(self):
        self.setup_game()
        level = self.dispatch("arena_team.view_cpu_teams").find("vscpu_value/skill_level")
        self.assertEqual([row.get("team_id") for row in level], ["0", "1"])
        resumed = self.dispatch("game_player.create_game_and_join_server_cpu")
        self.assertEqual(resumed.find("game").get("id"), "1")
        mine = self.dispatch("arena_team.view", player_id=ACCOUNT_ID).find("arena_players")
        self.assertEqual(mine.get("total"), "26")
        saved_bench = self.profile.data["squad"]["bench"]
        self.assertEqual(len(saved_bench), 5)
        self.assertIsNone(mine.find(f"arena_player[@item_id='{saved_bench[4][0]}']"))
        self.assertEqual(mine.get("stat_names"), "ENERGY")
        self.assertEqual(mine.find("arena_player[@rwdh_ord='0']").get("rwdh_pos"), "3")
        dh = mine.find("arena_player[@rwdh_pos='9']")
        self.assertIsNone(dh.get("rwodh_pos"))
        self.assertEqual(mine.find("arena_player[@pitching_role='1'][@pitching_position='0']").get("rwodh_ord"), "8")
        self.assertTrue(all(row.get("is_active") == "true" for row in mine))
        away = self.dispatch("arena_team.view_by_team", team_id=1).find("arena_players")
        self.assertEqual(away.get("total"), "26")
        self.assertEqual(away.find("arena_player[@rwdh_pos='2']").get("roster_player_id"), "510")
        loading = self.dispatch("arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=1)
        cards = loading.findall("cards/player")
        self.assertEqual(len(cards), 36)
        self.assertEqual([row.get("id") for row in cards[:18]],
                         [row.get("item_id") for row in mine if row.get("pitching_role") in ("0", "1")])
        self.assertEqual([row.get("id") for row in cards[18:]],
                         [row.get("item_id") for row in away if row.get("pitching_role") in ("0", "1")])
        self.dispatch("arena_squad.swap_player", type1="bench", type2="bench", slot_from=4, slot_to=3)
        active = self.dispatch("arena_team.view", player_id=ACCOUNT_ID).find("arena_players")
        self.assertEqual(active.get("total"), "26")
        self.assertIsNotNone(active.find(f"arena_player[@item_id='{saved_bench[4][0]}']"))
        self.assertEqual(list(self.dispatch("game_option.view")), [])
        self.assertIsNotNone(self.dispatch("mission.view_client").find("missions"))
        self.assertEqual(list(self.dispatch("player.set_player_settings", data="{}")), [])

    def add_two_way(self):
        item = str(DISC_ITEM_OFFSET + 981)
        alt = str(DISC_ITEM_OFFSET + 982)
        card = dict(self.catalog["1000414"][0], id=item, roster_player_id="981", last_name="Fixture",
                    display_position="SP", display_secondary_positions="LF,CF,RF", rank="72",
                    contact_left="56", contact_right="56", power_left="70", power_right="70",
                    speed="42", fielding_ability="28")
        self.catalog[item] = (card, False)
        self.catalog[alt] = (dict(card, id=alt), False)
        self.open()
        self.dispatch("arena_team.create", name="Home Club")
        return item, alt

    def test_two_way_dh_is_in_game_roster_and_loading_preview(self):
        item, _ = self.add_two_way()
        self.dispatch("arena_squad.assign_player", type="lineup", slot=8, item_mlb_player_id=item)
        self.dispatch("arena_squad.swap_position", slot_from=8, slot_to=1)
        self.open()

        self.dispatch("game_player.create_game_and_join_server_cpu")
        lineup = self.dispatch("arena_squad.view_lineup").find("arena_lineups")
        row = lineup.find(f"lineup/position[@id='{item}']")
        fields = ("position", "role", "new_position", "display_new_position", "order", "is_oop", "sec_positions")
        self.assertEqual([row.get(k) for k in fields], ["0", "0", "9", "DH", "2", "0", "6,7,8"])
        panel = self.dispatch("arena_home.panels").find(f"roster/position[@id='{item}']")
        self.assertEqual(panel.get("new_position"), "9")
        stats = lineup.find("stats")
        self.assertEqual([stats.get(k) for k in ("con", "pwr", "spd", "def", "pit")], ["4", "5", "3", "2", "82"])

        roster = self.dispatch("arena_team.view", player_id=ACCOUNT_ID).find("arena_players")
        games = roster.findall(f"arena_player[@roster_player_id='981']")
        self.assertEqual(len(games), 1)
        fields = ("position", "role", "display_position", "rwdh_pos", "lwdh_pos", "rwdh_ord", "lwdh_ord",
                  "pitching_role", "pitching_position", "rwodh_pos", "lwodh_pos", "rwodh_ord", "lwodh_ord")
        self.assertEqual([games[0].get(k) for k in fields],
                         ["0", "0", "SP", "9", "9", "1", "1", "0", "0", None, None, None, None])
        preview = self.dispatch("arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=1)
        self.assertEqual(preview.findall("cards/player")[1].get("id"), item)

    def test_two_way_picker_and_batting_slots(self):
        item, _ = self.add_two_way()
        prior = self.profile.path.read_bytes()
        for position, kind, eligible in ((9, 0, True), (6, 1, True), (7, 1, True), (8, 1, True),
                                         (8, 2, False), (5, 1, False), (5, 2, False), (0, 0, True)):
            with self.subTest(position=position, kind=kind):
                result = self.dispatch("arena_squad.filter_inventory", filt_pos=position, filt_type=kind, per_page=100)
                self.assertEqual(result.find(f"arena_cards/arena_card[@id='{item}']") is not None, eligible)
        for candidate, slot in (("1000514", 8), (item, 4)):
            with self.assertRaises(DDRequestError):
                self.dispatch("arena_squad.assign_player", type="lineup", slot=slot, item_mlb_player_id=candidate)
            self.assertEqual(self.profile.path.read_bytes(), prior)
        field = self.dispatch("arena_squad.assign_player", type="lineup", slot=6, item_mlb_player_id=item)
        row = field.find(f"arena_lineups/lineup/position[@id='{item}']")
        self.assertEqual((row.get("new_position"), row.get("display_new_position"), row.get("is_oop")), ("7", "CF", "0"))
        roster = self.dispatch("arena_team.view", player_id=ACCOUNT_ID)
        player = roster.find(f"arena_players/arena_player[@item_id='{item}']")
        self.assertEqual([player.get(k) for k in ("rwdh_pos", "lwdh_pos", "rwodh_pos", "lwodh_pos")], ["7"] * 4)

    def test_two_way_bench_and_rotation_stats_and_duplicate_player(self):
        item, alt = self.add_two_way()
        bat = self.profile.data["squad"]["bench"][0][0]
        bench = self.dispatch("arena_squad.assign_player", type="bench", slot=0, item_mlb_player_id=item)
        self.assertIsNotNone(bench.find(f"arena_lineups/bench/position[@id='{item}']"))
        self.assertEqual(bench.find("arena_lineups/stats").get("con"), "4")
        # Move the same player out of the bench before using him in the rotation.
        self.dispatch("arena_squad.assign_player", type="bench", slot=0, item_mlb_player_id=bat)
        rotation = self.dispatch("arena_squad.assign_player", type="starters", slot=0, item_mlb_player_id=item)
        stats = rotation.find("arena_lineups/stats")
        self.assertEqual((stats.get("con"), stats.get("pit")), ("0", "81"))
        before = self.profile.path.read_bytes()
        with self.assertRaises(DDRequestError):
            self.dispatch("arena_squad.assign_player", type="lineup", slot=8, item_mlb_player_id=alt)
        self.assertEqual(self.profile.path.read_bytes(), before)

    def test_duplicate_two_way_is_rejected_on_load_and_averaged_only_at_dh(self):
        item, alt = self.add_two_way()
        self.dispatch("arena_squad.assign_player", type="lineup", slot=8, item_mlb_player_id=item)
        groups = {group: list(self.profile.lineup_cards(group)) for group in GROUP_SIZES}
        stats = lineup_element(groups, "Fixture", True).find("stats").attrib
        duplicate = dict(self.catalog[alt][0], rank="99", contact_left="99", power_left="99")
        for group in ("starters", "relief"):
            with self.subTest(group=group):
                duplicates = dict(groups, **{group: [*groups[group], (duplicate, 0, len(groups[group]) + 1)]})
                self.assertEqual(lineup_element(duplicates, "Fixture", True).find("stats").attrib, stats)
        state = json.loads(self.path.read_text(encoding="utf-8"))
        state["squad"]["starters"][0][0] = alt
        self.path.write_text(json.dumps(state), encoding="utf-8")
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ValueError, "duplicate player"):
            self.open()
        self.assertEqual(self.path.read_bytes(), before)

    def test_saved_converted_reliever_is_replaced_with_owned_unused_pitcher(self):
        self.dispatch("arena_team.create", name="Home Club")
        item = self.profile.data["squad"]["relief"][0][0]
        before = json.loads(self.path.read_text(encoding="utf-8"))
        card, starter = self.catalog[item]
        self.catalog[item] = (dict(card, position="3", role="7", display_position="2B"), starter)
        self.open()
        after = self.profile.data
        replacement = after["squad"]["relief"][0][0]
        self.assertNotEqual(replacement, item)
        self.assertIn(replacement, before["inventory"])
        self.assertEqual(after["inventory"], before["inventory"])
        self.assertEqual(after["squad"]["relief"][1:], before["squad"]["relief"][1:])
        for group in ("lineup", "bench", "starters"):
            self.assertEqual(after["squad"][group], before["squad"][group])
        new = self.catalog[replacement][0]
        self.assertEqual(new["position"], "0")
        self.assertIn(new["role"], ("1", "2"))
        self.open()
        self.assertEqual(self.profile.data, after)

    def test_finished_game_rewards_once_across_requests_and_restart(self):
        self.setup_game()
        game_uuid = str(uuid.uuid4())
        game = game_data(game_uuid)
        result = decode_result(game)
        self.assertEqual(result["players"], {"home": ACCOUNT_ID, "away": 0})
        self.assertEqual(result["totals"]["home"], {"hits": 9, "runs": 4, "errors": 1})
        self.dispatch("mlb_game.create", blob=game)
        self.open()
        self.dispatch("mlb_game.create", blob=game)
        self.dispatch("mlb_game.create", blob=game_data(game_uuid.upper(), runs=6))
        currency = self.dispatch("universal_profile.update_currency").find("wallet")
        self.assertEqual(currency.get("currency"), str(1000 + STUBS_PER_GAME))
        xp = self.dispatch("universal_profile.update").find("universal_profile")
        self.assertEqual(xp.get("xp"), str(XP_PER_GAME))
        for _ in range(2):
            post = self.dispatch("mlb_game.view_post_game").find("post_game")
            self.assertEqual((post.get("stubs_earned"), post.get("xp_earned")), (str(STUBS_PER_GAME), str(XP_PER_GAME)))
        summary = self.dispatch("arena_game.summary", uuid=game_uuid).find("arena_game_summary")
        self.assertEqual((summary.get("winning_team"), summary.get("wins")), ("Home Club", "1"))
        self.assertEqual(summary.find("game").get("home_runs_1"), "4")
        self.assertEqual(summary.find("away_team").get("name"), "Birds")
        self.assertEqual(len(self.dispatch("mlb_game.view").findall("games/game")), 1)
        self.assertIn("Batting".lower(), self.dispatch("mlb_game.view_details", id=1).find("game").get("game_log"))
        self.assertTrue(any("finished=1 replay=0 stubs=200 xp=500" in line for line in self.log))
        self.assertEqual(sum("replay=1 stubs=0 xp=0" in line for line in self.log), 2)
        self.assertEqual(self.dispatch("game_player.create_game_and_join_server_cpu").find("game").get("id"), "2")
        self.assertEqual(self.dispatch("mlb_game.view_post_game").find("post_game").get("xp_earned"), "0")
        self.dispatch("arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=1)
        self.dispatch("mlb_game.create", blob=game_data(str(uuid.uuid4()), runs=1))
        self.assertEqual(self.profile.wallet["stubs"], 1000 + 2 * STUBS_PER_GAME)
        self.assertEqual(self.profile.data["cpu"]["xp"], 2 * XP_PER_GAME)
        self.assertEqual((self.profile.data["cpu"]["wins"], self.profile.data["cpu"]["losses"]), (1, 1))
        first = self.dispatch("arena_game.summary", uuid=game_uuid).find("arena_game_summary")
        self.assertEqual((first.get("wins"), first.get("losses")), ("1", "0"))

    def test_no_dh_uses_all_five_reserves_and_the_away_preview_range(self):
        self.setup_game()
        state = json.loads(self.path.read_text(encoding="utf-8"))
        state["squad"]["lineup"] = [entry for entry in state["squad"]["lineup"] if entry[1] != 9]
        self.profile.save(state)
        self.open()

        team = self.dispatch("arena_team.view", player_id=ACCOUNT_ID)
        mine = team.find("arena_players")
        self.assertEqual(team.find("arena_team").get("has_dh"), "0")
        self.assertEqual(mine.get("total"), "26")
        for item, _ in state["squad"]["bench"]:
            self.assertIsNotNone(mine.find(f"arena_player[@item_id='{item}']"))
        self.assertIsNone(mine.find("arena_player[@rwdh_pos='9']"))
        self.assertEqual(mine.find("arena_player[@rwodh_ord='8']").get("rwodh_pos"), "0")
        cards = self.dispatch("arena_squad.get_loading_screen", home_team_id=1,
                              away_team_id=TEAM_ID).findall("cards/player")
        self.assertEqual(len(cards), 36)
        self.assertEqual([row.get("id") for row in cards[18:]],
                         [row.get("item_id") for row in mine if row.get("pitching_role") in ("0", "1")])

    def test_cpu_innings_override_supplies_all_required_arena_options(self):
        self.assertEqual(list(self.dispatch("game_option.view", game_type="ARENA")), [])
        for innings in (1, 3):
            with self.subTest(innings=innings):
                self.session = LocalSession(None, 10200, profile=self.profile, log=self.log.append, innings=innings)
                options = self.dispatch("game_option.view", game_type="ARENA").find("game_options")
                self.assertEqual(options.attrib, dict(
                    innings=str(innings), hitting_difficulty="Rookie", pitching_difficulty="Rookie",
                    guess_pitch="Off", quick_counts="Off", strike_zone="On", hot_zones="Off", balks="Off",
                    umpire_accuracy="Perfect", umpire_close_plays="Perfect", ejections="Off", injuries="Off",
                    presentation_mode="Broadcast",
                ))
                self.assertEqual(list(self.dispatch("game_option.view", game_type="EXHIBITION")), [])
                self.assertIn(f"[show20] cpu_game_options game_type=ARENA innings={innings}", self.log)

    def test_short_completed_games_settle_once_after_profile_reload(self):
        self.setup_game()
        for innings in (1, 3):
            with self.subTest(innings=innings):
                self.session = LocalSession(None, 10200, profile=self.profile, log=self.log.append, innings=innings)
                self.assertEqual(self.dispatch("game_option.view", game_type="ARENA").find("game_options")
                                 .get("innings"), str(innings))
                self.dispatch("game_player.create_game_and_join_server_cpu")
                self.dispatch("arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=1)
                stubs = self.profile.wallet["stubs"]
                xp = self.profile.data["cpu"].get("xp", 0)
                game_id = uuid.uuid4()
                payload = game_data(str(game_id), innings=innings)
                self.dispatch("mlb_game.create", blob=payload)
                self.open()
                self.dispatch("mlb_game.create", blob=payload)
                saved = self.profile.data["cpu"]["games"][game_id.hex]
                self.assertEqual((saved["innings"], saved["finished"]), (innings, True))
                self.assertEqual(self.profile.wallet["stubs"], stubs + STUBS_PER_GAME)
                self.assertEqual(self.profile.data["cpu"]["xp"], xp + XP_PER_GAME)
                self.assertTrue(any(f"innings={innings} complete=1" in line for line in self.log if game_id.hex in line))
                self.assertTrue(any("finished=1 replay=0 stubs=200 xp=500" in line
                                    for line in self.log if game_id.hex in line))
                self.assertTrue(any("replay=1 stubs=0 xp=0" in line for line in self.log if game_id.hex in line))

    def test_stock_uniform_and_custom_retry_keep_the_same_team_and_roster(self):
        self.setup_game()
        self.dispatch("arena_team.update_uniform", uniform_cap_home="1,2,3,")
        home = self.dispatch("arena_team.view", player_id=ACCOUNT_ID)
        self.assertEqual(home.find("arena_team").get("id"), str(TEAM_ID))
        self.assertEqual(home.find("arena_team").get("stock_uniform"), "1")
        self.assertEqual(self.dispatch("arena_team.view_by_team", team_id=1)
                         .find("arena_team").get("stock_uniform"), None)
        for side, sides, ordinal in (
            ("home", {"home_team_id": TEAM_ID, "away_team_id": 1}, "0"),
            ("away", {"home_team_id": 1, "away_team_id": TEAM_ID}, "8"),
        ):
            loading = self.dispatch("arena_squad.get_loading_screen", **sides)
            self.assertEqual(loading.find(f"uniforms/{side}").attrib, {"stock_uniform": "1", "ordinal": ordinal})
            self.assertEqual(len(loading.findall("cards/player")), 36)

        self.session = LocalSession(None, 10200, profile=self.profile, log=self.log.append, uniform="custom")
        team = self.dispatch("arena_team.view", player_id=ACCOUNT_ID)
        self.assertNotIn("stock_uniform", team.find("arena_team").attrib)
        self.assertEqual(team.find("arena_team").get("uniform_cap_home"), "1,2,3,")
        self.assertEqual([row.get("id") for row in team.find("arena_players")],
                         [row.get("id") for row in home.find("arena_players")])
        loading = self.dispatch("arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=1)
        self.assertEqual(loading.find("uniforms/home").attrib, {})

    def test_quit_summary_supplies_every_dd_screen_and_reader_field(self):
        self.setup_game()
        self.dispatch("arena_team.edit_team", name="None", location="Hunter", abbreviation="HUN")
        uuid_ = str(uuid.uuid4())
        stamp = datetime.datetime(2026, 11, 25, 12).timestamp()
        with patch("cpu.time.time", return_value=stamp):
            self.dispatch("mlb_game.create", blob=game_data(uuid_, outcome="QUIT", complete=0))
        result = self.dispatch("arena_game.summary", uuid=uuid_).find("arena_game_summary")
        root_fields = (
            "winning_team", "game_type", "created_at", "display_index", "is_ai_game", "is_winning_team",
            "wins", "losses", "cum_wins", "tickets_earned", "s_____99z7rvf5xb__", "s_____99z94war_a_9",
            "s_____9z99alst9_z9", *(f"reward{i}" for i in range(1, 6)), *(f"cum_reward{i}" for i in range(1, 5)),
            *(f"{side}_primary_{color}" for side in ("home", "away", "win", "lose")
              for color in ("hue", "saturation", "brightness")),
        )
        self.assertTrue(set(root_fields) <= result.attrib.keys(), set(root_fields) - result.attrib.keys())
        self.assertEqual(result.get("created_at"), "2026-11-25")
        self.assertEqual(result.get("winning_team"), "Birds")
        self.assertEqual((result.get("wins"), result.get("losses"), result.get("stubs_earned"), result.get("xp_earned")),
                         ("0", "0", "0", "0"))
        fields = {"id", "name", "location", "owner_id", "owner_name", "rating_init", "rating_change", "rating_end"}
        for side in ("home", "away"):
            team = result.find(f"{side}_team")
            self.assertTrue(fields <= team.attrib.keys(), fields - team.attrib.keys())
            self.assertEqual([team.get(k) for k in ("rating_init", "rating_change", "rating_end")], ["0"] * 3)
        self.assertEqual((result.find("home_team").get("name"), result.find("home_team").get("id")), ("Hunter", "1"))
        game = result.find("game")
        game_fields = {"innings", "s_____99z9vvcviz_3", *(f"inning_{i}" for i in range(1, 10))}
        for side in ("home", "away"):
            game_fields.update(f"{side}_{key}" for key in ("name", "full_id", "player_id", "hits", "runs", "errors"))
            game_fields.update(f"{side}_runs_{i}" for i in range(1, 10))
        self.assertTrue(game_fields <= game.attrib.keys(), game_fields - game.attrib.keys())
        self.assertEqual(game.get("s_____99z9vvcviz_3"), "Quit by local player")
        self.assertEqual(game.get("home_name"), "Hunter")
        self.assertEqual(self.profile.data["cpu"]["games"][uuid.UUID(uuid_).hex]["teams"]["home"]["id"], TEAM_ID)

    def test_quits_and_bad_reports_do_not_award(self):
        self.setup_game()
        before = self.path.read_bytes()
        game_uuid = str(uuid.uuid4())
        for blob in (b"malformed", game_data(game_uuid, ai=0), game_data(game_uuid, local=42)):
            with self.assertRaises(DDRequestError):
                self.dispatch("mlb_game.create", blob=blob)
            self.assertEqual(self.path.read_bytes(), before)
        self.dispatch("mlb_game.create", blob=game_data(game_uuid, outcome="QUIT", complete=0))
        self.assertEqual(self.profile.wallet["stubs"], 1000)
        self.assertEqual(self.profile.data["cpu"]["xp"], 0)
        self.assertEqual(self.dispatch("mlb_game.view_post_game2").find("post_game").get("stubs_earned"), "0")
        self.assertEqual(self.dispatch("game_player.create_game_and_join_server_cpu").find("game").get("id"), "2")
