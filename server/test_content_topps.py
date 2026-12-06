import json
import tempfile
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

from card_import import stand_in_id
from dd import LocalProfile, load_catalog
from moment_content import TOPPS_GROUP, TOPPS_SET
from server import LocalSession
from topps_content import TOPPS_SEPTEMBER_SET


ROOT = Path(__file__).resolve().parent
CATALOGUES = (("1.00", "catalogue-local.json"), ("1.08", "catalogue-108.json"))
NAMES = ["Turner Sets the Table", "Duvall Goes Deep", "Suárez Finds the Gap", "Miller Drives Them In",
         "Franmil Leaves the Yard", "Dickerson Stays Hot"]
OFFER = {"137951794", "1015534", "1015506", "1015216", "1016725", "1015873"}
SUAREZ = stand_in_id("424a86714113e18879e2ddd853473aa8")


class ToppsContentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="show20-content-topps-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def start(self, version="1.00", *, enabled=("topps-content",), extra=None):
        path = ROOT / dict(CATALOGUES)[version]
        if not path.is_file():
            self.skipTest(f"locally built {version} catalogue required")
        self.catalogue = load_catalog(path)
        if extra:
            self.catalogue.update(extra(self.catalogue))
        self.path = self.folder / f"player-{version}-{uuid.uuid4().hex}.json"
        self.open(version, enabled)
        self.request("arena_team.create", name="Topps fixture")

    def open(self, version="1.00", enabled=("topps-content",)):
        self.profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0,
                                    collection="fresh", catalog=self.catalogue)
        self.session = LocalSession(None, 10200, profile=self.profile, log=lambda _: None,
                                    enabled=enabled, version=version, innings=3, cpu_difficulty="All-Star")

    def request(self, route, **query):
        wire = self.session.service_reply(route, json.dumps(query), {}, None)
        doc = ET.fromstring(wire)
        self.assertEqual(doc.findtext("status/id"), "0")
        return doc.find("response")

    def sets(self):
        return [row.get("Id") for row in self.request("singles_mission.view_sets", group_ids=TOPPS_GROUP).findall(
            "SinglesMissionGroup/Set")]

    def rows(self):
        return self.request("singles_mission.view_missions", set_ids=TOPPS_SEPTEMBER_SET).findall(
            "SinglesMissionSet/SinglesMission")

    def clear(self, row):
        options = json.loads(row.get("PerGameOptions"))["OptionsList"][0]
        self.request("singles_mission.view_teams", team_ids=options["UsersTeamData"]["TeamId"])
        winners = json.loads(row.get("WinningCriteriaDetail"))["stat_conditions"]
        return self.request(
            "singles_mission.score_post", mission_id=row.get("Id"), game_id=0,
            winning_criteria_achieved=",".join(str(goal["id"]) for goal in winners), losing_criteria_achieved="",
            data={"winning_totals": [dict(id=goal["id"], value=goal["value"], success=1) for goal in winners],
                  "losing_totals": []},
        ).find("SinglesMissionProgress/SetRewardsAchieved")

    def finish(self):
        rows = self.rows()
        for row in rows[:-1]:
            self.assertEqual(self.clear(row).get("item"), "0")
        pack = self.clear(rows[-1]).get("item")
        self.assertNotEqual(pack, "0")
        draft = self.request("inventory.draft_pack_open", item_id=pack).find("draft")
        return pack, draft

    def test_switch_is_opt_in_and_leaves_august_alone(self):
        for enabled in ((), ("april-content",), ("may-content",)):
            with self.subTest(enabled=enabled):
                self.start(enabled=enabled)
                self.assertEqual(self.sets(), [str(TOPPS_SET)])
        self.start()
        self.assertEqual(self.sets(), [str(TOPPS_SET), str(TOPPS_SEPTEMBER_SET)])

    def test_september_set_pays_three_of_six_once_on_both_catalogues(self):
        for version in ("1.00", "1.08"):
            with self.subTest(version=version):
                self.start(version)
                entry = self.request("singles_mission.view_sets", group_ids=TOPPS_GROUP).findall(
                    "SinglesMissionGroup/Set")[1]
                self.assertEqual((entry.get("Name"), entry.get("NumGames"), entry.get("Repeatable")),
                                 ("September 11", "6", "false"))
                rows = self.rows()
                self.assertEqual([row.get("Name") for row in rows], NAMES)
                self.assertEqual([row.get("UserJerseyTeamId") for row in rows], ["17", "15", "21", "24", "6", "29"])
                pack, draft = self.finish()
                self.assertEqual(draft.get("picks_total"), "3")
                offered = [item.get("id") for item in draft.findall("picks_current/item")]
                self.assertEqual(set(offered), OFFER)
                picks = dict(item_draft_pack_id=pack, current_round=0, item_pick_ids=",".join(offered[:3]))
                self.request("inventory.draft_pack_submit_picks", **picks)
                self.open(version)
                self.request("inventory.draft_pack_submit_picks", **picks)
                self.assertEqual({item: self.profile.data["inventory"].get(item) for item in offered},
                                 {item: 1 if item in offered[:3] else None for item in offered})
                # Replaying a Moment after the set is complete grants no second pack.
                self.assertEqual(self.clear(self.rows()[0]).get("item"), "0")
                self.assertEqual(len(self.request("inventory.view_packs").findall("items/item")), 0)

    def test_browser_situations_include_the_september_name_without_a_backslash_escape(self):
        self.start("1.00")
        # The first sets screen requests all situations, even with another group selected.
        reply = self.request("singles_mission.view_situations")
        data = reply.find("Situation[@id='61323']").get("data")
        self.assertIn('"name":"Suárez Finds the Gap"', data)

    def test_imported_suarez_wins_over_the_disc_card(self):
        def imported(catalogue):
            disc = catalogue["1015506"][0]
            return {SUAREZ: (dict(disc, id=SUAREZ, series="Topps Now"), False)}

        self.start(extra=imported)
        _, draft = self.finish()
        offered = {item.get("id") for item in draft.findall("picks_current/item")}
        self.assertEqual(offered, OFFER - {"1015506"} | {SUAREZ})

    def test_featured_player_bats_for_his_listed_club(self):
        self.start("1.00")  # Brad Miller is a free agent on the 1.00 disc roster.
        miller = self.rows()[3]
        actor = json.loads(miller.get("WinningCriteriaDetail"))["stat_conditions"][0]["id"]
        self.assertEqual(str(actor), self.catalogue["1015216"][0]["roster_player_id"])
        self.assertEqual((miller.get("UserJerseyTeamId"), miller.get("OppJerseyTeamId")), ("24", "20"))
        options = json.loads(miller.get("PerGameOptions"))["OptionsList"][0]
        roster = self.request("singles_mission.view_teams", team_ids=options["UsersTeamData"]["TeamId"])
        self.assertIsNotNone(roster)


if __name__ == "__main__":
    unittest.main()
