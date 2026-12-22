import hashlib
import io
import json
import random
import tempfile
import unittest
import uuid
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from dd import DDRequestError, LocalProfile, TEAM_ID
from protocol import ACCOUNT_ID
from server import LocalSession, envelope, main
from test_cpu import catalogue, game_data
from test_profile_save import remove_profile_copies


ROOT = Path(__file__).resolve().parent
BASELINE = ROOT / "disabled-replies.json"


def exercise(path, **options):
    cards = catalogue()
    for index, (card, _) in enumerate(cards.values()):
        card["rarity_id"] = str(index % 5)
    profile = LocalProfile(path, starting_stubs=1000, starting_tickets=0, collection="all", catalog=cards)
    session = LocalSession(None, 10200, profile=profile, innings=3, log=lambda _: None, **options)
    replies = {}

    def req(route, *, key=None, blob=None, **params):
        try:
            reply = session.service_reply(route, json.dumps(params), {"game_data": blob} if blob else {}, None)
        except DDRequestError as error:
            reply = envelope(status=1, message=str(error))
        wire = None if reply is None else reply.encode("utf-8")
        replies[key or route] = None if wire is None else [len(wire), hashlib.sha256(wire).hexdigest()]
        return reply

    req("arena_team.create", name="Gate Fixture")
    req("arena_team.check_arena_state")
    req("arena_home.panels")
    req("player.hotbar_lookup_for_challenge", usernames="Fixture")
    req("arena_events.view")
    req("arena_squad.view_lineup")
    req("inventory.view_collection")
    req("show_shop_product.view", filter="PACKS")
    req("show_shop_product.view", key="paid Shelf", filter="STUBS")
    req("inventory.view_packs", key="unopened before buy")
    oid = min(profile.data["shop"]["offers"], key=int)
    fixed = uuid.UUID("de13ac02-df47-44da-8c21-bf2e069e9270")
    with patch("shop.uuid.uuid4", return_value=fixed), patch("shop.RANDOM", random.Random(9720)):
        req("show_shop_product.buy", product_id=oid, quantity=1)
        req("show_shop_product.purchase_complete", purchase_uuid=str(fixed))
        req("inventory.view_packs", key="unopened after buy")
        req("arena_tutorial.inventory.view_packs", key="first entry after buy")
        req("inventory.check_pending_items")
        req("inventory.open_pack", item_id=1_700_000_001)
    req("universal_profile.update_currency")
    req("program.list", program_group_id=10000)
    req("program.list", key="Player programs", program_group_id=10005)
    req("program.list", key="Monthly programs", program_group_id=10006)
    req("program.view", key="XP reward path", program_id=10029)
    req("program.view", key="First Inning", program_id=10101)
    req("mission.view_slots")
    req("singles_mission.get_checksum")
    req("singles_mission.get_groups_list")
    req("singles_mission.view_groups", group_ids="61000")
    req("singles_mission.view_sets", group_ids="61000")
    req("singles_mission.view_missions", set_ids="61010")
    req("singles_mission.view_situations")
    req("singles_mission.view_missions_by_ids", moment_ids="61011")
    req("singles_mission.view_teams", team_ids="61111")
    req("singles_mission.score_post", mission_id="61011", game_id="0", winning_criteria_achieved="-1",
        losing_criteria_achieved="", data={"winning_totals": [{"id": -1, "value": 1, "success": 1}],
                                           "losing_totals": [{"id": -1, "value": 0, "success": 0}]})
    req("singles_mission.view_progress", mission_ids="61011")
    req("arena_team.view", player_id=ACCOUNT_ID)
    req("arena_team.view_by_team", team_id=1)
    req("game_player.create_game_and_join_server_cpu")
    req("game_option.view", key="CPU options", game_type="ARENA")
    req("game_option.view", key="Conquest options disabled", game_type="ARENACONQ")
    req("arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=1)
    with patch("cpu.time.time", return_value=1795650000):
        req("mlb_game.create", blob=game_data(str(fixed), innings=3))
    req("arena_game.summary", uuid=str(fixed))
    req("mlb_game.view_post_game")
    req("universal_profile.update")
    req("arena_quests.view_challenges")
    req("mission.view_groups", mission_group_category="exchange")
    req("mission.view_group", mission_group_id="63000")
    req("mission.view_exchange", mission_id="630101", page=1)
    req("mission.view_exchange", key="Exchange disabled next page", mission_id="630101", page=2)
    req("mission.advance", mission_id="630101", item_ids="1000401", item_qtys="3")
    req("raids.enter", player_id=ACCOUNT_ID)
    req("raids.get_progress", team_id="00000000-0000-0000-0000-000000000000")
    req("raids.join_team", team_id="00000000-0000-0000-0000-000000000000")
    req("raids.create_team", raid_id=64001)
    req("raids.pay_entry_fees", raid_id=64001, player_ids=str(ACCOUNT_ID))
    req("raids.get_picks", raid_team_id="00000000-0000-0000-0000-000000000000")
    req("raids.start_node", team_id="00000000-0000-0000-0000-000000000000", node_index=0)
    return replies


class DisabledModeResponses(unittest.TestCase):
    def test_default_and_explicitly_empty_enable_match_baseline_bytes(self):
        expected = json.loads(BASELINE.read_text(encoding="utf-8"))
        for options in ({}, {"enabled": ()}, {"enabled": (), "art_108": False, "version": "1.00"}):
            with self.subTest(options=options):
                folder = ROOT / f".disabled-test-{uuid.uuid4().hex}"
                folder.mkdir()
                path = folder / "fixture.json"
                try:
                    actual = exercise(path, **options)
                finally:
                    path.unlink(missing_ok=True)
                    remove_profile_copies(folder)
                    folder.rmdir()
                self.assertEqual(actual.keys(), expected.keys())
                for name, before in expected.items():
                    self.assertEqual(actual[name], before, name)

    def test_cli_modes_and_startup_log(self):
        all_modes = {"conquest", "exchanges", "showdown", "april-content", "may-content", "topps-content"}
        cases = [
            ([], all_modes),
            (["--enable", "all"], all_modes),
            (["--enable", "none"], set()),
            (["--disable", "all"], set()),
            (["--enable", "may-content"], {"april-content", "may-content"}),
            (["--enable", "may-content", "--disable", "april-content"], {"may-content"}),
        ]
        cases.extend((["--disable", mode], all_modes - {mode}) for mode in sorted(all_modes))
        with tempfile.TemporaryDirectory(prefix="show20-cli-") as folder:
            for argv, expected in cases:
                with (self.subTest(flags=argv), patch("sys.argv", ["server.py", *argv]),
                      patch("server.PROFILE_DIR", Path(folder)),
                      patch("server.load_imported", return_value=None),
                      patch("server.load_imported_ratings", return_value=None),
                      patch("server.KeyExchange"), patch("server.asyncio.start_server") as start,
                      redirect_stdout(io.StringIO()) as stdout):
                    main()
                    session = start.await_args.args[0].__self__
                    actual = {
                        "conquest": session.conquest is not None,
                        "exchanges": session.exchanges is not None,
                        "showdown": session.showdown is not None,
                        "april-content": session.progression.april,
                        "may-content": session.progression.may,
                        # The set itself also needs the installed catalogue; the mode is what is tested here.
                        "topps-content": session.moments.topps,
                    }
                    self.assertEqual({mode for mode, active in actual.items() if active}, expected)
                    modes_line = f"[show20] modes={','.join(sorted(expected)) or 'none'}"
                    self.assertIn(modes_line, stdout.getvalue().splitlines())
