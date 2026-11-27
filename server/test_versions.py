import hashlib
import io
import json
import shutil
import struct
import unittest
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import patch

from cpu import decode_result
from dd import LocalProfile, TEAM_ID
from protocol import WireError
from rosters import prepare_rosters
from server import LocalSession, version_paths
from test_cpu import catalogue, game_data


class Show20Versions(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".version-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.addCleanup(shutil.rmtree, self.folder)

    def test_results_use_explicit_layout_and_preserve_update_word(self):
        key = str(uuid.uuid4())
        base = game_data(key, innings=1)
        updated = game_data(key, innings=1, update_word=0xfedcba98)
        expected = decode_result(base, version="1.00")
        self.assertEqual(expected["innings"], 1)
        self.assertEqual(decode_result(updated, version="1.08"), dict(expected, update_word=0xfedcba98))
        for data, other in ((base, "1.08"), (updated, "1.00")):
            with self.subTest(other=other), self.assertRaises(WireError):
                decode_result(data, version=other)

    def test_update_result_pays_once_under_separate_profile_path(self):
        with patch("server.PROFILE_DIR", self.folder), patch("server.ROSTER_CACHE", self.folder / "content"):
            base, catalogue_base, rosters_base = version_paths("1.00", "player")
            updated, catalogue_update, rosters_update = version_paths("1.08", "player")
        self.assertEqual(base, self.folder / "player.json")
        self.assertEqual(updated, self.folder / "1.08" / "player.json")
        self.assertNotEqual(catalogue_base, catalogue_update)
        self.assertEqual(rosters_update, rosters_base / "1.08")
        sentinel = b"base profile fixture"
        base.write_bytes(sentinel)
        cards = catalogue()

        def session():
            profile = LocalProfile(updated, starting_stubs=1000, starting_tickets=0, collection="all", catalog=cards)
            return LocalSession(None, 10200, profile=profile, innings=1, version="1.08", log=lambda _: None)

        def request(active, route, blob=None, **params):
            return active.service_reply(route, json.dumps(params), {"game_data": blob} if blob else {}, None)

        active = session()
        request(active, "arena_team.create", name="Update Fixture")
        request(active, "game_player.create_game_and_join_server_cpu")
        request(active, "arena_squad.get_loading_screen", home_team_id=TEAM_ID, away_team_id=1)
        key = uuid.uuid4()
        blob = game_data(str(key), innings=1, update_word=5)
        request(active, "mlb_game.create", blob)
        record = active.profile.data["cpu"]["games"][key.hex]
        self.assertTrue(record["finished"])
        self.assertEqual((record["innings"], record["stubs"], record["xp"], record["update_word"]), (1, 200, 500, 5))
        restarted = session()
        request(restarted, "mlb_game.create", blob)
        self.assertEqual(restarted.profile.wallet["stubs"], 1200)
        self.assertEqual(restarted.profile.data["cpu"]["xp"], 500)
        self.assertEqual(base.read_bytes(), sentinel)

    def test_live_rosters_use_the_selected_files(self):
        def sample(version, char):
            section = version + char
            return struct.pack("<III", *([len(section)] * 3)) + section * 3

        base, updated = self.folder / "base", self.folder / "update"
        stock, live = sample(b"LE26", b"S"), sample(b"LE26", b"L")
        for root in (base, updated):
            root.mkdir()
            (root / "ROSTER.DAT").write_bytes(stock)
            (root / "ROSTER_MTO.DAT").write_bytes(stock)
        (base / "ROSTER_LIVE.DAT").write_bytes(sample(b"LE25", b"B"))
        (updated / "ROSTER_LIVE.DAT").write_bytes(live)
        for version, root, data in (("1.00", base, stock), ("1.08", updated, live)):
            cache = self.folder / version
            replies = prepare_rosters(root, cache, version=version)
            for kind, expected_data, update_member in (
                ("LIVE_ROSTERS", data, "roster_LIVE.dat"),
                ("MTO_ROSTERS", stock, "roster_MTO.dat"),
                ("DEFAULT_ROSTERS", stock, "roster.dat"),
            ):
                with self.subTest(version=version, kind=kind):
                    meta = ET.fromstring(replies[kind]).find("content_update")
                    filename = meta.get("content_url").rsplit("/", 1)[1]
                    member = update_member if version == "1.08" else "roster.dat"
                    archive = (cache / filename).read_bytes()
                    checksum = hashlib.md5(archive, usedforsecurity=False).hexdigest()
                    self.assertEqual(filename, f"{kind}-{checksum}.zip")
                    self.assertEqual(meta.get("md5"), checksum)
                    self.assertEqual(int(meta.get("size")), len(archive))
                    with zipfile.ZipFile(io.BytesIO(archive)) as roster:
                        self.assertEqual(roster.namelist(), [member])
                        self.assertEqual(roster.read(member), expected_data)
        with self.assertRaisesRegex(ValueError, "unexpected roster section versions"):
            prepare_rosters(base, self.folder / "mismatch", version="1.08")
