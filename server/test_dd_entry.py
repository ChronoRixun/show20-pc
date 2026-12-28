import json
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from cards import GROUP_SIZES
from dd import DDRequestError, LocalProfile, load_catalog
from server import LocalSession
from test_profile_save import remove_profile_copies



def installed_catalogue(test, name):
    """A catalogue built from the player's own game files; a fresh checkout has none, so skip."""
    path = Path(__file__).with_name(name)
    if not path.is_file():
        test.skipTest(f"{name} has not been built from the game files")
    return load_catalog(path)

class DDEntryTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".dd-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.addCleanup(self.folder.rmdir)
        self.addCleanup(remove_profile_copies, self.folder)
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

    def test_onramp_step_counts_the_tutorial_tasks_sent(self):
        # With onramp_step 0 the game takes the tutorial's way again later (Shows 21-26: Open Packs after a game
        # froze or threw the player out). The right value is the number of tutorial tasks this server reports.
        p = self.open_profile()
        self.reply(p, "arena_team.create")
        tasks = self.reply(p, "arena_tutorial.get_user_progress").findall("dd_tutorial_tasks/task")
        self.assertGreater(len(tasks), 0)
        self.assertTrue(all(task.get("complete") == "1" for task in tasks))
        team = self.reply(p, "arena_team.view").find("arena_team")
        self.assertEqual(team.get("onramp_step"), str(len(tasks)))
        self.assertEqual(team.get("onramp_done"), "1")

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

    def squad_catalogue(self):
        roles = [(pos, 7) for pos in range(1, 9)] + [(1, 7)] * 5 + [(0, 0)] * 5 + [(0, 1)] * 7 + [(0, 2)]
        roles += [(1, 7), (1, 7), (8, 7)]
        rows = [
            {"id": i, "starter": i <= 26, "roster_player_id": i + 400, "position": pos, "role": role,
             "display_position": "C" if pos == 1 else "SP" if role == 0 else "",
             "team_id": 1, "team_name": "Birds", "collection_texture": "COLLECT_BIRDS",
             "rank": 100 - i, "rarity_id": 3, "series": "Live", "series_id": 1337, "first_name": "Casey",
             "last_name": f"Player {i}", "actionshot_handle": "CATCHER_CASEY",
             "has_actionshot": "true", "bat_hand": 1, "throw_hand": 0,
             "appearance_names": "PACKED_U32", "player_appearances": ",".join(["12345"] * 60),
             "_source": {"base": "fixture"}}
            for i, (pos, role) in enumerate(roles, 1)
        ]
        rows[-1].update(series="Finest", series_id=10018, roster_player_id=408)
        path = self.folder / "phase2.json"
        path.write_text(json.dumps(rows), encoding="utf-8")
        return load_catalog(path)

    def test_existing_team_gets_cards_lineup_and_panels(self):
        self.reply(self.open_profile(), "arena_team.create", {"name": "Local Club"})
        catalog = self.squad_catalogue()
        profile = self.open_profile(catalog=catalog)
        self.assertEqual(len(self.reply(profile, "inventory.view").findall("items/item")), 29)
        lineup = self.reply(profile, "arena_squad.view_lineup").find("arena_lineups")
        self.assertEqual({group: len(lineup.findall(f"{group}/position")) for group in GROUP_SIZES},
                         dict(GROUP_SIZES, bench=5))
        self.assertEqual(len({row.get("roster_player_id") for row in lineup.findall("./*/position")}), 27)
        self.assertGreater(int(lineup.find("stats").get("ovr")), 0)
        catcher = lineup.find("lineup/position[@new_position='1']")
        self.assertEqual((catcher.get("id"), catcher.get("bat_hand")), ("1", "L"))
        detail = self.reply(profile, "inventory.view_item", {"item_id": 1}).find("player")
        self.assertEqual((detail.get("roster_player_id"), detail.get("bat_hand")), ("401", "1"))
        self.assertEqual(len(detail.get("player_appearances").split(",")), 60)
        self.assertNotIn("_source", detail.attrib)
        self.assertEqual(lineup.get("has_dh"), "1")
        dh = lineup.find("lineup/position[@new_position='9']")
        self.assertEqual(dh.get("display_new_position"), "DH")
        self.assertEqual(len(self.reply(profile, "arena_home.panels").findall("roster/position")), 10)
        self.assertEqual(len(self.reply(profile, "arena_squad.get_filter").find("search_filters")), 0)

    def test_squad_search_paging_and_edits_survive_restart(self):
        catalog = self.squad_catalogue()
        catalog["32"] = (dict(catalog["28"][0], id="32", roster_player_id="432", rank="50"), False)
        profile = self.open_profile(catalog=catalog)
        self.reply(profile, "arena_team.create")
        query = {"filt_pos": 1, "page": 1, "per_page": 1}
        candidates = self.reply(profile, "arena_squad.filter_inventory", query)
        self.assertEqual(candidates.find("page_stats").attrib["cur_page"], "2")
        self.assertEqual(candidates.find("arena_cards/arena_card").attrib["id"], "32")
        self.reply(profile, "arena_squad.assign_player", {"type": "lineup", "slot": 0, "item_mlb_player_id": 28})
        self.reply(profile, "arena_squad.swap_position", {"slot_from": 0, "slot_to": 2})
        self.reply(profile, "arena_squad.swap_player", {"type1": "lineup", "slot_from": 2, "type2": "bench", "slot_to": 0})
        profile = self.open_profile(catalog=catalog)
        lineup = self.reply(profile, "arena_squad.view_lineup").find("arena_lineups")
        self.assertEqual(lineup.find("lineup/position[@new_position='1']").get("id"), "9")
        self.assertEqual(lineup.find("bench/position").get("id"), "28")
        self.assertEqual(lineup.findall("lineup/position")[2].get("new_position"), "1")
        before = profile.path.read_bytes()
        with self.assertRaises(DDRequestError):
            self.reply(profile, "arena_squad.assign_player", {"type": "starters", "slot": 0, "item_mlb_player_id": 28})
        self.assertEqual(profile.path.read_bytes(), before)
        alternates = self.reply(profile, "arena_squad.filter_inventory", {"filt_pos": 8})
        self.assertIsNotNone(alternates.find("arena_cards/arena_card[@id='29']"))
        self.reply(profile, "arena_squad.assign_player", {"type": "lineup", "slot": 7, "item_mlb_player_id": 29})
        self.assertEqual(self.open_profile(catalog=catalog).data["squad"]["lineup"][7], ["29", 8])

    def test_fresh_grant_and_collections(self):
        profile = self.open_profile(collection="fresh", catalog=self.squad_catalogue())
        self.assertEqual(profile.data["inventory"], {})
        self.reply(profile, "arena_team.create")
        self.assertEqual(len(profile.data["inventory"]), 27)
        groups = self.reply(profile, "collection.view_groups")
        self.assertEqual(groups.find("collection_groups/collection_group").get("id"), "1")
        clubs = self.reply(profile, "collection.view_collections", {"collection_group_id": 1})
        self.assertEqual(clubs.find("collections/collection").get("texture_name"), "COLLECT_BIRDS")
        club = self.reply(profile, "collection.view", {"collection_id": 102}).find("collection")
        self.assertEqual(club.find("items/item[@id='28']").get("quantity"), "0")
        self.assertEqual(club.find("rewards").get("progress_max"), "28")
        self.assertEqual(len(self.reply(profile, "inventory.view_collection").findall("items/item")), 27)
        view = self.reply(profile, "inventory.view_collection", {"filter_series": "Finest"})
        self.assertEqual(view.find("items").get("items_collected"), "0")
        self.assertEqual(view.find("items").get("items_total"), "1")
        self.assertEqual(view.find("dynamic_filters/filter_series").get("default_value"), "Finest")

    def test_empty_tickers_news_and_main_menu_images(self):
        profile = self.open_profile()
        self.assertIsNotNone(self.reply(profile, "live_games.tickers").find("games"))
        self.assertIsNotNone(self.reply(profile, "announcement.list_main_menu_images").find("images"))
        self.assertEqual(list(self.reply(profile, "high_priority_news_updates.view")), [])

    def test_community_rank_returns_empty_tables(self):
        response = self.reply(self.open_profile(), "leaderboard.get_mlb_player_stats", {"item_ids": "1"})
        self.assertEqual([child.tag for child in response], ["stat_names", "players"])
        self.assertEqual(list(response.find("stat_names")), [])
        self.assertEqual(list(response.find("players")), [])

    def test_collection_progress_deduplicates_live_and_emits_hands(self):
        catalog = self.squad_catalogue()
        catalog["30"] = (dict(catalog["1"][0], id="30", rank="99"), False)
        profile = self.open_profile(catalog=catalog)
        clubs = self.reply(profile, "collection.view_collections", {"collection_group_id": 1})
        tile = clubs.find("collections/collection")
        self.assertEqual((tile.get("is_complete"), tile.get("progress_current"), tile.get("progress_max")),
                         ("false", "0", "28"))
        self.assertEqual(tile.get("owned_current"), "28")
        club = self.reply(profile, "collection.view", {"collection_id": 102}).find("collection")
        self.assertEqual(len(club.findall("items/item")), 28)
        self.assertIsNone(club.find("items/item[@id='30']"))
        self.assertEqual(club.find("rewards").attrib,
                         {"progress_current": "0", "progress_max": "28", "owned_current": "28"})
        card = club.find("items/item[@id='1']")
        self.assertEqual((card.get("quantity"), card.get("collection_index")), ("1", "0"))
        self.assertEqual((card.get("bat_hand"), card.get("throw_hand")), ("L", "R"))
        self.assertEqual((card.get("has_actionshot"), card.get("actionshot_handle")), ("true", "CATCHER_CASEY"))
        detail = self.reply(profile, "inventory.view_item", {"item_id": 1}).find("player")
        self.assertEqual((detail.get("quantity"), detail.get("bat_hand"), detail.get("throw_hand")), ("1", "1", "0"))

    def test_live_series_collection_ladder_locks_and_pays_once(self):
        catalog = installed_catalogue(self, "catalogue-local.json")
        profile = self.open_profile(catalog=catalog)
        entries = self.reply(profile, "collection.view_collections").findall("collections/collection")
        self.assertEqual([int(row.get("id")) for row in entries], list(range(101, 140)))
        self.assertEqual([row.get("texture_name") for row in entries[30:]],
                         ["COLLECT_ALEAST", "COLLECT_ALCENTRAL", "COLLECT_ALWEST", "COLLECT_NLEAST",
                          "COLLECT_NLCENTRAL", "COLLECT_NLWEST", "COLLECT_AL", "COLLECT_NL", "COLLECT_MLB"])
        self.assertEqual(entries[30].get("name"), "AL East")
        self.assertTrue(all(row.get("texture_name").startswith("COLLECT_") and
                            row.get("texture_name") != "COLLECT_LIVESERIES" for row in entries[:30]))

        def detail(cid):
            return self.reply(profile, "collection.view", {"collection_id": cid}).find("collection")

        def claim(cid, selection):
            return self.reply(profile, "collection.advance", {"collection_id": cid, "item_ids": selection}).find(
                "collection")

        mantle = detail(139)
        self.assertEqual([row.get("quantity") for row in mantle.findall("items/item")], ["0", "0"])
        with self.assertRaises(DDRequestError):
            claim(139, mantle.find("items/item").get("id"))

        orioles = detail(101)
        cards = [row.get("id") for row in orioles.findall("items/item")]
        self.assertIn("Local catalogue membership", orioles.get("description"))
        self.assertEqual(len(cards), 27)
        claim(101, cards[0])
        self.assertEqual(detail(101).find("rewards").get("progress_current"), "1")
        snapshot = profile.path.read_bytes()
        with patch.object(profile, "save", side_effect=OSError("test write failure")):
            with self.assertRaisesRegex(OSError, "test write failure"):
                claim(101, ",".join(cards[1:]))
        self.assertEqual(profile.path.read_bytes(), snapshot)
        self.assertEqual(profile.data["inventory"]["1014236"], 1)

        for cid in range(101, 140):
            prior = detail(cid)
            selection = ",".join(row.get("id") for row in prior.findall("items/item"))
            reward = prior.find("rewards/reward/item").get("id")
            quantity = profile.data["inventory"][reward]
            collected = claim(cid, selection)
            self.assertEqual((collected.get("is_complete"), collected.get("gained_item_ids")), ("true", reward))
            self.assertTrue(all(row.get("collection_index") == "1" for row in collected.findall("items/item")))
            self.assertEqual(profile.data["inventory"][reward], quantity + 1)
            self.assertEqual(claim(cid, selection).get("gained_item_ids"), "")
            self.assertEqual(profile.data["inventory"][reward], quantity + 1)
        profile = self.open_profile(catalog=catalog)
        self.assertEqual(len([row for row in profile.data["collections"].values() if row.get("receipt")]), 39)
        self.assertEqual(detail(139).find("rewards/reward/item").get("name"), "Mickey Mantle")
        self.assertEqual(claim(139, "1017148,1017302").get("gained_item_ids"), "")
        self.assertEqual(profile.data["inventory"]["259886942"], 2)

    def test_no_dh_squad_keeps_its_five_bench_players(self):
        catalog = self.squad_catalogue()
        profile = self.open_profile(catalog=catalog)
        self.reply(profile, "arena_team.create")
        state = json.loads(profile.path.read_text(encoding="utf-8"))
        old_lineup = [[str(i), i] for i in (3, 2, 1, 4, 5, 6, 7, 8)]
        old_bench = [[str(i), 1] for i in range(9, 14)]
        state["squad"].update(lineup=old_lineup, bench=old_bench)
        profile.path.write_text(json.dumps(state), encoding="utf-8")

        migrated = self.open_profile(catalog=catalog)
        self.assertEqual(migrated.data["squad"]["lineup"], old_lineup)
        self.assertEqual(migrated.data["squad"]["bench"], old_bench)
        self.assertEqual(migrated.data["squad"]["starters"], state["squad"]["starters"])
        self.assertEqual(migrated.data["squad"]["relief"], state["squad"]["relief"])
        self.assertEqual(migrated.data["inventory"], state["inventory"])
        self.assertEqual(self.open_profile(catalog=catalog).data, migrated.data)
        lineup = self.reply(migrated, "arena_squad.view_lineup").find("arena_lineups")
        self.assertEqual(lineup.get("has_dh"), "0")
        team = self.reply(migrated, "arena_team.view")
        self.assertEqual(team.find("arena_team").get("has_dh"), "0")
        self.assertEqual(team.find("arena_players").get("total"), "26")
        self.assertEqual(len(self.reply(migrated, "arena_home.panels").findall("roster/position")), 9)

    def test_existing_dh_squad_migrates_and_edits_fifth_bench_slot(self):
        catalog = self.squad_catalogue()
        profile = self.open_profile(catalog=catalog)
        self.reply(profile, "arena_team.create")
        state = json.loads(profile.path.read_text(encoding="utf-8"))
        saved = state["squad"]
        saved["bench"] = saved["bench"][:4]
        saved["lineup"] = saved["lineup"][2:] + saved["lineup"][:2]
        profile.path.write_text(json.dumps(state), encoding="utf-8")

        migrated = self.open_profile(catalog=catalog)
        patched = migrated.data["squad"]
        self.assertEqual(patched["lineup"], saved["lineup"])
        self.assertEqual(patched["bench"][:4], saved["bench"])
        lineup = self.reply(migrated, "arena_squad.view_lineup").find("arena_lineups")
        bench = lineup.findall("bench/position")
        self.assertEqual(len(bench), 5)
        self.assertEqual(bench[4].get("display_order"), "5")
        self.reply(migrated, "arena_squad.assign_player", {"type": "bench", "slot": 4, "item_mlb_player_id": 28})
        self.assertEqual(self.open_profile(catalog=catalog).data["squad"]["bench"][4], ["28", 1])
        self.reply(migrated, "arena_squad.swap_player", {"type1": "bench", "type2": "bench", "slot_from": 4, "slot_to": 3})
        self.assertEqual(self.open_profile(catalog=catalog).data["squad"]["bench"][3], ["28", 1])

    def test_historical_roster_id_uses_only_resolvable_card_team(self):
        catalog = self.squad_catalogue()
        catalog["30"] = (dict(catalog["1"][0], id="30", team_id="33", card_team_id="11",
                              card_team_name="Athletics"), False)
        catalog["31"] = (dict(catalog["1"][0], id="31", team_id="511"), False)
        profile = self.open_profile(catalog=catalog)
        mapped = self.reply(profile, "inventory.view_item", {"item_id": 30}).find("player")
        self.assertEqual((mapped.get("team_id"), mapped.get("team_name")), ("11", "Athletics"))
        unknown = self.reply(profile, "inventory.view_item", {"item_id": 31}).find("player")
        self.assertEqual((unknown.get("team_id"), unknown.get("team_name")), ("-1", ""))
        self.assertEqual(profile.catalog["30"][0]["team_id"], "33")
