import contextlib
import datetime
import io
import json
import shutil
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

import card_import as ci
from cards import DISC_ITEM_OFFSET, PITCHER_RATINGS, RATINGS, pack_ratings
from dd import LocalProfile, collections
from pack_types import BY_KEY
from server import LocalSession, envelope
from shop import PackShop
from test_cpu import catalogue

ROOT = Path(__file__).resolve().parent
NOW = datetime.datetime(2026, 12, 5, 6, 7, 8, 123456, tzinfo=datetime.timezone.utc)

# Synthetic fixtures only: invented ids, names and numbers.
ENTRIES = [
    {"id": f"{n:08x}{'ab' * 12}-20", "slug": f"20-9{n}-prestige-test-player-{n}", "uuid": f"{n:08x}{'ab' * 12}",
     "capture": "20250101000000", "base": DISC_ITEM_OFFSET + 900 + n}
    for n in (1, 2, 3)
]


def player(entry, *, pitcher=False, **extra):
    data = {
        "card_id": entry["id"], "tsn_id": entry["uuid"], "name": "Test Player", "overall": 90 + int(entry["slug"][4]),
        "rarity": "Diamond", "series": "Prestige", "team": "Birds", "display_position": "SP" if pitcher else "SS",
        "display_secondary_positions": ["RP"] if pitcher else ["2B", "3B", "DH"],
        "contact_left": 70, "contact_right": 80, "power_left": 60, "power_right": 90, "plate_vision": 50,
        "plate_discipline": 51, "batting_clutch": 52, "bunting_ability": 53, "drag_bunting_ability": 54,
        "hitting_durability": 0 if pitcher else 55, "fielding_ability": 56, "arm_strength": 57, "arm_accuracy": 58,
        "reaction_time": 59, "blocking": 0, "speed": 61, "baserunning_ability": 62, "baserunning_aggression": 63,
        "stamina": 64 if pitcher else 0, "pitching_clutch": 65 if pitcher else 0, "hits_per_bf": 66 if pitcher else 0,
        "k_per_bf": 67 if pitcher else 0, "bb_per_bf": 68 if pitcher else 0, "hr_per_bf": 69 if pitcher else 0,
        "pitch_velocity": 71 if pitcher else 0, "pitch_control": 72 if pitcher else 0,
        "pitch_movement": 73 if pitcher else 0, "pitching_durability": 0,
    }
    data.update(extra)
    return data


def next_data_page(data):
    return ('<html><script id="__NEXT_DATA__" type="application/json">'
            + json.dumps({"props": {"pageProps": {"player": data}}}) + "</script></html>").encode()


def stream_page(data):
    text = json.dumps(json.dumps({"player": data}, separators=(",", ":")))[1:-1]
    half = len(text) // 2
    while text[half - 1] == "\\":
        half += 1
    return ("<html><script>self.__next_f.push([1,\"" + text[:half] + "\"])</script>"
            "<script>self.__next_f.push([1,\"" + text[half:] + "\"])</script></html>").encode()


class Killed(BaseException):
    """Stands in for the launcher stopping the process."""


class FakeFetch:
    def __init__(self, pages, *, stop_after=None):
        self.pages = pages
        self.calls = []
        self.stop_after = stop_after

    def __call__(self, url):
        if self.stop_after is not None and len(self.calls) >= self.stop_after:
            raise Killed()
        self.calls.append(url)
        slug = url.rsplit("/", 1)[1]
        page = self.pages.get(slug)
        return None if page is None else (url, page)


def disc_card(pid, position, role, team=0):
    card = dict(
        id=DISC_ITEM_OFFSET + pid, roster_player_id=pid, uuid=uuid.uuid5(uuid.NAMESPACE_OID, str(pid)).hex,
        name="Casey Base", first_name="Casey", last_name="Base", team_id=team, team_name="Birds" if team else "Owls",
        position=position, display_position="SS" if position else "SP", role=role, rarity_id=2, series_id=1337,
        series="Live", series_name="Live", bat_hand=0, throw_hand=1, actionshot_handle="BASE_SHOT",
        mugshot_handle="BASE_MUG", actionshot_id=DISC_ITEM_OFFSET + pid, player_appearances="1,2,3",
        appearance_names="HEIGHT", anim_batting_style=7, display_secondary_positions="2B" if position else "",
        pitch_control=40, pitch_velocity=41, pitch_movement=42, card_team_id=1, card_team_name="Birds",
    )
    card.update({key: 33 for key in RATINGS})
    card.update({key: 44 for key in PITCHER_RATINGS})
    card["rank"] = 70
    pitch = bytes(range(1, 31)) if position == 0 else bytes([255] * 6 + [0] * 24)
    pack_ratings(card, pitch)
    return {key: str(value) for key, value in card.items()}


class ImporterTests(unittest.TestCase):
    def setUp(self):
        self.folder = ROOT / f".import-test-{uuid.uuid4().hex}"
        self.install = self.folder / "install"
        self.install.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.pages = {entry["slug"]: next_data_page(player(entry)) for entry in ENTRIES}
        self.pages[ENTRIES[2]["slug"]] = stream_page(player(ENTRIES[2], pitcher=True))

    def run_import(self, fetch, **options):
        lines = []
        count = ci.import_cards(self.install, entries=ENTRIES, fetch=fetch, output=lines.append,
                                now=lambda: NOW, **options)
        return count, lines

    def cache(self):
        return self.install / "data" / "import-cache"

    def test_progress_lines_and_manifest(self):
        count, lines = self.run_import(FakeFetch(self.pages))
        self.assertEqual(count, 3)
        self.assertEqual(lines, ["import: page 1/3", "import: page 2/3", "import: page 3/3",
                                 "import: done 3 cards"])
        folder = self.cache() / "2026-12-05"
        raw = (folder / "manifest.json").read_bytes()
        self.assertLessEqual(len(raw), 64 * 1024)
        manifest = json.loads(raw)
        self.assertIs(manifest["complete"], True)
        self.assertEqual((manifest["cards"], manifest["date"]), (3, "2026-12-05"))
        self.assertEqual(manifest["finished_utc"], "2026-12-05T06:07:08.123456+00:00")
        self.assertEqual(ci.load_imported(self.cache())[0], "2026-12-05")
        self.assertEqual(list(self.cache().glob("**/*.part")), [])

    def test_corrected_rating_mapping(self):
        self.run_import(FakeFetch(self.pages))
        _, records = ci.load_imported(self.cache())
        hitter, pitcher = records[0]["ratings"], records[2]["ratings"]
        self.assertEqual((hitter["contact_right"], hitter["contact_left"]), (70, 80))
        self.assertEqual((hitter["power_right"], hitter["power_left"]), (60, 90))
        self.assertEqual((hitter["hitting_durability"], hitter["durability"]), (55, 55))
        self.assertIsNone(hitter["blocking"])  # 0 keeps the base value
        self.assertTrue(all(hitter[field] is None for field in ci.PITCHING_FIELDS))
        self.assertEqual([pitcher[field] for field in ("hits_per_bf", "k_per_bf", "bb_per_bf", "hr_per_bf",
                                                       "pitching_clutch")], [65, 66, 67, 68, 69])
        self.assertEqual([pitcher[field] for field in ("pitch_control", "pitch_movement", "pitch_velocity")],
                         [71, 72, 73])
        self.assertIsNone(pitcher["durability"])
        self.assertEqual(records[2]["position"], "SP")
        self.assertEqual(records[0]["replay_url"],
                         "https://web.archive.org/web/20250101000000id_/https://showzone.gg/players/" + ENTRIES[0]["slug"])

    def test_resume_after_kill(self):
        with self.assertRaises(Killed):
            self.run_import(FakeFetch(self.pages, stop_after=2))
        self.assertFalse(any(self.cache().glob("????-??-??")))
        pages = self.cache() / ci.PAGES
        # A kill between the temporary write and the rename leaves only a stray part file.
        (pages / f".{ENTRIES[2]['uuid']}.json.deadbeef.part").write_text("{", encoding="utf-8")
        fetch = FakeFetch(self.pages)
        count, lines = self.run_import(fetch)
        self.assertEqual(count, 3)
        self.assertEqual(len(fetch.calls), 1)
        self.assertTrue(fetch.calls[0].endswith(ENTRIES[2]["slug"]))
        self.assertEqual(lines[:3], ["import: reused 2 pages from an earlier import",
                                     "import: page 1/3", "import: page 2/3"])
        self.assertEqual(lines[-1], "import: done 3 cards")

    def test_damaged_cache_page_is_fetched_again(self):
        self.run_import(FakeFetch(self.pages))
        (self.cache() / ci.PAGES / f"{ENTRIES[1]['uuid']}.json").write_text('{"format": 1', encoding="utf-8")
        fetch = FakeFetch(self.pages)
        self.run_import(fetch)
        self.assertEqual(len(fetch.calls), 1)

    def test_cached_replay_needs_no_network(self):
        self.run_import(FakeFetch(self.pages))

        def offline(url):
            raise AssertionError("network used")

        count, lines = self.run_import(offline)
        self.assertEqual(count, 3)
        self.assertIn("import: reused 3 pages from an earlier import", lines)

    def test_missing_capture_and_wrong_page_are_skipped(self):
        del self.pages[ENTRIES[0]["slug"]]
        self.pages[ENTRIES[1]["slug"]] = next_data_page(player(ENTRIES[2]))
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            count, lines = self.run_import(FakeFetch(self.pages))
        self.assertEqual(count, 1)
        self.assertEqual(lines[-1], "import: done 1 cards")
        self.assertIn("import: skipped", errors.getvalue())
        self.assertEqual(json.loads((self.cache() / "2026-12-05" / "manifest.json").read_text())["skipped"], 2)

    def test_count_uses_the_install_catalogue(self):
        server = self.install / "data" / "profiles" / "default" / "server"
        server.mkdir(parents=True)
        (server / "catalogue-local.json").write_text(json.dumps([{"id": ENTRIES[0]["base"]}]), encoding="utf-8")
        count, lines = self.run_import(FakeFetch(self.pages))
        self.assertEqual((count, lines[-1]), (1, "import: done 1 cards"))

    def test_main_exit_codes(self):
        with patch.object(ci, "load_list", return_value=ENTRIES), \
                patch.object(ci, "Fetch", return_value=FakeFetch(self.pages)), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = ci.main(["import-cards", "--install", str(self.install), "--pictures"])
        self.assertEqual(code, 0)
        self.assertIn("import: done 3 cards", out.getvalue())

        def outage(url):
            raise ci.NetworkError("HTTP 503 after 5 tries")

        shutil.rmtree(self.cache())
        with patch.object(ci, "load_list", return_value=ENTRIES), patch.object(ci, "Fetch", return_value=outage), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            code = ci.main(["import-cards", "--install", str(self.install)])
        self.assertEqual(code, 2)
        self.assertEqual(errors.getvalue(), "import: network error: HTTP 503 after 5 tries\n")
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            ci.main(["import-cards"])
        self.assertEqual(stop.exception.code, 1)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            code = ci.main(["import-cards", "--install", str(self.folder / "absent")])
        self.assertEqual(code, 1)
        self.assertTrue(errors.getvalue().startswith("import: "))


class FakeReply:
    def __init__(self, url, body):
        self.url, self.body, self.headers = url, body, {}

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def geturl(self):
        return self.url

    def read(self, limit):
        return self.body[:limit]


class FakeOpener:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.requests = []

    def open(self, request, timeout):
        self.requests.append(request)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return FakeReply(request.full_url, outcome)


def http_error(code, retry_after=None):
    headers = {"Retry-After": retry_after} if retry_after else {}
    return HTTPError("https://web.archive.org/", code, "refused", headers, None)


class FetchTests(unittest.TestCase):
    URL = ci.replay_url(ENTRIES[0])

    def fetcher(self, outcomes):
        self.sleeps = []
        self.time = 0.0

        def sleep(seconds):
            self.sleeps.append(seconds)
            self.time += seconds

        opener = FakeOpener(outcomes)
        return ci.Fetch(sleep=sleep, clock=lambda: self.time, opener=opener), opener

    def test_polite_pace_and_generic_agent(self):
        fetch, opener = self.fetcher([b"one", b"two"])
        self.assertEqual(fetch(self.URL), (self.URL, b"one"))
        self.assertEqual(self.sleeps, [])
        self.assertEqual(fetch(self.URL)[1], b"two")
        self.assertEqual(len(self.sleeps), 1)
        self.assertTrue(3.0 <= self.sleeps[0] <= 5.0)
        agent = opener.requests[0].get_header("User-agent")
        self.assertEqual(agent, ci.USER_AGENT)
        self.assertNotIn("@", agent)

    def test_backoff_then_network_failure(self):
        fetch, opener = self.fetcher([http_error(503), http_error(429, "30"), TimeoutError("timed out"),
                                      http_error(502), http_error(500)])
        with self.assertRaises(ci.NetworkError) as failure:
            fetch(self.URL)
        self.assertIn("after 5 tries", str(failure.exception))
        backoff = [seconds for seconds in self.sleeps if seconds >= 5]
        self.assertEqual(backoff, [5, 30, 20, 40])
        self.assertEqual(len(opener.requests), 5)

    def test_recovers_after_refusal_and_skips_missing_capture(self):
        fetch, _ = self.fetcher([http_error(429), b"page", http_error(404)])
        self.assertEqual(fetch(self.URL)[1], b"page")
        self.assertIsNone(fetch(self.URL))

    def test_client_error_is_not_retried(self):
        fetch, opener = self.fetcher([http_error(403)])
        with self.assertRaises(ci.NetworkError):
            fetch(self.URL)
        self.assertEqual(len(opener.requests), 1)

    def test_redirects_stay_on_the_archived_page(self):
        handler = ci.ArchiveRedirect()

        class Req:
            full_url = FetchTests.URL

        other_capture = self.URL.replace("20250101000000", "20250202000000")
        self.assertIsNotNone(handler.redirect_request(Request(self.URL), None, 302, "Found", {}, other_capture))
        with self.assertRaises(ci.BadPage):
            handler.redirect_request(Req(), None, 302, "Found", {}, "https://example.com/elsewhere")


class ListTests(unittest.TestCase):
    def test_shipped_list_holds_only_identifying_facts(self):
        entries = ci.load_list()
        self.assertGreaterEqual(len(entries), 350)
        for entry in entries:
            self.assertEqual(set(entry), {"id", "slug", "uuid", "capture", "base"})
        self.assertTrue(all(len(line.split()) == 4 for line in ci.CARD_LIST.strip().splitlines()))
        with self.assertRaises(ValueError):
            ci.load_list(ci.CARD_LIST.strip().splitlines()[0] + " 99")
        ids = {int(ci.stand_in_id(entry["uuid"])) for entry in entries}
        self.assertEqual(len(ids), len(entries))
        self.assertTrue(all(ci.STAND_IN_BASE <= item < ci.STAND_IN_BASE + ci.STAND_IN_SPAN for item in ids))

    def test_cache_location_follows_the_launcher_layout(self):
        install = Path("C:/Games/show-pc")
        profiles = install / "data" / "profiles" / "default" / "server" / "profiles"
        self.assertEqual(ci.cache_from_profile_dir(profiles), install / "data" / "import-cache")
        self.assertEqual(ci.install_paths(install), (install / "data" / "import-cache", profiles.parent))
        self.assertIsNone(ci.cache_from_profile_dir(ROOT / "profiles"))


def stand_in_records():
    hitter = ci.extract(player(ENTRIES[0], overall=95, series="Face of the Franchise", team="Birds",
                               display_secondary_positions=["3B", "SS", "DH"]),
                        dict(ENTRIES[0], base=DISC_ITEM_OFFSET + 901), "20250101000000", NOW.isoformat())
    pitcher = ci.extract(player(ENTRIES[2], pitcher=True, overall=97, series="Topps Now", team="Nowhere"),
                         dict(ENTRIES[2], base=DISC_ITEM_OFFSET + 903), "20250101000000", NOW.isoformat())
    prestige = ci.extract(player(ENTRIES[1], overall=99, series="Prestige"),
                          dict(ENTRIES[1], base=DISC_ITEM_OFFSET + 904), "20250101000000", NOW.isoformat())
    return [hitter, pitcher, prestige]


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.catalog = catalogue()
        for pid, position, role in ((901, 5, 7), (903, 0, 0), (904, 5, 7)):
            card = disc_card(pid, position, role)
            self.catalog[card["id"]] = (card, False)
        self.records = stand_in_records()
        self.path = ROOT / f".merge-test-{uuid.uuid4().hex}.json"
        self.addCleanup(self.path.unlink, missing_ok=True)

    def test_stand_in_clones_the_disc_card_and_overlays_the_archive(self):
        base = dict(self.catalog[str(DISC_ITEM_OFFSET + 901)][0])
        added = ci.merge_stand_ins(self.catalog, self.records)
        self.assertEqual(len(added), 3)
        item = ci.stand_in_id(self.records[0]["uuid"])
        self.assertEqual(item, str(ci.STAND_IN_BASE + 1))
        card = self.catalog[item][0]
        for field in ("name", "roster_player_id", "player_appearances", "actionshot_handle", "mugshot_handle",
                      "anim_batting_style", "bat_hand", "throw_hand"):
            self.assertEqual(card[field], base[field], field)
        self.assertEqual((card["id"], card["actionshot_id"], card["uuid"]), (item, item, self.records[0]["uuid"]))
        self.assertEqual((card["rank"], card["ovr"], card["rarity_id"]), ("95", "95", "4"))
        self.assertEqual((card["series"], card["series_id"]), ("Faces of the Franchise", "10012"))
        self.assertEqual((card["team_id"], card["team_name"]), ("1", "Birds"))
        self.assertNotIn("card_team_id", card)
        self.assertEqual((card["contact_right"], card["contact_left"], card["blocking"]), ("70", "80", "33"))
        self.assertEqual((card["position"], card["display_position"], card["display_secondary_positions"]),
                         ("5", "SS", "3B"))
        self.assertEqual(card["player_attributes"].split("|")[1:], base["player_attributes"].split("|")[1:])
        self.assertEqual(added[item]["source_url"], "https://showzone.gg/players/" + ENTRIES[0]["slug"])
        self.assertEqual(added[item]["capture"], "20250101000000")

    def test_pitcher_keeps_its_arsenal(self):
        ci.merge_stand_ins(self.catalog, self.records)
        base = self.catalog[str(DISC_ITEM_OFFSET + 903)][0]
        card = self.catalog[ci.stand_in_id(self.records[1]["uuid"])][0]
        self.assertEqual((card["team_id"], card["series"], card["series_id"]), (base["team_id"], "Topps Now", "10017"))
        self.assertEqual((card["hits_per_bf"], card["pitching_clutch"], card["pitch_velocity"]), ("65", "69", "73"))
        self.assertEqual(card["durability"], base["durability"])
        groups, original = card["player_attributes"].split("|"), base["player_attributes"].split("|")
        self.assertEqual(groups[1], original[1])
        self.assertEqual(groups[2].split(",")[6:], original[2].split(",")[6:])
        self.assertEqual(groups[2].split(",")[:6], ["64", "69", "65", "68", "66", "67"])

    def test_missing_base_and_duplicates_are_skipped(self):
        records = self.records + [dict(self.records[0])]
        records[1] = dict(records[1], base=DISC_ITEM_OFFSET + 999)
        added = ci.merge_stand_ins(self.catalog, records)
        self.assertEqual(len(added), 2)

    def test_pack_pools_and_collections(self):
        plain = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0, collection="fresh",
                             catalog=dict(self.catalog))
        shop = PackShop(plain, lambda _: None)
        self.assertFalse(any(shop.available(BY_KEY[key]) for key in
                             ("imported-prestige", "imported-editions", "imported-prospects", "imported-derby")))
        groups = ET.fromstring(collections(plain, "collection.view_groups", {}))
        self.assertNotIn("2", [group.get("id") for group in groups.iter("collection_group")])
        self.path.unlink()

        added = ci.merge_stand_ins(self.catalog, self.records)
        profile = LocalProfile(self.path, starting_stubs=1000, starting_tickets=0, collection="fresh",
                               catalog=self.catalog, imported=added)
        self.assertFalse(set(added) & set(profile.data["inventory"]))
        shop = PackShop(profile, lambda _: None)
        prestige = ci.stand_in_id(self.records[2]["uuid"])
        self.assertTrue(shop.available(BY_KEY["imported-prestige"]))
        self.assertEqual([item for _, pool, _ in shop.choice_tiers(BY_KEY["imported-prestige"]) for item in pool],
                         [prestige])
        self.assertIn(ci.stand_in_id(self.records[1]["uuid"]), shop.pool(BY_KEY["topps-weekly"]["tiers"][0]["pool"]))
        self.assertEqual(len(shop.pool(BY_KEY["imported-editions"]["tiers"][0]["pool"])), 3)

        groups = ET.fromstring(collections(profile, "collection.view_groups", {}))
        self.assertIn("2", [group.get("id") for group in groups.iter("collection_group")])
        listed = ET.fromstring(collections(profile, "collection.view_collections", {"collection_group_id": 2}))
        names = {row.get("name"): row.get("id") for row in listed.iter("collection")}
        self.assertEqual(set(names), {"Faces of the Franchise", "Prestige", "Topps Now"})
        cid = int(names["Prestige"])
        state = dict(profile.data, inventory=dict(profile.data["inventory"], **{prestige: 1}))
        profile.save(state)
        done = ET.fromstring(collections(profile, "collection.advance", {"collection_id": cid, "item_ids": prestige}))
        self.assertEqual(done.find("collection").get("is_complete"), "true")
        self.assertIsNone(done.find("collection/rewards/reward"))


class ServerImportTests(unittest.TestCase):
    def setUp(self):
        self.folder = ROOT / f".server-import-test-{uuid.uuid4().hex}"
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def test_incomplete_or_absent_imports_are_ignored(self):
        self.assertIsNone(ci.load_imported(None))
        self.assertIsNone(ci.load_imported(self.folder))
        day = self.folder / "2026-12-05"
        day.mkdir(parents=True)
        (day / ci.CARDS_FILE).write_text(json.dumps(stand_in_records()), encoding="utf-8")
        (day / "manifest.json").write_text(json.dumps({"complete": False, "date": "2026-12-05"}), encoding="utf-8")
        self.assertIsNone(ci.load_imported(self.folder))
        (day / "manifest.json").write_text(json.dumps({"complete": True, "cards": 3, "date": "2026-12-05"}),
                                           encoding="utf-8")
        found = ci.load_imported(self.folder)
        self.assertEqual((found[0], len(found[1])), ("2026-12-05", 3))


class UserSettingsTests(unittest.TestCase):
    def test_player_profile_update_is_answered(self):
        path = ROOT / f".settings-test-{uuid.uuid4().hex}.json"
        self.addCleanup(path.unlink, missing_ok=True)
        profile = LocalProfile(path, starting_stubs=1000, starting_tickets=0, collection="all", catalog=catalogue())
        for session in (LocalSession(None, 10200, log=lambda _: None),
                        LocalSession(None, 10200, profile=profile, log=lambda _: None)):
            reply = session.service_reply("player_profile.update", json.dumps({"settings": "{}"}), {}, None)
            self.assertEqual(reply, envelope("<response/>"))
            result = ET.fromstring(reply.split("\n", 1)[1])
            self.assertEqual(result.findtext("status/id"), "0")
            self.assertIsNotNone(result.find("response"))


if __name__ == "__main__":
    unittest.main()
