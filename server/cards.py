"""Build a local Show 20 catalogue from its roster and archived item pages."""

import argparse
import csv
import hashlib
import html
import json
import re
import struct
import unicodedata
import uuid
from collections import defaultdict
from pathlib import Path


CATALOGUE = Path(__file__).resolve().parent / "catalogue-local.json"
CATALOGUE_108 = CATALOGUE.with_name("catalogue-108.json")
DISC_ITEM_OFFSET = 1_000_000
POSITIONS = ("P", "C", "1B", "2B", "3B", "SS", "LF", "CF", "RF", "DH")
PITCH_ROLES = ("SP", "RP", "CP")
HANDS = ("R", "L", "S", "R")
GROUP_SIZES = {"lineup": 9, "bench": 4, "starters": 5, "relief": 8}
PITCHER_RATINGS = ("stamina", "pitching_clutch", "hits_per_bf", "hr_per_bf", "k_per_bf", "bb_per_bf")
NO_PITCHES = bytes([255] * 6 + [0] * 26)
RATINGS = (
    "rank", "contact_left", "contact_right", "power_left", "power_right", "batting_clutch",
    "bunting_ability", "drag_bunting_ability", "plate_vision", "plate_discipline", "potential",
    "durability", "speed", "baserunning_ability", "baserunning_aggression", "arm_strength",
    "arm_accuracy", "fielding_ability", "reaction_time", "blocking",
)
PAGE_RATINGS = {
    "CON L": "contact_left", "CON R": "contact_right", "PWR L": "power_left", "PWR R": "power_right",
    "CLU": "batting_clutch", "BNT": "bunting_ability", "DRG BNT": "drag_bunting_ability",
    "VIS": "plate_vision", "DISC": "plate_discipline", "DUR": "durability", "SPD": "speed",
    "STL": "baserunning_ability", "BR AGG": "baserunning_aggression", "ARM STR": "arm_strength",
    "ARM ACC": "arm_accuracy", "FLD": "fielding_ability", "REAC": "reaction_time", "BLK": "blocking",
    "STA": "stamina", "H/9": "hits_per_bf", "HR/9": "hr_per_bf", "K/9": "k_per_bf",
    "BB/9": "bb_per_bf", "PCLT": "pitching_clutch", "VEL": "pitch_velocity",
    "CTRL": "pitch_control", "BRK": "pitch_movement",
}
RARITY = {"common": 0, "bronze": 1, "silver": 2, "gold": 3, "diamond": 4}
STANCE = (
    "hand_offset_x", "hand_offset_y", "hand_offset_z", "hand_rot_z", "hand_waggle_rot_z",
    "back_elbow_offset_y", "front_elbow_offset_y", "hips_offset_x", "hips_offset_y",
    "hips_offset_z", "forward_foot_offset_x", "forward_foot_offset_z",
)


def disc_text(data):
    return data.split(b"\0", 1)[0].decode("latin-1").strip()


def normalized(text):
    text = unicodedata.normalize("NFKD", text).upper().replace(" JR.", " JR")
    return "".join(char for char in text if char in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")


def roster_sections(path):
    data = path.read_bytes()
    if len(data) < 12:
        raise ValueError("short roster bundle")
    a, b, c = struct.unpack_from("<III", data)
    if min(a, b, c) < 14 or a + b + c + 12 != len(data):
        raise ValueError("invalid roster bundle sizes")
    sections = (data[12:12 + a], data[12 + a:12 + a + b], data[12 + a + b:])
    for section in sections:
        mark = 8 + struct.unpack_from("<I", section, 4)[0]
        if section[:4] != b"LE26" or section[8:14] != b"[DESC]" or section[mark:mark + 6] != b"[DATA]":
            raise ValueError("expected LE26 roster sections with descriptor and data markers")
    return sections


def table(data, name, stride, start=None):
    data_start = 14 + struct.unpack_from("<I", data, 4)[0]
    mark = name.encode("ascii").ljust(16, b"\0")
    offset = data.find(mark, data_start) if start is None else start
    if offset < data_start or data[offset:offset + 16] != mark:
        raise ValueError(f"missing {name} roster table")
    count = struct.unpack_from("<I", data, offset + 16)[0]
    pos = offset + 20
    end = pos + count * stride
    if end > len(data):
        raise ValueError(f"{name} roster table overruns its section")
    return [data[i:i + stride] for i in range(pos, end, stride)], end


def descriptor(data, name):
    mark = name.encode("ascii").ljust(16, b"\0")
    stop = 8 + struct.unpack_from("<I", data, 4)[0]
    offset = data.find(mark, 14, stop)
    if offset < 0:
        raise ValueError(f"missing descriptor for {name}")
    size, count = struct.unpack_from("<II", data, offset + 16)
    start = offset + 24
    if size != count * 32 + 4 or start + count * 32 > stop:
        raise ValueError(f"invalid field descriptor for {name}")
    fields = []
    pos = 0
    for index in range(count):
        at = start + index * 32
        _, width, elements, total = struct.unpack_from("<HHHI", data, at + 22)
        if width not in (1, 2, 4) or width * elements != total:
            raise ValueError(f"invalid element width for {name}")
        fields.append((disc_text(data[at:at + 22]), pos, width, elements))
        pos += total
    return fields, pos


def game_file(game, update, relative):
    if update is not None and (update / relative).is_file():
        return update / relative
    return game / relative


def art_index(game, update=None):
    layers = (game, update) if update is not None else (game,)
    shots = {file.stem.upper(): file.stem for layer in layers
             for file in (layer / "PS4/UI/ART/ACTIONSHOTS").glob("*.TX4")}
    mugs = {file.stem.upper(): file.stem for layer in layers
            for file in (layer / "PS4/UI/ART/MUGS").glob("*/*.TX4")}
    aliases = {}
    path = game_file(game, update, "PS4/CHARACTERS/ASSETNAMES.CSV")
    if path.is_file():
        with path.open(encoding="latin-1", newline="") as stream:
            for row in csv.DictReader(line for line in stream if not line.startswith("#")):
                if row.get("player_id", "").isdigit() and row.get("assetname"):
                    aliases[int(row["player_id"])] = row["assetname"]
    suffixes = {}
    tune = game_file(game, update, "PS4/CHARACTERS/MASTERFILES/PLAYERTUNE.BIN")
    if tune.is_file():
        for player_id, suffix in struct.iter_unpack("<72xHcx", tune.read_bytes()):
            if suffix != b"0" and suffix.isalnum():
                suffixes[player_id] = suffix.decode("ascii").upper()
    return shots, mugs, aliases, suffixes


def fallback_rarity(rank):
    return 4 if rank >= 85 else 3 if rank >= 80 else 2 if rank >= 75 else 1 if rank >= 65 else 0


def pack_ratings(card, pitch=NO_PITCHES):
    card["ovr"] = card["rank"]
    card["original_rank"] = card["rank"]
    card["attribute_names"] = "PLR_ATTRIBUTES|PITCH_TYPES|PITCHER_ATTS"
    groups = ([card[key] for key in RATINGS], pitch[:6], [card[key] for key in PITCHER_RATINGS] + list(pitch[12:30]))
    card["player_attributes"] = "|".join(",".join(map(str, group)) for group in groups)
    card["hitting_durability"] = card["fielding_durability"] = card["durability"]


def disc_cards(game, update=None):
    p, t, _ = roster_sections(game_file(game, update, "FRONTEND/STATS/ROSTER.DAT"))
    profiles, end = table(p, "PLR_PROFS", 300)
    looks, end = table(p, "D_PLAYER_APP", 235, end)
    ratings, end = table(p, "PLR_ATT", 36, end)
    pitches, _ = table(p, "PLR_PITCH_ATT", 32, end)
    teams, _ = table(t, "D_TEAM_PROF", 92)
    if len(profiles) != len(looks) or len(profiles) != len(ratings):
        raise ValueError("player, appearance and rating counts disagree")
    team_names = {int.from_bytes(row[46:50], "little"): disc_text(row[20:40]) for row in teams}
    team_names[511] = "Free Agents"
    fields, size = descriptor(p, "D_PLAYER_APP")
    if size != 235:
        raise ValueError("unexpected LE26 appearance width")
    appearance_names = "|".join(field[0] for field in fields)
    shots, mugs, aliases, suffixes = art_index(game, update)
    layers = (game, update) if update is not None else (game,)
    collection_art = {file.stem for layer in layers for file in (layer / "PS4/LIVECONTENT").glob("COLLECT_*.TX4")}
    cards = {}
    primary = {}
    pitcher_rows = iter(pitches)
    for index, (row, face, stats) in enumerate(zip(profiles, looks, ratings)):
        pid, first_id = struct.unpack_from("<HH", row, 32)
        first, last = disc_text(row[36:52]), disc_text(row[52:68])
        team_word = int.from_bytes(row[28:32], "little")
        team, pos, role = team_word & 511, (team_word >> 15) & 63, (team_word >> 21) & 7
        pitch = next(pitcher_rows, None) if not pos else NO_PITCHES
        if pitch is None or (pos == 0 and (pitch == NO_PITCHES) != (pid == 0)):
            raise ValueError("LE26 pitcher records are out of order")
        if not pid or not first or not last:
            continue
        info = int.from_bytes(row[:8], "little")
        flags = int.from_bytes(row[8:16], "little")
        uniform = int.from_bytes(row[16:24], "little")
        if pos >= len(POSITIONS) or (pos == 0 and role >= len(PITCH_ROLES)):
            continue
        key = (team < 30, bool(int.from_bytes(row[81:85], "little")), stats[3], -index)
        if pid in primary and key <= primary[pid]:
            continue
        primary[pid] = key
        rank = stats[3]
        display = POSITIONS[pos] if pos else PITCH_ROLES[role]
        stem = normalized(last) + "_" + normalized(first)
        alias = aliases.get(pid, stem).upper()
        suffix = suffixes.get(pid, "")
        shot = next((shots[key] for key in (alias, stem + suffix)
                     if key.endswith(suffix) and key in shots), "ACTIONGENERIC")
        # The base card renderer appends the PlayerTune suffix itself.
        wire_shot = shot.removesuffix(suffix) if shot != "ACTIONGENERIC" else shot
        mug = mugs.get(alias, mugs.get(stem, ""))
        secondary = [name for slot, name in enumerate(POSITIONS[1:9]) if uniform & (1 << (21 + slot))]
        attrs = dict(zip(RATINGS, stats[3:23]))
        team_name = team_names.get(team, "")
        tile = "COLLECT_" + normalized(team_name)
        flag_record = row.find(b"D_PLYR_FLAGS\0")
        legend = team in (32, 33, 34) or (
            flag_record >= 0 and bool(int.from_bytes(row[flag_record + 20:flag_record + 24], "little") & (1 << 18))
        )
        series = "Disc Legends" if legend else "Live"
        attrs.update(
            id=DISC_ITEM_OFFSET + pid, roster_player_id=pid,
            uuid=uuid.uuid5(uuid.NAMESPACE_OID, f"show20-live:{pid}").hex,
            name=f"{first} {last}", first_name=first, last_name=last, first_name_id=first_id, last_name_id=0,
            team_id=team, team_name=team_name, origin_team_id=team,
            collection_texture=tile if tile in collection_art else "COLLECT_LIVESERIES",
            position=pos, display_position=display, role=role, rarity_id=fallback_rarity(rank),
            series_id=0 if legend else 1337, series=series, series_name=series, type_id=0,
            bat_hand=(info >> 23) & 3, throw_hand=team_word >> 30, weight=info & 255,
            height=(info >> 9) & 127, age=(info >> 16) & 127, ethnicity=(info >> 25) & 7,
            jersey_number=uniform & 127, original_jersey_number=(uniform >> 7) & 127,
            birthplace=(int.from_bytes(row[24:28], "little") >> 14) & 127,
            years_pro=(flags >> 26) & 63, mlb_service_years=(info >> 42) & 63, mlb_service_days=row[76],
            player_icon=(flags >> 37) & 31, has_actionshot="true" if shot != "ACTIONGENERIC" else "false",
            actionshot_handle=wire_shot, mugshot_handle=mug, i_am_legend="true" if legend else "false",
            display_secondary_positions=",".join(secondary), border_style=0,
            appearance_names=appearance_names, stat_names="ENERGY", player_stats="255",
            _source={"base": "LE26 ROSTER.DAT", "player_id": pid, "roster_ordinal": index,
                     "actionshot_asset": shot, "actionshot_suffix": suffix,
                     "derived": ["id", "uuid", "rarity_id", "series_id", "series", "actionshot_handle"]},
        )
        attrs["actionshot_id"] = attrs["id"]
        for slot, name in enumerate(POSITIONS[1:9]):
            attrs["secondary_pos_" + name.lower()] = "true" if name in secondary else "false"
        for slot, name in enumerate(("walkup", "take_pitch_strike", "practice_swing", "stride", "take_pitch", "miss")):
            attrs[f"anim_{name}"] = (uniform >> (32 + 4 * slot)) & 15
        anim = row.find(b"D_PLYR_ANIMS\0")
        block = row[anim + 20:anim + 28] if anim >= 0 else bytes(8)
        for name, value in zip(("batting_style", "home_run_celeb", "pitching_style", "homerun_left", "homerun_right"),
                               struct.unpack("<3H2B", block)):
            attrs[f"anim_{name}"] = value
        attrs["anim_follow_through"] = (flags >> 13) & 15
        stance = row.find(b"D_STANCE_DATA\0")
        for slot, name in enumerate(STANCE):
            attrs["bs_" + name] = row[stance + 20 + slot] if stance >= 0 else 0
        attrs["player_appearances"] = "|".join(
            ",".join(str(int.from_bytes(face[pos + i * width:pos + (i + 1) * width], "little"))
                     for i in range(count)) for _, pos, width, count in fields
        )
        attrs.update(zip(PITCHER_RATINGS, pitch[6:12]))
        # The first pitch's bytes are used when the site has no aggregate comparison ratings.
        attrs["pitch_control"], attrs["pitch_velocity"], attrs["pitch_movement"] = (pitch[i] for i in (12, 18, 24))
        pack_ratings(attrs, pitch)
        cards[pid] = attrs
    if any(pitch != NO_PITCHES for pitch in pitcher_rows):
        raise ValueError("unexpected active pitchers after the last roster player")
    return list(cards.values())


def archived_pages(archive, directory, manifest):
    paths = sorted((archive / directory).glob("*.html"),
                   key=lambda path: path.stem.rsplit("__", 1)[-1], reverse=True)
    for path in paths:
        key = path.relative_to(archive).as_posix()
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != manifest.get(key):
            raise ValueError(f"archive hash mismatch or missing entry: {key}")
        yield key, payload.decode("utf-8", errors="replace")


def market_data(pages):
    result = {"series_id": {"LIVE": 1337, "LIVESERIES": 1337}, "rarity_id": RARITY.copy(), "team_id": {}}
    listings = {}
    for key, page in pages:
        for kind, options in re.findall(
            r'<select\b[^>]*\bname=["\'](series_id|rarity_id|team_id)["\'][^>]*>(.*?)</select>', page, re.S
        ):
            for value, text in re.findall(r'<option\b[^>]*\bvalue=["\'](-?\d+)["\'][^>]*>([^<]+)', options):
                label = html.unescape(text)
                result[kind].setdefault(label.lower() if kind == "rarity_id" else normalized(label), int(value))
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", page, re.S):
            cells = re.findall(r"<td\b[^>]*>(.*?)</td>", row, re.S)
            if len(cells) != 9:
                continue
            item = re.search(r"/items/([0-9a-f]{32})", cells[1])
            if not item:
                continue
            texts = [html.unescape(re.sub(r"<[^>]*>", "", cell)).strip() for cell in cells]
            if texts[-1] not in POSITIONS[1:] + PITCH_ROLES or not texts[2].isdigit():
                continue
            shield = re.search(r"shield-(common|bronze|silver|gold|diamond)\.png", cells[2])
            listings.setdefault(item[1], (key, texts[1], texts[2], *texts[5:9], shield[1] if shield else ""))
    return result, listings


def on_page(page, name):
    found = re.search(r'<(?:span|div)\b[^>]*class=["\'][^"\']*\bmlb20-card-' + name +
                      r'(?=[\s"\'])[^"\']*["\'][^>]*>([^<]*)<', page)
    return html.unescape(found[1]).strip() if found else ""


def official_cards(base, archive):
    lookup = defaultdict(list)
    for card in base:
        lookup[normalized(card["name"])].append(card)
    with (archive / "manifest.tsv").open(encoding="utf-8-sig", newline="") as stream:
        manifest = {row["file"]: row["sha256"] for row in csv.DictReader(stream, delimiter="\t")}
    ids, listings = market_data(archived_pages(archive, "community_market", manifest))
    details = {}
    for key, page in archived_pages(archive, "items", manifest):
        match = re.search(r"items_([0-9a-f]{32})__", key)
        if match and on_page(page, "firstname") and on_page(page, "lastname") and on_page(page, "rarity").isdigit():
            details.setdefault(match[1], (key, page))
    numeric = {card["id"] for card in base}
    out = []
    for item in sorted(details.keys() | listings.keys()):
        detail_path, page = details.get(item, ("", ""))
        market_path, name, rank, series, card_set, team_name, position, rarity = listings.get(item, ("",) * 8)
        if page:
            name = on_page(page, "firstname") + " " + on_page(page, "lastname")
            rank = on_page(page, "rarity")
            series = on_page(page, "series") or series
            team_name = on_page(page, "teamname") or team_name
            position = on_page(page, "position") or position
            shield = re.search(r"shield-(common|bronze|silver|gold|diamond)\.png", page)
            if shield:
                rarity = shield[1]
        if not rank.isascii() or not rank.isdigit() or not 1 <= int(rank) <= 99:
            continue
        candidates = lookup[normalized(name)]
        team = ids["team_id"].get(normalized(team_name))
        if team == -1:
            team = 511
        if len(candidates) > 1:
            candidates = [card for card in candidates if card["team_id"] == team]
        if len(candidates) != 1:
            continue
        original = candidates[0]
        if position not in POSITIONS[1:] + PITCH_ROLES or (position in PITCH_ROLES) != (original["position"] == 0):
            continue
        card = original.copy()
        item_id = 2_000_000 + int(item[:8], 16) % 1_000_000_000
        if item_id in numeric:
            raise ValueError("local archived item ID collision")
        numeric.add(item_id)
        series_id = ids["series_id"].get(normalized(series), 0)
        series = "Live" if series_id == 1337 else series if series_id else "Archived"
        card.update(id=item_id, uuid=item, rank=int(rank), series=series, series_name=series,
                    series_id=series_id, display_position=position, actionshot_id=item_id)
        official = {"uuid", "rank", "display_position"}
        if series_id:
            official.update(("series", "series_id"))
        if team is not None and team >= 0:
            card.update(team_id=team, team_name=team_name)
            official.update(("team_id", "team_name"))
        year = on_page(page, "series-year")
        if year.isascii() and year.isdigit():
            card["series_year"] = int(year)
            official.add("series_year")
        if card_set:
            card["set_name"] = card_set
            card["i_am_legend"] = "true" if card_set == "Legend" else "false"
            official.update(("set_name", "i_am_legend"))
        if position in PITCH_ROLES:
            card.update(position=0, role=PITCH_ROLES.index(position))
        else:
            card.update(position=POSITIONS.index(position), role=7)
        hands = on_page(page, "hands").split("/")
        if len(hands) == 2 and all(hand in HANDS for hand in hands):
            card.update(bat_hand=HANDS.index(hands[0]), throw_hand=HANDS.index(hands[1]))
            official.update(("bat_hand", "throw_hand"))
        card["rarity_id"] = ids["rarity_id"].get(rarity, fallback_rarity(int(rank)))
        if rarity:
            official.add("rarity_id")
        for label, digits in re.findall(
            r'class=["\']player-attr-name[^"\']*["\']>([^<]+)</div>\s*'
            r'<div class=["\']player-attr-number["\']>([0-9]+)</div>', page
        ):
            field = PAGE_RATINGS.get(html.unescape(label).strip())
            if field and 0 <= int(digits) <= 125:
                card[field] = int(digits)
                official.add(field)
        _, pitch_types, pitcher_ratings = original["player_attributes"].split("|")
        pack_ratings(card, bytes(int(value) for value in (pitch_types + "," + pitcher_ratings).split(",")))
        card["_source"] = dict(original["_source"], official_page=detail_path, official_listing=market_path,
                               official_fields=sorted(official))
        out.append(card)
    return out


def pick_squad(cards, *, stock_club=False):
    """Select eight fielders, a DH, a bench and a pitching staff."""
    pool = sorted(cards, key=lambda card: (-int(card.get("rank", card.get("ovr", 0))), int(card["id"])))
    used = set()

    def take(predicate, count=1):
        group = []
        for card in pool:
            if len(group) == count:
                break
            pid = int(card["roster_player_id"])
            if pid not in used and predicate(card):
                used.add(pid)
                group.append([str(card["id"]), int(card["position"])])
        return group

    lineup = []
    for slot in range(1, 9):
        lineup.extend(take(lambda card: int(card["position"]) == slot))
    if stock_club:
        present = {position for _, position in lineup}
        for position in sorted(set(range(1, 9)) - present):
            secondary = take(lambda card: int(card["position"]) != 0
                             and POSITIONS[position] in card.get("display_secondary_positions", "").split(","))
            replacement = secondary or take(lambda card: int(card["position"]) != 0 and int(card["position"]) != 1)
            if replacement:
                lineup.append([replacement[0][0], position])
        lineup.sort(key=lambda slot: slot[1])
    bench = take(lambda card: int(card["position"]) == 1)
    dh = take(lambda card: int(card["position"]) != 0)
    if dh:
        lineup.append([dh[0][0], 9])
    bench += take(lambda card: int(card["position"]) != 0, GROUP_SIZES["bench"] - len(bench))
    starters = take(lambda card: int(card["position"]) == 0 and int(card.get("role", 0)) == 0, GROUP_SIZES["starters"])
    closer = take(lambda card: int(card["position"]) == 0 and int(card.get("role", 0)) == 2)
    relief = take(lambda card: int(card["position"]) == 0 and int(card.get("role", 0)) in (1, 2),
                  GROUP_SIZES["relief"] - len(closer)) + closer
    groups = {"lineup": lineup, "bench": bench, "starters": starters, "relief": relief}
    return groups if all(len(groups[group]) == size for group, size in GROUP_SIZES.items()) else None


def build_catalogue(game, archive=None, *, update=None):
    base = disc_cards(game, update)
    cards = base + (official_cards(base, archive) if archive else [])
    squad = pick_squad(card for card in base if card["series"] == "Live")
    starter = {int(item) for slots in squad.values() for item, _ in slots} if squad else set()
    mlb_clubs = defaultdict(dict)
    for card in cards:
        if 0 <= card["team_id"] < 30:
            mlb_clubs[card["roster_player_id"]][card["team_id"]] = card["team_name"]
    for card in cards:
        card["starter"] = card["id"] in starter
        if update is not None:
            card["_source"]["game_version"] = "1.08"
        clubs = mlb_clubs[card["roster_player_id"]]
        if (card["team_id"] >= 30 and len(clubs) == 1
                and "team_id" not in card["_source"].get("official_fields", ())):
            card["card_team_id"], card["card_team_name"] = next(iter(clubs.items()))
    return cards


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--game", type=Path, required=True)
    parser.add_argument("--archive", type=Path)
    parser.add_argument("--update", type=Path, help="extracted 1.08 layer above the base game")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if args.update is not None and not (args.update / "FRONTEND/STATS/ROSTER.DAT").is_file():
        parser.error("--update must contain FRONTEND/STATS/ROSTER.DAT")
    cards = build_catalogue(args.game, args.archive, update=args.update)
    output = args.out or (CATALOGUE_108 if args.update is not None else CATALOGUE)
    with output.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(cards, stream, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        stream.write("\n")
    archived = sum("official_page" in card["_source"] for card in cards)
    print(f"{len(cards) - archived} disc cards, {archived} archived variants, "
          f"{sum(card['starter'] for card in cards)} marked starter cards")


if __name__ == "__main__":
    main()
