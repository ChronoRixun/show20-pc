import hashlib
import shutil
import struct
import unittest
import uuid
from pathlib import Path

from cards import GROUP_SIZES, NO_PITCHES, build_catalogue, pick_squad


def field(name, size):
    return struct.pack("<22sHHHI", name.encode(), 0, 1, size, size)


def records(name, *rows):
    return struct.pack("<16sI", name.encode(), len(rows)) + b"".join(rows)


def section(tables, descriptor=b""):
    desc = b"[DESC]" + descriptor
    return struct.pack("<4sI", b"LE26", len(desc)) + desc + b"[DATA]" + tables


def player(pid, first, last, position, team, role):
    row = bytearray(300)
    struct.pack_into("<I", row, 0, 112 | (74 << 9) | (27 << 16) | (1 << 23))
    struct.pack_into("<IHH16s16s", row, 28, team | (position << 15) | (role << 21), pid, 73,
                     first.encode(), last.encode())
    return row


class CatalogueTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(__file__).resolve().parent / f".cards-test-{uuid.uuid4().hex}"
        self.folder.mkdir()
        self.addCleanup(shutil.rmtree, self.folder)
        roster = self.folder / "FRONTEND/STATS/ROSTER.DAT"
        roster.parent.mkdir(parents=True)
        group = field("PACKED_U32", 235)
        desc = struct.pack("<16sII", b"D_PLAYER_APP", len(group) + 4, 1) + group
        pitch = bytes([0, 3, 6, 255, 255, 255, 90, 75, 78, 88, 92, 70] + [21] * 18 + [0, 0])
        players = section(
            records("PLR_PROFS", player(44, "Casey", "Starter", 0, 1, 0),
                    player(54, "Casey", "Catcher", 1, 2, 7), bytes(300))
            + records("D_PLAYER_APP", bytes(235), bytes([2]) * 235, bytes(235))
            + records("PLR_ATT", bytes([0] * 3 + [91] * 20 + [0] * 13),
                      bytes([0] * 3 + [77] * 20 + [0] * 13), bytes(36))
            + records("PLR_PITCH_ATT", pitch, NO_PITCHES, NO_PITCHES), desc)
        teams = bytearray(92)
        teams[20:25] = b"Birds"
        struct.pack_into("<I", teams, 46, 1)
        team_section = section(records("D_TEAM_PROF", teams))
        spare = section(b"")
        roster.write_bytes(struct.pack("<III", len(players), len(team_section), len(spare))
                           + players + team_section + spare)

    def test_le26_ratings_pitch_and_art(self):
        art = self.folder / "PS4/UI/ART/ACTIONSHOTS/STARTER_CASEY.TX4"
        art.parent.mkdir(parents=True)
        art.touch()
        base = build_catalogue(self.folder)
        self.assertEqual([card["id"] for card in base], [1000044, 1000054])
        pitcher, hitter = base
        self.assertEqual((pitcher["rank"], pitcher["bat_hand"], pitcher["team_name"]), (91, 1, "Birds"))
        self.assertEqual((pitcher["display_position"], pitcher["stamina"]), ("SP", 90))
        self.assertEqual(pitcher["actionshot_handle"], "STARTER_CASEY")
        self.assertEqual(hitter["actionshot_handle"], "ACTIONGENERIC")
        self.assertEqual(pitcher["player_attributes"].split("|")[1], "0,3,6,255,255,255")
        self.assertEqual(hitter["player_attributes"].split("|")[1], "255,255,255,255,255,255")
        self.assertEqual(hitter["player_appearances"].split(",")[:4], ["2"] * 4)

    def test_actionshot_handle_leaves_native_suffix_to_renderer(self):
        art = self.folder / "PS4/UI/ART/ACTIONSHOTS/STARTER_CASEYL.TX4"
        art.parent.mkdir(parents=True)
        art.touch()
        tune = self.folder / "PS4/CHARACTERS/MASTERFILES/PLAYERTUNE.BIN"
        tune.parent.mkdir(parents=True)
        tune.write_bytes(struct.pack("<72xHcx", 44, b"L"))
        pitcher = build_catalogue(self.folder)[0]
        self.assertEqual(pitcher["actionshot_handle"], "STARTER_CASEY")
        self.assertEqual(pitcher["_source"]["actionshot_asset"], "STARTER_CASEYL")
        self.assertEqual(pitcher["has_actionshot"], "true")

    def test_update_catalogue_uses_its_roster_and_inherits_base_art(self):
        base_art = self.folder / "PS4/UI/ART/ACTIONSHOTS/CATCHER_CASEY.TX4"
        base_art.parent.mkdir(parents=True)
        base_art.touch()
        update = self.folder / "update"
        relative_roster = "FRONTEND/STATS/ROSTER.DAT"
        updated_roster = update / relative_roster
        updated_roster.parent.mkdir(parents=True)
        base_roster = (self.folder / relative_roster).read_bytes()
        updated_roster.write_bytes(base_roster.replace(
            player(44, "Casey", "Starter", 0, 1, 0), player(78, "Casey", "Starter", 0, 1, 0)))
        cover = update / "PS4/UI/ART/ACTIONSHOTS/STARTER_CASEY.TX4"
        cover.parent.mkdir(parents=True)
        cover.touch()

        base = build_catalogue(self.folder)
        patched = build_catalogue(self.folder, update=update)
        self.assertEqual([r["roster_player_id"] for r in base], [44, 54])
        self.assertEqual([r["roster_player_id"] for r in patched], [78, 54])
        self.assertEqual([r["actionshot_handle"] for r in patched], ["STARTER_CASEY", "CATCHER_CASEY"])
        self.assertTrue(all(row["_source"]["game_version"] == "1.08" for row in patched))
        self.assertEqual((self.folder / relative_roster).read_bytes(), base_roster)

    def test_market_metadata_merges_with_verified_item_bytes(self):
        archive = self.folder / "archive"
        item = "b652a8c99c09481e897c8425e649ebda"
        detail = archive / "items" / f"items_{item}__20210101.html"
        listing = archive / "community_market" / "community_market__20210101.html"
        detail.parent.mkdir(parents=True)
        listing.parent.mkdir()
        detail.write_text(
            "<span class='mlb20-card-firstname'>Casey</span><span class='mlb20-card-lastname'>Starter</span>"
            "<span class='mlb20-card-position'>SP</span><span class='mlb20-card-rarity'>97</span>"
            "<span class='mlb20-card-hands'>L/R</span><div class='mlb20-card-series-year'>2020</div>"
            "<div class='player-attr-name player-attr-name-red'>STA</div><div class='player-attr-number'>95</div>",
            encoding="utf-8")
        listing.write_text(
            """<select name="series_id"><option value="10018">Finest</option></select>
            <select name="team_id"><option value="1">Birds</option></select>
            <tr><td></td><td><a href='/items/""" + item + """'>Casey Starter</a></td>
            <td><img src='shield-diamond.png'>96</td><td>0</td><td>0</td>
            <td>Finest</td><td>Flashback</td><td>Birds</td><td>SP</td></tr>""", encoding="utf-8")
        manifest = "file\tsha256\n" + "".join(
            f"{p.relative_to(archive).as_posix()}\t{hashlib.sha256(p.read_bytes()).hexdigest()}\n"
            for p in (detail, listing))
        (archive / "manifest.tsv").write_text(manifest, encoding="utf-8")
        special = build_catalogue(self.folder, archive)[-1]
        self.assertEqual((special["uuid"], special["roster_player_id"], special["rank"]), (item, 44, 97))
        self.assertEqual((special["series_id"], special["series_year"], special["rarity_id"]), (10018, 2020, 4))
        self.assertEqual(special["player_attributes"].split("|")[2].split(",")[0], "95")
        self.assertIn("stamina", special["_source"]["official_fields"])
        self.assertEqual(special["_source"]["official_listing"], listing.relative_to(archive).as_posix())
        detail.write_text("changed", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "hash mismatch"):
            build_catalogue(self.folder, archive)

    def test_selection_requires_complete_legal_squad(self):
        positions = [(n, 7) for n in range(1, 9)] + [(1, 7)] + [(8, 7)] * 4 + [(0, 0)] * 5
        positions += [(0, 1)] * 7 + [(0, 2)]
        cards = [dict(id=i, roster_player_id=i, position=pos, role=role, rank=75)
                 for i, (pos, role) in enumerate(positions, 1)]
        alt = dict(cards[0], id=100, rank=99)
        squad = pick_squad(cards + [alt])
        self.assertEqual({group: len(rows) for group, rows in squad.items()}, GROUP_SIZES)
        self.assertEqual(squad["lineup"][0], ["100", 1])
        self.assertEqual(squad["bench"][0], ["9", 1])
        self.assertIsNone(pick_squad(cards[:-2]))
