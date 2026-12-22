import contextlib
import datetime
import io
import json
import shutil
import subprocess
import sys
import threading
import unittest
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request

import card_import as ci
import server as show20_server
from cards import DISC_ITEM_OFFSET, PITCHER_RATINGS, RATINGS, pack_ratings
from dd import SERIES_ART, SERIES_ART_108, LocalProfile, collections
from pack_types import BY_KEY
from test_profile_save import remove_copies_of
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
        count, _ = ci.import_cards(self.install, entries=ENTRIES, fetch=fetch, output=lines.append,
                                   now=lambda: NOW, **options)
        return count, lines

    def cache(self):
        return self.install / "data" / "import-cache"

    def test_progress_lines_and_manifest(self):
        count, lines = self.run_import(FakeFetch(self.pages))
        self.assertEqual(count, 3)
        self.assertEqual([line for line in lines if line.startswith("import: ")],
                         ["import: page 1/3", "import: page 2/3", "import: page 3/3", "import: done 3 cards"])
        events = [json.loads(line.removeprefix("progress: ")) for line in lines if line.startswith("progress: ")]
        self.assertEqual(len(events), 3)
        for n, event in enumerate(events, 1):
            self.assertEqual(set(event), {"step", "done", "total", "failed", "eta_s", "elapsed_s"})
            self.assertEqual((event["step"], event["done"], event["total"], event["failed"]), ("cards", n, 3, 0))
            self.assertIs(type(event["elapsed_s"]), int)
        self.assertEqual(events[-1]["eta_s"], 0)
        self.assertEqual(json.loads((self.cache() / "cards-progress.json").read_text()), events[-1])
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
        self.assertEqual([line for line in lines if line.startswith("import: ")][:3],
                         ["import: reused 2 pages from an earlier import", "import: page 1/3", "import: page 2/3"])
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
        with patch.object(ci, "load_list", return_value=ENTRIES), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as errors:
            code = ci.main(["import-cards", "--install", str(self.install)], fetch=FakeFetch(self.pages))
        self.assertEqual(code, 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[-1], "import: done 1 cards")
        self.assertIn("import: skipped", errors.getvalue())
        manifest = json.loads(next(self.cache().glob("*/manifest.json")).read_text())
        self.assertEqual((manifest["complete"], manifest["partial"], manifest["skipped"]), (True, True, 2))
        self.assertEqual(manifest["missing"], 2)
        self.assertEqual(len(ci.load_imported(self.cache())[1]), 1)
        self.assertTrue(any("1 of 3" in line and "run again" in line for line in lines))

    def test_count_uses_the_install_catalogue(self):
        server = self.install / "data" / "profiles" / "default" / "server"
        server.mkdir(parents=True)
        (server / "catalogue-local.json").write_text(json.dumps([{"id": ENTRIES[0]["base"]}]), encoding="utf-8")
        count, lines = self.run_import(FakeFetch(self.pages))
        self.assertEqual((count, lines[-1]), (1, "import: done 1 cards"))

    def test_never_played_install_counts_the_played_version(self):
        entries = [dict(entry) for entry in ENTRIES]
        entries[1]["versions"] = ("1.08",)
        lines = []
        count, remaining = ci.import_cards(self.install, entries=entries, fetch=FakeFetch(self.pages),
                                           output=lines.append, now=lambda: NOW)
        self.assertEqual(remaining, 0)
        self.assertEqual((count, lines[-1]), (2, "import: done 2 cards"))
        manifest = json.loads((self.cache() / "2026-12-05" / "manifest.json").read_text())
        self.assertEqual((manifest["cards"], manifest["records"]), (2, 3))
        self.assertEqual(manifest["cards_by_version"], {"1.00": 2, "1.08": 3})

    def test_main_exit_codes(self):
        with patch.object(ci, "load_list", return_value=ENTRIES), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = ci.main(["import-cards", "--install", str(self.install), "--pictures"], fetch=FakeFetch(self.pages))
        self.assertEqual(code, 0)
        self.assertIn("import: done 3 cards", out.getvalue())

        def outage(url):
            raise ci.NetworkError("HTTP 503 after 5 tries")

        shutil.rmtree(self.cache())
        with patch.object(ci, "load_list", return_value=ENTRIES), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            code = ci.main(["import-cards", "--install", str(self.install)], fetch=outage)
        self.assertEqual(code, 2)
        self.assertIn("HTTP 503 after 5 tries", errors.getvalue())
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stop:
            ci.main(["import-cards"])
        self.assertEqual(stop.exception.code, 1)
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as errors:
            code = ci.main(["import-cards", "--install", str(self.folder / "absent")])
        self.assertEqual(code, 1)
        self.assertTrue(errors.getvalue().startswith("import: "))

    def test_kill_before_atomic_replace_preserves_active_files(self):
        self.run_import(FakeFetch(self.pages))
        day = self.cache() / NOW.date().isoformat()
        targets = (self.cache() / ci.PAGES / (ENTRIES[0]["uuid"] + ".json"),
                   self.cache() / "cards-progress.json", day / "manifest.json")
        original = {target: target.read_bytes() for target in targets}
        script = """
import os
import sys
from pathlib import Path
import card_import as ci
from test_card_import import ENTRIES, NOW, FakeFetch, next_data_page, player, stream_page
target = Path(sys.argv[1])
install = Path(sys.argv[2])
if target.parent.name == ci.PAGES:
    target.unlink()
pages = {e['slug']: next_data_page(player(e)) for e in ENTRIES}
pages[ENTRIES[-1]['slug']] = stream_page(player(ENTRIES[-1], pitcher=True))
replace = os.replace
def terminate_before_replace(src, dst):
    if Path(dst) == target:
        os._exit(72)
    replace(src, dst)
ci.os.replace = terminate_before_replace
ci.import_cards(install, entries=ENTRIES, fetch=FakeFetch(pages), now=lambda: NOW, output=lambda _: None)
"""
        for target in targets:
            with self.subTest(target=target.name):
                result = subprocess.run([sys.executable, "-B", "-c", script, str(target), str(self.install)],
                                        cwd=ROOT, capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 72, result.stderr.decode(errors="replace"))
                if target.parent.name == ci.PAGES:
                    self.assertFalse(target.exists())
                else:
                    self.assertEqual(target.read_bytes(), original[target])
                self.assertEqual(len(ci.load_imported(self.cache())[1]), 3)
                fetch = FakeFetch(self.pages)
                self.run_import(fetch)
                self.assertEqual(len(fetch.calls), int(target.parent.name == ci.PAGES))

    def test_production_download_dispatches_two_workers_and_keeps_good_pages(self):
        barrier = threading.Barrier(2, timeout=5)
        guard = threading.Lock()
        requested = []
        fetch = FakeFetch(self.pages)

        def get(url):
            with guard:
                requested.append((url, threading.get_ident()))
                overlap = len(requested) <= 2
            if overlap:
                barrier.wait()
            if url == ci.replay_url(ENTRIES[0]):
                raise ci.NetworkError("HTTP 503 after 5 tries")
            return fetch(url)

        with patch.object(ci, "Fetch", return_value=get), contextlib.redirect_stderr(io.StringIO()):
            count, remaining = ci.import_cards(self.install, entries=ENTRIES, now=lambda: NOW, output=lambda _: None)
        self.assertEqual({url for url, _ in requested}, {ci.replay_url(entry) for entry in ENTRIES})
        self.assertEqual(len({worker for _, worker in requested}), 2)
        self.assertEqual((count, remaining), (2, 1))
        self.assertIsNone(ci.load_imported(self.cache()))
        self.assertEqual(list(self.cache().glob("*/manifest.json")), [])
        self.assertEqual(len(list((self.cache() / ci.PAGES).glob("*.json"))), 2)


class LiveRatingsTests(unittest.TestCase):
    def setUp(self):
        self.install = ROOT / f".live-test-{uuid.uuid4().hex}"
        self.install.mkdir()
        self.addCleanup(shutil.rmtree, self.install, ignore_errors=True)
        self.cache = self.install / ci.CACHE
        self.folder = self.cache / NOW.date().isoformat()
        self.ratings_folder = self.cache / "ratings" / NOW.date().isoformat()
        self.entries = [
            dict(entry, id=f"{n:032x}-20", uuid=f"{n:032x}",
                 slug=f"20-9{n - 10}-live-sample-{n}")
            for n, entry in enumerate(ENTRIES[:2], 11)
        ]
        self.pages = {e["slug"]: next_data_page(player(e)) for e in ENTRIES}
        self.pages.update({
            self.entries[0]["slug"]: next_data_page(player(self.entries[0], series="Live")),
            self.entries[1]["slug"]: stream_page(player(self.entries[1], series="Live", pitcher=True)),
        })

    def invoke(self, fetch, action="import-ratings"):
        with patch.object(ci, "load_list", return_value=ENTRIES), \
                patch.object(ci, "load_ratings_list", return_value=self.entries), \
                contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            result = ci.main([action, "--install", str(self.install), "--pictures"], fetch=fetch)
        return result, out.getvalue().splitlines(), err.getvalue()

    def run_import(self, fetch, *, at=NOW):
        return ci.import_ratings(self.install, entries=self.entries, fetch=fetch, output=lambda _: None, now=lambda: at)

    def load(self):
        return ci.load_imported_ratings(self.cache, entries=self.entries)

    def test_old_install_downloads_only_live_pages_with_fixed_total(self):
        fetch = FakeFetch(self.pages)
        result, lines, _ = self.invoke(fetch, "import-cards")
        self.assertEqual((result, lines[-1]), (0, "import: done 3 cards"))
        self.assertEqual(fetch.calls, [ci.replay_url(entry) for entry in ENTRIES])
        self.assertFalse((self.cache / ci.LIVE_PAGES).exists())
        fetch = FakeFetch(self.pages)
        result, lines, errors = self.invoke(fetch)
        self.assertEqual((result, errors), (0, ""))
        self.assertEqual(fetch.calls, [ci.replay_url(entry) for entry in self.entries])
        self.assertEqual([line for line in lines if line.startswith("import: page ")],
                         [f"import: page {n}/2" for n in range(1, 3)])
        progress = [json.loads(line.removeprefix("progress: ")) for line in lines if line.startswith("progress: ")]
        self.assertEqual([(event["step"], event["done"], event["failed"]) for event in progress],
                         [("ratings", 1, 0), ("ratings", 2, 0)])
        self.assertEqual(lines[-1], "import: done 2 ratings")
        self.assertEqual(len(self.load()[1]), 2)
        fetch = FakeFetch({})
        self.assertEqual(self.invoke(fetch)[0], 0)
        self.assertEqual(fetch.calls, [])

    def test_ratings_can_run_without_special_cards(self):
        self.assertEqual(self.run_import(FakeFetch(self.pages)), (2, 0))
        manifest = json.loads((self.ratings_folder / "manifest.json").read_text(encoding="utf-8"))
        self.assertIs(manifest["complete"], True)
        self.assertEqual((manifest["date"], manifest["ratings"], manifest["finished_utc"]),
                         (self.ratings_folder.name, 2, NOW.isoformat()))
        self.assertRegex(manifest["list_sha256"], r"\A[0-9a-f]{64}\Z")
        self.assertIsNotNone(self.load())

    def test_ratings_list_fingerprint_follows_the_list(self):
        shipped = ci.ratings_list_sha256()
        self.assertEqual(shipped, ci.ratings_list_sha256(ci.load_ratings_list()))
        entries = ci.load_ratings_list()
        self.assertNotEqual(ci.ratings_list_sha256(entries[:-1]), shipped)
        changed = [dict(entry) for entry in entries]
        changed[0]["mode"] = "hitter" if changed[0].get("mode") != "hitter" else "two-way"
        self.assertNotEqual(ci.ratings_list_sha256(changed), shipped)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(ci.main(["ratings-list-sha256"]), 0)
        self.assertEqual(out.getvalue().strip(), shipped)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            ci.main(["import-ratings"])

    def test_cards_loader_ignores_ratings_directory(self):
        self.run_import(FakeFetch(self.pages))
        self.assertTrue((self.ratings_folder / "manifest.json").is_file())
        self.assertIsNone(ci.load_imported(self.cache))
        self.assertFalse((self.cache / ci.PAGES).exists())
        earlier = NOW - datetime.timedelta(days=1)
        ci.import_cards(self.install, entries=ENTRIES, fetch=FakeFetch(self.pages), output=lambda _: None,
                        now=lambda: earlier)
        day, rows = ci.load_imported(self.cache)
        self.assertEqual(day, earlier.date().isoformat())
        self.assertEqual([row["uuid"] for row in rows], [entry["uuid"] for entry in ENTRIES])

    def test_cancel_after_one_live_page_preserves_cards_and_resumes(self):
        self.run_cards()
        manifest = self.folder / "manifest.json"
        original = manifest.read_bytes()
        with self.assertRaises(Killed):
            self.run_import(FakeFetch(self.pages, stop_after=1))
        self.assertEqual(manifest.read_bytes(), original)
        self.assertIsNotNone(ci.load_imported(self.cache))
        self.assertIsNone(self.load())
        self.assertFalse((self.cache / "ratings").exists())
        fetch = FakeFetch(self.pages)
        self.run_import(fetch)
        self.assertEqual(fetch.calls, [ci.replay_url(self.entries[1])])
        self.assertEqual(len(self.load()[1]), 2)

    def test_network_failure_after_cards_is_retryable(self):
        self.run_cards()
        fetch = FakeFetch(self.pages)

        def outage(url):
            if url.endswith(self.entries[1]["slug"]):
                self.assertIsNotNone(ci.load_imported(self.cache))
                raise ci.NetworkError("HTTP 503 after 5 tries")
            return fetch(url)

        result, lines, errors = self.invoke(outage)
        self.assertEqual(result, 2)
        self.assertIn("HTTP 503", errors)
        self.assertEqual(lines[-1], "import: done 1 ratings")
        self.assertTrue(any("1 of 2" in line and "run again" in line for line in lines))
        self.assertIsNotNone(ci.load_imported(self.cache))
        self.assertIsNone(self.load())
        fetch = FakeFetch(self.pages)
        self.assertEqual(self.invoke(fetch)[0], 0)
        self.assertEqual(fetch.calls, [ci.replay_url(self.entries[1])])

    def test_content_gaps_publish_a_complete_usable_ratings_subset(self):
        for invalid in (None, next_data_page(player(self.entries[0])),
                        b"<html>archived shell</html>",
                        next_data_page({key: value for key, value in player(self.entries[0], series="Live").items()
                                        if key != "contact_left"}),
                        next_data_page(player(self.entries[0], series="Live",
                                              **dict.fromkeys((field for field, _ in ci.RATING_MAP), 0)))):
            with self.subTest(invalid=invalid is not None):
                fetch = FakeFetch(dict(self.pages, **{self.entries[0]["slug"]: invalid}))
                result, lines, _ = self.invoke(fetch)
                self.assertEqual(result, 0)
                self.assertEqual(lines[-1], "import: done 1 ratings")
                manifest = json.loads(next((self.cache / "ratings").glob("*/manifest.json")).read_text())
                self.assertEqual((manifest["complete"], manifest["ratings"], manifest["missing"]), (True, 1, 1))
                progress = json.loads((self.cache / "ratings-progress.json").read_text(encoding="utf-8"))
                self.assertEqual((progress["done"], progress["failed"], progress["total"]), (1, 1, 2))
                self.assertEqual([row["uuid"] for row in self.load()[1]], [self.entries[1]["uuid"]])

    def test_network_rerun_leaves_newest_ratings_manifest_unchanged(self):
        self.run_import(FakeFetch(self.pages))
        manifest = self.ratings_folder / "manifest.json"
        saved = manifest.read_bytes()
        missing = self.cache / ci.LIVE_PAGES / (self.entries[1]["uuid"] + ".json")
        missing.unlink()
        tomorrow = NOW + datetime.timedelta(days=1)
        def outage(url):
            raise ci.NetworkError("connection failed")

        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.run_import(outage, at=tomorrow), (1, 1))
        self.assertEqual(manifest.read_bytes(), saved)
        self.assertEqual({path.parent for path in self.ratings_folder.parent.glob("*/manifest.json")},
                         {self.ratings_folder})
        self.assertEqual(self.load()[0], self.ratings_folder.name)

    def test_later_ratings_run_recovers_content_gap_and_publishes_newer_snapshot(self):
        available = {self.entries[0]["slug"]: self.pages[self.entries[0]["slug"]]}
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.run_import(FakeFetch(available)), (1, 0))
        self.assertEqual(len(self.load()[1]), 1)
        tomorrow = NOW + datetime.timedelta(days=1)
        fetch = FakeFetch(self.pages)
        self.assertEqual(self.run_import(fetch, at=tomorrow), (2, 0))
        self.assertEqual(fetch.calls, [ci.replay_url(self.entries[1])])
        day, rows = self.load()
        manifest = json.loads((self.ratings_folder.parent / day / "manifest.json").read_text())
        self.assertEqual((day, len(rows), manifest["missing"]), (tomorrow.date().isoformat(), 2, 0))

    def test_ratings_manifest_is_published_last_under_utc_date(self):
        finish = NOW.replace(hour=2)
        local_finish = finish.astimezone(datetime.timezone(datetime.timedelta(hours=-6)))
        manifest = self.ratings_folder / "manifest.json"
        original_replace = ci.os.replace

        def stop_before_manifest(source, target):
            if target == manifest:
                pending = json.loads(source.read_text(encoding="utf-8"))
                self.assertTrue((self.ratings_folder / pending["records_file"]).is_file())
                self.assertEqual((pending["date"], pending["finished_utc"]),
                                 (finish.date().isoformat(), finish.isoformat()))
                raise Killed()
            return original_replace(source, target)

        with patch.object(ci.os, "replace", side_effect=stop_before_manifest), self.assertRaises(Killed):
            self.run_import(FakeFetch(self.pages), at=local_finish)
        self.assertFalse(manifest.exists())
        self.assertIsNone(self.load())
        network = FakeFetch({})
        self.assertEqual(self.run_import(network, at=local_finish), (2, 0))
        self.assertEqual(network.calls, [])
        self.assertEqual(len(self.load()[1]), 2)

    def test_loader_rejects_incomplete_newer_snapshot_as_a_unit(self):
        self.run_import(FakeFetch(self.pages))
        tomorrow = NOW + datetime.timedelta(days=1)
        self.run_import(FakeFetch({}), at=tomorrow)
        old, new = (self.ratings_folder.parent / at.date().isoformat() / "manifest.json" for at in (NOW, tomorrow))
        self.assertEqual(self.load()[0], tomorrow.date().isoformat())
        valid = json.loads(new.read_text(encoding="utf-8"))
        for broken in (dict(valid, complete=False), dict(valid, records=1), dict(valid, ratings=None),
                       dict(valid, finished_utc=None),
                       dict(valid, records_file="../../bad.json"), dict(valid, records_file=None)):
            new.write_text(json.dumps(broken), encoding="utf-8")
            self.assertEqual(self.load()[0], NOW.date().isoformat())
        old.unlink()
        self.assertIsNone(self.load())

    def test_loader_checks_the_content_of_an_atomic_ratings_payload(self):
        self.run_import(FakeFetch(self.pages))
        meta = json.loads((self.ratings_folder / "manifest.json").read_text())
        payload = self.ratings_folder / meta["records_file"]
        first, second = json.loads(payload.read_text())
        for broken in ([first, first], [first, dict(second, base=1000999)],
                       [first, dict(second, ratings={})]):
            with self.subTest(broken_fields=set(broken[1])):
                ci._publish(self.ratings_folder, "manifest.json", ci.LIVE_FILE, meta, broken)
                self.assertIsNone(self.load())

    def test_overlay_updates_packed_fields_and_preserves_live_card_identity(self):
        self.run_import(FakeFetch(self.pages))
        first = disc_card(901, 5, 7)
        second = disc_card(902, 0, 0)
        other = disc_card(903, 0, 0)
        catalog = {card["id"]: (card, card is second) for card in (first, second, other)}
        self.assertEqual(ci.merge_live_ratings(catalog, self.load()[1]), 2)
        self.assertEqual(set(catalog), {first["id"], second["id"], other["id"]})
        self.assertIs(catalog[other["id"]][0], other)
        for before, pitcher in ((first, False), (second, True)):
            after, starter = catalog[before["id"]]
            self.assertIs(starter, pitcher)
            self.assertEqual((after["contact_right"], after["contact_left"], after["blocking"]), ("70", "80", "33"))
            expected_rank = "92" if pitcher else "91"
            self.assertEqual([after[k] for k in ("rank", "ovr", "original_rank")], [expected_rank] * 3)
            packed, pitch_types, pitch_attributes = after["player_attributes"].split("|")
            self.assertEqual(packed.split(","), [after[key] for key in RATINGS])
            for key in ("id", "uuid", "name", "team_id", "series", "position", "rarity_id",
                        "actionshot_handle", "player_appearances"):
                self.assertEqual(after[key], before[key])
            old_types, old_pitch = before["player_attributes"].split("|")[1:]
            self.assertEqual((pitch_types, pitch_attributes.split(",")[6:]), (old_types, old_pitch.split(",")[6:]))
            if pitcher:
                self.assertEqual(pitch_attributes.split(",")[:6], [after[key] for key in PITCHER_RATINGS])
                self.assertEqual((after["hits_per_bf"], after["pitch_velocity"]), ("65", "73"))

    def test_hitter_overlay_changes_primary_role_and_secondaries(self):
        entry = dict(self.entries[0], mode="hitter")
        base = disc_card(901, 0, 1)
        base.update(display_position="RP", display_secondary_positions="2B,3B,SS", secondary_pos_2b="true")
        card_page = player(entry, series="Live", display_position="2B",
                           display_secondary_positions=["1B", "3B", "SS", "2B", "1B", "DH", "RP"])
        record = ci.validate_live_record(ci.extract(card_page, entry, entry["capture"], NOW.isoformat()), entry)
        catalog = {base["id"]: (base, False)}
        self.assertEqual(ci.merge_live_ratings(catalog, [record]), 1)
        card = catalog[base["id"]][0]
        self.assertEqual([card[k] for k in ("position", "role", "display_position")], ["3", "7", "2B"])
        self.assertEqual(card["display_secondary_positions"], "1B,3B,SS")
        self.assertEqual({key for key, value in card.items() if key.startswith("secondary_pos_") and value == "true"},
                         {"secondary_pos_1b", "secondary_pos_3b", "secondary_pos_ss"})
        self.assertEqual(card["secondary_pos_2b"], "false")
        self.assertTrue(all(card[k] == str(record["ovr"]) for k in ("rank", "ovr", "original_rank")))
        self.assertEqual(card["contact_left"], str(card_page["contact_right"]))
        self.assertEqual(card["blocking"], base["blocking"])
        packed, *pitch = card["player_attributes"].split("|")
        self.assertEqual(packed.split(","), [card[k] for k in RATINGS])
        self.assertEqual(pitch, base["player_attributes"].split("|")[1:])

    def test_two_way_overlays_only_the_explicit_hitting_fields(self):
        entry = dict(self.entries[1], mode="two-way")
        base = disc_card(902, 0, 0)
        base.update(display_secondary_positions="LF,CF,RF", secondary_pos_cf="true", ovr="69")
        card_page = player(entry, series="Live", display_position="RF", display_secondary_positions=["LF", "CF"])
        record = ci.validate_live_record(ci.extract(card_page, entry, entry["capture"], NOW.isoformat()), entry)
        # Exercise the merge itself with nonempty values even for fields a hitter page normally omits.
        record["ratings"] = dict.fromkeys(ci.RATING_FIELDS, 67)
        record["ratings"]["blocking"] = None
        catalog = {base["id"]: (base, True)}
        self.assertEqual(ci.merge_live_ratings(catalog, [record]), 1)
        card, starter = catalog[base["id"]]
        self.assertTrue(starter)
        changed = {key for key in base if card[key] != base[key]} - {"player_attributes", "fielding_durability"}
        expected = {
            "contact_left", "contact_right", "power_left", "power_right", "plate_vision", "plate_discipline",
            "batting_clutch", "bunting_ability", "drag_bunting_ability", "hitting_durability", "durability",
            "fielding_ability", "arm_strength", "arm_accuracy", "reaction_time", "speed",
            "baserunning_ability", "baserunning_aggression",
        }
        self.assertEqual(ci.HITTING_FIELDS, expected | {"blocking"})
        self.assertEqual(changed, expected)
        packed, *pitch = card["player_attributes"].split("|")
        self.assertEqual(packed.split(","), [card[key] for key in RATINGS])
        self.assertEqual(pitch, base["player_attributes"].split("|")[1:])

    def test_new_modes_reuse_legacy_snapshot_and_bind_mode_at_load(self):
        self.run_import(FakeFetch(self.pages))
        new = ci.load_ratings_list(
            f"20-71-live-new-fixture {'ab' * 16} 20250102000000 1000903 two-way"
        )[0]
        self.entries.append(new)
        self.assertEqual(len(self.load()[1]), 2)
        new_page = player(new, series="Live", display_position="RF")
        self.pages[new["slug"]] = next_data_page(new_page)
        fetch = FakeFetch(self.pages)
        self.assertEqual(self.run_import(fetch), (3, 0))
        self.assertEqual(fetch.calls, [ci.replay_url(new)])
        records = {r["base"]: r for r in self.load()[1]}
        self.assertEqual(records[new["base"]]["mode"], "two-way")
        self.assertNotIn("mode", records[self.entries[0]["base"]])
        untrusted = dict(records[new["base"]], mode="hitter")
        self.assertEqual(ci.validate_live_record(untrusted, new)["mode"], "two-way")

    def test_missing_id_is_version_specific_and_wrong_role_is_rejected(self):
        self.run_import(FakeFetch(self.pages))
        records = self.load()[1]
        first = disc_card(901, 5, 7)
        catalog = {first["id"]: (first, False)}
        self.assertEqual(ci.merge_live_ratings(catalog, records), 1)
        wrong_role = disc_card(902, 5, 7)
        catalog = {card["id"]: (card, False) for card in (first, wrong_role)}
        before = catalog.copy()
        self.assertEqual(ci.merge_live_ratings(catalog, records), 0)
        self.assertEqual(catalog, before)

    def test_startup_applies_ratings_subset_with_cards_for_either_version(self):
        self.run_cards()
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.run_import(FakeFetch({self.entries[0]["slug"]: self.pages[self.entries[0]["slug"]]})),
                             (1, 0))
        manifest = json.loads((self.ratings_folder / "manifest.json").read_text())
        self.assertEqual(manifest["missing"], 1)
        hitter = disc_card(901, 5, 7)
        pitcher = disc_card(902, 0, 0)
        for version, rows in (("1.00", [hitter]), ("1.08", [hitter, pitcher])):
            with self.subTest(version=version):
                path = self.install / f"catalogue-{version}.json"
                path.write_text(json.dumps(rows), encoding="utf-8")
                original = path.read_bytes()
                profile_path = self.install / f"profile-{version}.json"
                with patch.object(ci, "load_ratings_list", return_value=self.entries), \
                        patch.object(show20_server, "version_paths", return_value=(profile_path, path, self.install)), \
                        patch.object(show20_server, "KeyExchange"), patch.object(show20_server, "serve") as serve, \
                        patch("sys.argv", ["server.py", "--version", version, "--import-cache", str(self.cache)]), \
                        contextlib.redirect_stdout(io.StringIO()):
                    show20_server.main()
                serve.assert_awaited_once()
                profile = serve.await_args.kwargs["profile"]
                self.assertEqual(profile.catalog[hitter["id"]][0]["rank"], "91")
                self.assertIn(ci.stand_in_id(ENTRIES[0]["uuid"]), profile.imported)
                self.assertEqual(pitcher["id"] in profile.catalog, version == "1.08")
                if version == "1.08":
                    self.assertEqual(profile.catalog[pitcher["id"]][0]["rank"], pitcher["rank"])
                self.assertEqual(path.read_bytes(), original)

    def run_cards(self):
        ci.import_cards(self.install, entries=ENTRIES, fetch=FakeFetch(self.pages), output=lambda _: None, now=lambda: NOW)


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

    def test_retry_after_supports_http_date_and_shared_cooldown(self):
        from email.utils import format_datetime

        future = NOW + datetime.timedelta(seconds=61)
        self.assertEqual(ci.retry_delay(format_datetime(future, usegmt=True), 5, now=lambda: NOW), 61)
        self.assertEqual(ci.retry_delay("not a date", 5, now=lambda: NOW), 5)
        self.assertEqual(ci.retry_delay("86400", 5), ci.MAX_RETRY_AFTER)
        far = NOW + datetime.timedelta(days=3)
        self.assertEqual(ci.retry_delay(format_datetime(far, usegmt=True), 5, now=lambda: NOW), ci.MAX_RETRY_AFTER)
        self.assertEqual(ci.retry_delay("30", 5), 30)
        fetch, _ = self.fetcher([http_error(429, "30"), b"a"])
        cooldown = ci.ArchiveBackoff()
        fetch.backoff = cooldown
        self.assertEqual(fetch(self.URL)[1], b"a")
        self.assertEqual(cooldown.until, 30)

        waited = []
        def sleep(seconds):
            waited.append(seconds)

        clock_values = iter((1, 30))
        cooldown.wait(sleep, lambda: next(clock_values))
        self.assertEqual(waited, [29])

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
            self.assertEqual(set(entry), {"id", "slug", "uuid", "capture", "base", "versions"})
            self.assertIn(entry["versions"], (("1.00", "1.08"), ("1.08",)))
        self.assertTrue(all(len(line.split()) in (4, 5) for line in ci.CARD_LIST.strip().splitlines()))
        later = [entry["slug"] for entry in entries if entry["versions"] == ("1.08",)]
        self.assertEqual(later, ["20-89-prospect-bobby-witt-jr"])
        with self.assertRaises(ValueError):
            ci.load_list(ci.CARD_LIST.strip().splitlines()[0] + " 99")
        with self.assertRaises(ValueError):
            ci.load_list(ci.CARD_LIST.strip().splitlines()[0] + " 1.08 x")
        ids = {int(ci.stand_in_id(entry["uuid"])) for entry in entries}
        self.assertEqual(len(ids), len(entries))
        self.assertTrue(all(ci.STAND_IN_BASE <= item < ci.STAND_IN_BASE + ci.STAND_IN_SPAN for item in ids))

    def test_list_versions_match_the_installed_catalogues(self):
        from cards import CATALOGUE, CATALOGUE_108
        for version, path in (("1.00", CATALOGUE), ("1.08", CATALOGUE_108)):
            if not path.exists():
                continue  # the disc catalogues are built locally and never shipped
            ids = {row.get("id") for row in json.loads(path.read_text(encoding="utf-8"))}
            for entry in ci.load_list():
                self.assertEqual(entry["base"] in ids, version in entry["versions"], (version, entry["slug"]))

    def test_content_editions_are_on_the_list(self):
        """Every imported edition that the April and May content prefers can come from the list."""
        import april_content
        import may_content
        listed = {ci.stand_in_id(entry["uuid"]): entry for entry in ci.load_list()}
        wanted = {program.edition for program in (*april_content.PLAYER_PROGRAMS.values(),
                                                   *may_content.PLAYER_PROGRAMS.values()) if program.edition}
        wanted |= {archive for program in (april_content.APRIL, may_content.MAY)
                   for _, _, archive in program.rewards if archive}
        preferred = {ci.stand_in_id(uuid) for uuid in wanted}
        for key in ("april-inning-henchmen", "april-inning-bosses", "may-inning-henchmen", "may-inning-bosses"):
            for options in BY_KEY[key]["tiers"][0]["pool"]["item_options"]:
                preferred |= {item for item in options
                              if ci.STAND_IN_BASE <= int(item) < ci.STAND_IN_BASE + ci.STAND_IN_SPAN}
        self.assertEqual(len(preferred), 14)
        self.assertLessEqual(preferred, set(listed))
        griffey = listed[ci.stand_in_id("5810733635b8629df4a4badaaef78f6c")]
        self.assertEqual((griffey["slug"], griffey["base"], griffey["versions"]),
                         ("20-84-all-star-ken-griffey-sr", 1016281, ("1.00", "1.08")))

    def test_live_list_contains_only_unique_identifying_facts(self):
        entries = ci.load_ratings_list()
        self.assertEqual(len(entries), 466)
        for entry in entries:
            self.assertEqual(set(entry) - {"mode"}, {"id", "slug", "uuid", "capture", "base"})
        lines = [line for line in ci.RATINGS_LIST.strip().splitlines() if not line.startswith("#")]
        self.assertEqual({e["base"]: e["mode"] for e in entries if "mode" in e},
                         {1016578: "two-way", 1017525: "hitter"})
        for key in ("slug", "uuid", "base"):
            self.assertEqual(len({entry[key] for entry in entries}), len(entries))
        self.assertTrue({e["uuid"] for e in entries}.isdisjoint(e["uuid"] for e in ci.load_list()))
        with self.assertRaises(ValueError):
            ci.load_ratings_list(lines[0] + " extra")
        with self.assertRaises(ValueError):
            ci.load_ratings_list(lines[0] + "\n" + lines[0])

    def test_live_list_accepts_only_the_two_optional_modes(self):
        fixture = f"20-71-live-test-fixture {'cd' * 16} 20250102000000 1000999"
        self.assertNotIn("mode", ci.load_ratings_list(fixture)[0])
        for mode in ("hitter", "two-way"):
            self.assertEqual(ci.load_ratings_list(f"# comment\n{fixture} {mode}")[0]["mode"], mode)
        for suffix in ("HITTER", "two_way", "two-way hitter", "two-way # comment"):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                ci.load_ratings_list(f"{fixture} {suffix}")

    def test_live_ids_match_installed_100_catalogue(self):
        from cards import CATALOGUE
        self.check_live_ids(CATALOGUE, 450)

    def test_live_ids_match_installed_108_catalogue(self):
        from cards import CATALOGUE_108
        self.check_live_ids(CATALOGUE_108, 466)

    def check_live_ids(self, path, expected):
        if not path.is_file():
            self.skipTest("disc catalogue is generated locally")
        ids = {row["id"]: row for row in json.loads(path.read_text(encoding="utf-8"))}
        present = [ids[entry["base"]] for entry in ci.load_ratings_list() if entry["base"] in ids]
        self.assertEqual(len(present), expected)
        self.assertTrue(all(card["series"] == "Live" and card["id"] == DISC_ITEM_OFFSET + card["roster_player_id"]
                            for card in present))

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
        self.addCleanup(remove_copies_of, self.path)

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
        self.assertEqual([group.get("texture_name") for group in groups.iter("collection_group")],
                         ["COLLECT_LIVESERIES", "COLLECT_SERIES"])
        # None of these three series has its own tile on the 1.00 disc.
        self.assertEqual({row.get("texture_name") for row in listed.iter("collection")}, {"COLLECT_LIVESERIES"})
        self.assertLessEqual(set(SERIES_ART), {label for label, _ in ci.SERIES.values()})
        self.assertLessEqual(set(SERIES_ART_108), {label for label, _ in ci.SERIES.values()})
        updated = ET.fromstring(collections(profile, "collection.view_collections", {"collection_group_id": 2},
                                            art_108=True))
        self.assertEqual({row.get("name"): row.get("texture_name") for row in updated.iter("collection")},
                         {"Faces of the Franchise": "COLLECT_FOF", "Prestige": "COLLECT_PRESTIGE",
                          "Topps Now": "COLLECT_LIVESERIES"})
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
        self.addCleanup(remove_copies_of, path)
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
