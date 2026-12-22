"""Persistent local Diamond Dynasty entry state and Show 20 reply shapes."""

import base64
import copy
import json
import math
import os
import re
import shutil
import time
import uuid
import xml.etree.ElementTree as ET
from collections import defaultdict
from dataclasses import dataclass

from cards import DISC_ITEM_OFFSET, GROUP_SIZES, HANDS, PITCHER_RATINGS, POSITIONS, RATINGS, pack_ratings, pick_squad
from collection_content import CLUB_REWARDS, DIVISIONS, LEAGUE_REWARDS, MLB_REWARD
from moment_content import GRANDERSON_CARD

TEAM_ID = 10001
NO_DH_GROUP_SIZES = dict(GROUP_SIZES, lineup=8, bench=5)
DH_SQUAD_GROUP_SIZES = dict(GROUP_SIZES, bench=5)
FIELD_POSITIONS = POSITIONS[1:9]
# Another program (cloud sync, backup, an editor) can hold the profile open for a moment; Windows then
# refuses to replace it. Saving retries for this long before it gives up and keeps the old state.
SAVE_RETRY_SECONDS = 2.0
# Earlier profile states kept next to it (player.json.bak1 is the newest). A damaged profile at start
# falls back to the newest one that loads.
PROFILE_BACKUPS = 3
PROFILE_NAME = re.compile(r"[a-zA-Z0-9_-]{1,40}\Z")
ATTRIBUTE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
UNIFORM_ATTRIBUTE = re.compile(r"uniform_[a-z0-9_]{1,55}\Z")
TEAM_TEXT = {"name", "location", "abbreviation"}
TEAM_NUMBERS = {
    "audio_comm_name", "audio_comm_location", "logo_id", "logo_version",
    "stadium_id", "home_stadium_id", "home_uniform_id", "away_uniform_id",
    "home_uniform_team_id", "away_uniform_team_id",
} | {f"{color}_{part}" for color in ("primary", "secondary", "tertiary")
     for part in ("hue", "saturation", "brightness")}


class DDRequestError(ValueError):
    pass


def bounded_int(value, limit=0x7fffffff, *, minimum=0):
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("expected an integer")
    number = int(value)
    if not minimum <= number <= limit:
        raise ValueError("integer out of range")
    return number


def xml_text(text, limit=4096):
    if not isinstance(text, str) or len(text) > limit:
        raise ValueError("invalid text length")
    if any(ord(c) < 32 or 0xD800 <= ord(c) <= 0xDFFF or c in "\ufffe\uffff" for c in text):
        raise ValueError("invalid XML text")
    return text


def granderson_disc(catalog):
    """Find the disc roster record that backs the local Granderson reward."""
    entry = catalog.get(str(DISC_ITEM_OFFSET + 3370))
    if entry is not None:
        card, _ = entry
        if card.get("roster_player_id") == "3370" and card.get("name") == "Curtis Granderson":
            return card
    return None


def _add_granderson_reward(catalog):
    if GRANDERSON_CARD in catalog:
        return
    base = granderson_disc(catalog)
    if base is None or not all(field in base for field in ("potential", "blocking", *PITCHER_RATINGS)):
        return
    # INFERRED local stand-in for the historical Diamond reward. Use the disc
    # player's appearance and the 96 OVR Archived edition's identity and ratings
    # from archived item page be8eca3856293b0591f6240af2b62091.
    card = dict(base, id=GRANDERSON_CARD, uuid="be8eca3856293b0591f6240af2b62091",
                actionshot_id=GRANDERSON_CARD, rank=96, rarity_id=4, team_id=7, team_name="Tigers",
                position=7, display_position="CF", series_id=0, series="Archived", series_name="Archived",
                contact_left=65, contact_right=111, power_left=75, power_right=100, batting_clutch=93,
                bunting_ability=51, drag_bunting_ability=44, plate_vision=76, plate_discipline=88,
                durability=97, speed=86, baserunning_ability=79, baserunning_aggression=71,
                arm_strength=78, arm_accuracy=81, fielding_ability=86, reaction_time=85)
    card.pop("card_team_id", None)
    card.pop("card_team_name", None)
    pack_ratings(card)
    catalog[GRANDERSON_CARD] = ({key: str(value) for key, value in card.items()}, False)


def load_catalog(path):
    """Read local card records with numeric item and roster IDs."""
    if path is None:
        return {}
    records = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(records, list) or len(records) > 20000:
        raise ValueError("card catalogue must be an array of at most 20000 records")
    catalog = {}
    for row in records:
        if not isinstance(row, dict) or len(row) > 128:
            raise ValueError("invalid card record")
        attrs = {}
        for key, value in row.items():
            if key == "_source":
                continue
            if key == "starter":
                if type(value) is not bool:
                    raise ValueError("starter must be a Boolean")
                continue
            if not ATTRIBUTE.fullmatch(key) or not isinstance(value, (str, int, float)):
                raise ValueError("invalid card attribute")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("invalid card number")
            attrs[key] = xml_text(str(value), 4096 if key in DETAIL_FIELDS else 256)
        for field, bound in (("id", 0x7fffffff), ("roster_player_id", 0x7fffffff),
                             ("team_id", 0x7fffffff), ("position", 9), ("rarity_id", 4)):
            if field not in row:
                raise ValueError(f"card record is missing {field}")
            attrs[field] = str(bounded_int(row[field], bound))
        if attrs["id"] == "0" or attrs["id"] in catalog:
            raise ValueError("invalid or duplicate card ID")
        catalog[attrs["id"]] = (attrs, row.get("starter", False))
    _add_granderson_reward(catalog)
    return catalog


def backup_path(path, number):
    return path.with_name(f"{path.name}.bak{number}")


def replace_when_free(source, target):
    """Path.replace, retried while another program holds the target open (Windows: PermissionError)."""
    deadline = time.monotonic() + SAVE_RETRY_SECONDS
    delay = 0.05
    while True:
        try:
            source.replace(target)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.25)


def write_durably(target, write):
    """Write a new version of target: write(stream) fills a temporary file next to it, which is flushed to disk
    and then swapped in. Until the swap the old target stays as it was; there is never a moment without it."""
    part = target.with_name(f".{target.name}.{uuid.uuid4().hex}.part")
    try:
        with part.open("xb") as out:
            write(out)
            out.flush()
            os.fsync(out.fileno())
        replace_when_free(part, target)
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass  # A leftover temporary file is harmless; the swap already decided the outcome.


class LocalProfile:
    def __init__(self, path, *, starting_stubs, starting_tickets, collection, catalog, imported=None):
        self.path = path
        self.catalog = catalog
        # Item id -> provenance of INFERRED stand-ins merged from an import (card_import.py).
        self.imported = imported or {}
        self.collection = collection
        self.data = None
        if path.exists():
            self.data = self.load_or_recover(path, catalog)
            state = copy.deepcopy(self.data)
        else:
            self.set_aside_old_backups()
            state = {
                "schema": 1, "team": None, "wallet": {"stubs": starting_stubs, "tickets": starting_tickets},
                "inventory": {}, "squad_name": "Squad 1",
            }
        self.grant_cards(state)
        self.repair_converted_relievers(state)
        self.save(state)

    @classmethod
    def load_or_recover(cls, path, catalog):
        """The saved state. If the file cannot be read as JSON at all (empty or cut short, for example after a
        power loss), the newest backup that loads, copied back in its place. A file that reads but fails
        validation is not replaced: the cause may be a changed card catalogue, and an older backup would
        silently drop progress."""
        def read(source):
            state = json.loads(source.read_text(encoding="utf-8"))
            cls.validate(state, catalog)
            return state
        try:
            return read(path)
        except (json.JSONDecodeError, UnicodeDecodeError) as damage:
            for number in range(1, PROFILE_BACKUPS + 1):
                backup = backup_path(path, number)
                try:
                    state = read(backup)
                except (OSError, ValueError, RecursionError, UnicodeDecodeError):
                    continue
                kept = path.with_name(f"{path.name}.damaged-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}")
                try:
                    shutil.copyfile(path, kept)
                except OSError as error:
                    kept = None
                    print(f"[show20] profile {path.name}: could not keep a copy of the damaged file "
                          f"({type(error).__name__})", flush=True)
                # The damaged file stays in place until the restored copy replaces it in one step: if this
                # fails or the server is stopped, the next start finds it damaged and tries again.
                restored = backup.read_bytes()
                write_durably(path, lambda out: out.write(restored))
                print(f"[show20] profile {path.name} could not be read ({type(damage).__name__}); restored from "
                      f"{backup.name}" + (f", damaged file kept as {kept.name}" if kept else ""), flush=True)
                return state
            raise

    def set_aside_old_backups(self):
        """A new profile starts while backups of an earlier one exist (its player.json was deleted, as a reset
        does). Rename them so a later recovery can never bring the earlier progress back by surprise."""
        stamp = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
        for number in range(1, PROFILE_BACKUPS + 1):
            backup = backup_path(self.path, number)
            if backup.exists():
                aside = self.path.with_name(f"{self.path.name}.before-reset-{stamp}-bak{number}")
                backup.replace(aside)
                print(f"[show20] profile {self.path.name} is new; earlier backup kept as {aside.name}", flush=True)

    @staticmethod
    def validate(state, catalog=None):
        if not isinstance(state, dict) or state.get("schema") != 1:
            raise ValueError("invalid local profile schema")
        wallet, inventory, team = (state.get(key) for key in ("wallet", "inventory", "team"))
        if not isinstance(wallet, dict) or not isinstance(inventory, dict):
            raise ValueError("invalid local wallet or inventory")
        for amount in (wallet.get("stubs"), wallet.get("tickets")):
            if type(amount) is not int:
                raise ValueError("invalid local balance")
            bounded_int(amount, 2**24)
        for item, quantity in inventory.items():
            if item != str(bounded_int(item, minimum=1)) or type(quantity) is not int or quantity < 1:
                raise ValueError("invalid inventory quantity or item ID")
        xml_text(state.get("squad_name"), 64)
        squad = state.get("squad")
        if squad is not None:
            if (not isinstance(squad, dict) or squad.keys() != GROUP_SIZES.keys()
                    or any(not isinstance(slots, list) for slots in squad.values())
                    or {group: len(slots) for group, slots in squad.items()} not in (
                        GROUP_SIZES, NO_DH_GROUP_SIZES, DH_SQUAD_GROUP_SIZES)):
                raise ValueError("invalid squad groups")
            players = set()
            for group, slots in squad.items():
                for slot in slots:
                    if (not isinstance(slot, list) or len(slot) != 2 or not isinstance(slot[0], str)
                            or slot[0] not in inventory
                            or type(slot[1]) is not int or not 0 <= slot[1] <= 9):
                        raise ValueError("invalid squad slot")
                    if catalog is not None and slot[0] in catalog:
                        player = catalog[slot[0]][0]["roster_player_id"]
                        if player in players:
                            raise ValueError("duplicate player in local squad")
                        players.add(player)
                if group == "lineup" and {slot[1] for slot in slots} != set(range(1, len(slots) + 1)):
                    raise ValueError("invalid fielding positions")
        if team is not None:
            if not isinstance(team, dict) or team.get("id") != TEAM_ID:
                raise ValueError("invalid local team")
            for key, value in team.items():
                if key in TEAM_TEXT or UNIFORM_ATTRIBUTE.fullmatch(key):
                    xml_text(value)
                elif key not in TEAM_NUMBERS | {"id"} or type(value) is not int:
                    raise ValueError("invalid local team field")

    def grant_cards(self, state):
        for item_id, (_, starter) in self.catalog.items():
            if self.collection == "all" or state["team"] is not None and starter:
                state["inventory"].setdefault(item_id, 1)
        if state["team"] is not None and "squad" not in state:
            squad = pick_squad(self.catalog[item][0] for item in state["inventory"] if item in self.catalog)
            if squad:
                state["squad"] = squad
        squad = state.get("squad")
        if squad and len(squad["bench"]) < DH_SQUAD_GROUP_SIZES["bench"]:
            self.add_bench_reserve(state, squad)

    def add_bench_reserve(self, state, squad):
        inventory = state["inventory"]
        used = {self.catalog[item][0]["roster_player_id"] for rows in squad.values()
                for item, _ in rows if item in self.catalog}
        candidates = ((item, card) for item, (card, _) in self.catalog.items()
                      if (card["position"] != "0" or item in inventory and is_two_way(card))
                      and card["roster_player_id"] not in used)

        def preference(entry):
            item, card = entry
            unowned = item not in inventory
            return (card["position"] == "0", unowned, unowned and card.get("series") != "Live",
                    -int(card.get("rank", 0)), int(item))

        chosen = min(candidates, key=preference, default=None)
        if chosen is not None:
            item, card = chosen
            inventory.setdefault(item, 1)
            squad["bench"].append([item, int(card["position"])])

    def repair_converted_relievers(self, state):
        """Fill legacy bullpen slots after a Live card changes from pitcher to hitter."""
        squad = state.get("squad")
        if not squad:
            return
        converted = [slot for slot in squad["relief"] if slot[1] == 0 and slot[0] in self.catalog
                     and self.catalog[slot[0]][0]["position"] != "0"]
        if not converted:
            return
        used = {self.catalog[item][0]["roster_player_id"] for rows in squad.values()
                for item, _ in rows if item in self.catalog}
        candidates = ordered_cards(self.catalog[item][0] for item in state["inventory"] if item in self.catalog
                                   and self.catalog[item][0]["position"] == "0"
                                   and self.catalog[item][0].get("role") in ("1", "2"))
        for card in candidates:
            pid = card["roster_player_id"]
            if pid not in used:
                converted.pop(0)[0] = card["id"]
                used.add(pid)
                if not converted:
                    break

    def save(self, state):
        if state == self.data:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
        if self.path.exists():
            self.rotate_backups()
        write_durably(self.path, lambda out: out.write(text.encode("utf-8")))
        self.data = state

    def rotate_backups(self):
        """Shift player.json.bak1..N one step and copy the current file to bak1. A failure only loses a backup.
        Nothing moves when bak1 already holds the current file (an earlier save that could not replace it)."""
        part = None
        try:
            newest = backup_path(self.path, 1)
            current = self.path.read_bytes()
            if newest.exists() and newest.read_bytes() == current:
                return
            # The new bak1 is complete on disk before any older backup moves, so an interruption never
            # leaves fewer good backups than before (apart from the oldest, which is meant to go).
            part = self.path.with_name(f".{newest.name}.{uuid.uuid4().hex}.part")
            with part.open("xb") as out:
                out.write(current)
                out.flush()
                os.fsync(out.fileno())
            for number in range(PROFILE_BACKUPS, 1, -1):
                newer = backup_path(self.path, number - 1)
                if newer.exists():
                    newer.replace(backup_path(self.path, number))
            part.replace(newest)
        except OSError as error:
            print(f"[show20] profile backup skipped: {type(error).__name__}", flush=True)
        finally:
            if part is not None:
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass

    @property
    def wallet(self):
        return self.data["wallet"]

    @property
    def has_dh(self):
        return any(position == 9 for _, position in self.data.get("squad", {}).get("lineup", ()))

    def owned_cards(self):
        for item, quantity in self.data["inventory"].items():
            if item in self.catalog:
                yield dict(self.catalog[item][0], quantity=str(quantity))

    def owned_card(self, item):
        if item in self.data["inventory"] and item in self.catalog:
            return dict(self.catalog[item][0], quantity=str(self.data["inventory"][item]))
        return None

    def lineup_cards(self, group):
        for order, (item, position) in enumerate(self.data.get("squad", {}).get(group, ()), 1):
            card = self.owned_card(item)
            if card:
                yield card, position, order

    def edit_squad(self, name, params):
        state = copy.deepcopy(self.data)
        squad = state.get("squad")
        if not squad:
            raise DDRequestError("Create a complete squad first.")

        def slot(group, key):
            if not isinstance(group, str) or group not in squad:
                raise DDRequestError("Invalid squad group.")
            return squad[group][bounded_int(params.get(key), len(squad[group]) - 1)]

        if name == "arena_squad.swap_position":
            lineup = squad["lineup"]
            first = bounded_int(params.get("slot_from"), len(lineup) - 1)
            last = bounded_int(params.get("slot_to"), len(lineup) - 1)
            lineup[first], lineup[last] = lineup[last], lineup[first]
        elif name == "arena_squad.assign_player":
            target = slot(params.get("type", "lineup"), "slot")
            item = str(bounded_int(params.get("item_mlb_player_id"), minimum=1))
            replacement = self.owned_card(item)
            if replacement is None:
                raise DDRequestError("That card is unavailable in the local inventory.")
            for entries in squad.values():
                for entry in entries:
                    card = self.owned_card(entry[0])
                    if entry is not target and card and card["roster_player_id"] == replacement["roster_player_id"]:
                        entry[0] = target[0]
            target[0] = item
        else:
            first_group = params.get("type1", "lineup")
            source = slot(first_group, "slot_from")
            target = slot(params.get("type2", first_group), "slot_to")
            source[0], target[0] = target[0], source[0]

        players = set()
        for group, slots in squad.items():
            for index, entry in enumerate(slots):
                card = self.owned_card(entry[0])
                if card is None:
                    raise DDRequestError("That card is unavailable in the local inventory.")
                pid = card["roster_player_id"]
                position, role = int(card["position"]), int(card.get("role", 0))
                if group in ("lineup", "bench"):
                    legal = position != 0 or (is_two_way(card) and (
                        group == "bench" or entry[1] == 9 or POSITIONS[entry[1]] in field_secondaries(card)))
                else:
                    legal = position == 0 and (role == 0 if group == "starters" else role in (1, 2))
                if pid in players or not legal:
                    raise DDRequestError("That change would make the squad ineligible.")
                if group != "lineup":
                    slots[index][1] = position
                players.add(pid)
        self.save(state)

    def update_team(self, mode, params, blobs):
        state = copy.deepcopy(self.data)
        team = state["team"]
        if mode == "arena_team.create":
            if team is not None:
                return
            team = {"id": TEAM_ID, "name": "Local Club", "location": "Local", "abbreviation": "LOC",
                    "logo_version": 0, "stadium_id": 0}
            state["team"] = team
        elif team is None:
            raise DDRequestError("Create a team first.")

        version = team.get("logo_version", 0)
        for key, value in params.items():
            if key in TEAM_TEXT:
                team[key] = xml_text(value, 64)
            elif key in TEAM_NUMBERS:
                if key.endswith("uniform_id") and value in (-1, "-1"):
                    continue
                team[key] = bounded_int(value, minimum=-1 if key.startswith("audio_comm_") else 0)
            elif UNIFORM_ATTRIBUTE.fullmatch(key):
                if isinstance(value, list) and len(value) <= 128:
                    value = ",".join(str(bounded_int(number, minimum=-0x80000000)) for number in value) + ","
                team[key] = xml_text(value)

        for stadium_key in ("home_stadium_id", "stadium_id"):
            if stadium_key in params:
                team["home_stadium_id"] = team["stadium_id"] = team[stadium_key]
                break
        team["logo_version"] = max(team.get("logo_version", 0), version)
        if mode == "arena_team.upload_creation" and blobs:
            if any(key != "data" and re.fullmatch(r"image\d*", key) is None for key in blobs):
                raise DDRequestError("Unrecognized logo attachment.")
            if sum(map(len, blobs.values())) > 2 * 1024 * 1024:
                raise DDRequestError("Logo attachments are too large.")
            encoded = {key: base64.b64encode(data).decode("ascii") for key, data in blobs.items()}
            if encoded != state.get("logo"):
                state["logo"] = encoded
                team["logo_version"] = max(team["logo_version"], version + 1)
        self.grant_cards(state)
        self.save(state)


def response(*nodes):
    root = ET.Element("response")
    root.extend(nodes)
    return ET.tostring(root, encoding="unicode")


def arena_state(has_team):
    flags = {"has_team": int(has_team), "needs_draft": 0, "season_locked": 0,
             "new_season": 0, "has_rewards": 0, "onramp_done": int(has_team)}
    attrs = {key: str(value) for key, value in flags.items()}
    # The entry script reads TEAMSTATE.container.hash; retain the flat attributes
    # used when the client stores the response itself as a hash.
    attrs.update({key.upper(): value for key, value in attrs.items()})
    root = ET.Element("response", attrs)
    container = ET.SubElement(root, "container", attrs)
    ET.SubElement(container, "hash", attrs)
    ET.SubElement(root, "hash", attrs)
    return ET.tostring(root, encoding="unicode")


def team_response(team, has_dh=False, *, roster=None, wins=0, losses=0):
    if team is None:
        return response()
    attrs = dict(team, onramp_step=0, onramp_done=1, onramp_show_opening=0, draft_state=0,
                 has_dh=int(has_dh), wins=wins, losses=losses, rating=0, is_logo_approved="true")
    # The Show 20 team view reads the per-part uniform strings.
    for side in ("home", "away"):
        attrs.pop(f"{side}_uniform_id", None)
        attrs.pop(f"{side}_uniform_team_id", None)
    node = ET.Element("arena_team", {key: str(value) for key, value in attrs.items()})
    return response(node, roster if roster is not None else ET.Element("arena_players"))


DETAIL_FIELDS = {"appearance_names", "player_appearances", "attribute_names", "player_attributes",
                 "stat_names", "player_stats"}
FACE_FIELDS = {
    "id", "uuid", "roster_player_id", "name", "first_name", "last_name", "team_id", "team_name",
    "position", "display_position", "role", "rarity_id", "series_id", "series", "series_name",
    "rank", "ovr", "original_rank", "quantity", "type_id", "actionshot_handle", "actionshot_id",
    "mugshot_handle", "has_actionshot", "border_style", "display_secondary_positions",
}
COMPARISON_FIELDS = (*RATINGS, "stamina", "pitching_clutch", "hits_per_bf", "hr_per_bf", "k_per_bf",
                     "bb_per_bf", "pitch_velocity", "pitch_control", "pitch_movement")


def card_team(attrs, card):
    team = card.get("card_team_id", card["team_id"])
    if 0 <= int(team) < 30:
        attrs["team_id"] = team
        attrs["team_name"] = card.get("card_team_name", card.get("team_name", ""))
    else:
        attrs["team_id"] = "-1"
        attrs["team_name"] = ""


def face(card, **extra):
    attrs = {key: value for key, value in card.items() if key in FACE_FIELDS}
    attrs["item_id"] = card["id"]
    card_team(attrs, card)
    attrs["bat_hand"] = HANDS[int(card.get("bat_hand", 0))]
    attrs["throw_hand"] = HANDS[int(card.get("throw_hand", 0))]
    attrs.update({key: str(value) for key, value in extra.items()})
    return attrs


def field_secondaries(card):
    return [pos for pos in card.get("display_secondary_positions", "").split(",") if pos in FIELD_POSITIONS]


def is_two_way(card):
    return card["position"] == "0" and bool(field_secondaries(card))


def squad_face(card, position, order, group=None):
    attrs = face(card, new_position=position, order=order, display_order=order, out_of_season=0)
    secondary = [POSITIONS.index(pos) for pos in field_secondaries(card)]
    primary = int(card["position"])
    oop = position not in (primary, *secondary) and 1 <= position <= 8
    attrs.update({key: card.get(key, "0") for key in COMPARISON_FIELDS})
    for key in ("arm_accuracy", "blocking", "fielding_ability", "reaction_time"):
        attrs[f"oop_{key}"] = str(int(attrs[key]) * 6 // 10) if oop else attrs[key]
    attrs["is_oop"] = str(int(oop))
    if secondary:
        attrs["sec_positions"] = ",".join(map(str, secondary))
    attrs["display_new_position"] = POSITIONS[position] if position else card.get("display_position", "P")
    if group:
        attrs["group"] = group
    return attrs


def average_rating(cards, *fields):
    return sum(int(card.get(key, 0)) for card in cards for key in fields) // max(1, len(cards) * len(fields))


def lineup_response(profile):
    groups = {group: list(profile.lineup_cards(group)) for group in GROUP_SIZES}
    return response(lineup_element(groups, profile.data["squad_name"], profile.has_dh))


def unique_squad_players(groups):
    # Prefer the batting assignment if an upstream roster includes both assignments.
    seen = set()
    for group in GROUP_SIZES:
        for card, _, _ in groups[group]:
            pid = card["roster_player_id"]
            if pid not in seen:
                seen.add(pid)
                yield group, card


def lineup_element(groups, name, has_dh):
    attrs = {"id": "0", "name": name, "is_dd": "1",
             "has_dh": str(int(has_dh)),
             "draft_state": "0", "wins": "0", "losses": "0"}
    lineup = ET.Element("arena_lineups", attrs)
    stats = ET.SubElement(lineup, "stats")
    for group in GROUP_SIZES:
        group_node = ET.SubElement(lineup, group)
        for card, position, order in groups[group]:
            ET.SubElement(group_node, "position", squad_face(card, position, order, group))
    players, hitters, pitchers = [], [], []
    for group, card in unique_squad_players(groups):
        players.append(card)
        if card["position"] != "0" or (group in ("lineup", "bench") and is_two_way(card)):
            hitters.append(card)
        else:
            pitchers.append(card)
    stats.attrib.update({
        "ovr": str(average_rating(players, "rank")),
        "con": str(average_rating(hitters, "contact_left", "contact_right")),
        "pwr": str(average_rating(hitters, "power_left", "power_right")),
        "spd": str(average_rating(hitters, "speed")), "def": str(average_rating(hitters, "fielding_ability")),
        "pit": str(average_rating(pitchers, "rank")),
    })
    return lineup


def home_panels(profile, program=None):
    roster = ET.Element("roster")
    active = list(profile.lineup_cards("starters"))[:1] + sorted(profile.lineup_cards("lineup"), key=lambda row: row[1])
    for order, (card, position, _) in enumerate(active, 1):
        ET.SubElement(roster, "position", squad_face(card, position, order))
    missions = ET.Element("missions", refresh_time="0")
    return response(roster, missions, program) if program is not None else response(roster, missions)


def rarity_response(profile):
    counts = ET.Element("counts")
    amounts = [[0] * 5 for _ in range(12)]
    pitching_roles = {"SP": 0, "RP": 1, "CP": 2}
    for card in profile.owned_cards():
        slot = int(card["position"])
        position = slot + 2 if slot else pitching_roles.get(card.get("display_position"), 0)
        amounts[position][int(card["rarity_id"])] += int(card["quantity"])
        if 0 < slot < 9:
            amounts[11][int(card["rarity_id"])] += int(card["quantity"])
    for position in range(12):
        row = ET.SubElement(counts, "position", id=str(position))
        for rarity, amount in enumerate(amounts[position]):
            ET.SubElement(row, "rarity", id=str(rarity), amount=str(amount))
    squads = ET.Element("squads", active="0", has_curr_szn_squad="0")
    groups = {group: profile.lineup_cards(group) for group in GROUP_SIZES}
    active = [card for _, card in unique_squad_players(groups)]
    ET.SubElement(squads, "squad", id="0", name=profile.data["squad_name"], is_active="1",
                  ovr=str(average_rating(active, "rank")), is_season_squad="0", season_name="")
    options = ET.Element("squad_options")
    ET.SubElement(options, "existing")
    ET.SubElement(options, "new")
    return response(counts, squads, options)


def ordered_cards(cards):
    return sorted(cards, key=lambda card: (-int(card.get("rank", 0)), int(card["id"])))


def request_number(params, field, default, maximum, minimum=0):
    try:
        return bounded_int(params.get(field, default), maximum, minimum=minimum)
    except ValueError:
        return default


def filter_inventory(profile, params):
    pos = request_number(params, "filt_pos", -1, 9, -1)
    role = request_number(params, "filt_role", -1, 2, -1)
    kind = request_number(params, "filt_type", 0, 2)
    per_page = request_number(params, "per_page", 14, 100, 1)
    page = request_number(params, "page", 0, 20000)
    active = {card["id"] for group in GROUP_SIZES for card, _, _ in profile.lineup_cards(group)}

    def matches(card):
        primary = int(card["position"])
        if pos < 0:
            return True
        if pos == 0:
            own = role < 0 or (role == 0) == (card.get("role", "0") == "0")
            return primary == 0 and ((kind == 0 and own) or (kind == 2 and not own))
        secondary = POSITIONS[pos] in field_secondaries(card)
        if primary == 0:
            return (pos == 9 and kind == 0 and is_two_way(card)) or (secondary and kind == 1)
        own = pos in (primary, 9)
        return (own, not own and secondary, not own and not secondary)[kind]

    pool = [card for card in ordered_cards(profile.owned_cards()) if card["id"] not in active and matches(card)]
    pages = max(1, (len(pool) + per_page - 1) // per_page)
    page = min(page, pages - 1)
    offset = page * per_page
    current = pool[offset:offset + per_page]
    cards = ET.Element("arena_cards", count=str(len(current)), total=str(len(pool)))
    for i, card in enumerate(current, offset + 1):
        attrs = squad_face(card, int(card["position"]) if pos == -1 else pos, i)
        ET.SubElement(cards, "arena_card", attrs)
    return response(cards, ET.Element("page_stats", cur_page=str(page + 1), max_page=str(pages),
                                      total=str(len(pool)), per_page=str(per_page)))


def series_choices(profile):
    names = {attrs.get("series", "Live") for attrs, _ in profile.catalog.values()}
    names = sorted("Live Series" if name == "Live" else name for name in names)
    return ["All Series", *names]


def filter_options(parent, name, label, choices, selected, *, readonly=False):
    tag = name if parent.tag == "dynamic_filters" else "search_filter"
    options = ",".join(choices)
    ET.SubElement(parent, tag, opt_type="enum", name=name, display_name=label, values=options,
                  display_values=options, tool_tip="", min_length="0", max_length="0", step="1",
                  default_value=selected, read_only="true" if readonly else "false")


def inventory_collection(profile, params):
    series = series_choices(profile)
    chosen = params.get("filter_series", "All Series")
    if chosen not in series:
        chosen = "All Series"
    wanted = "Live" if chosen == "Live Series" else chosen
    kind = params.get("filter_type", "Mlb Player")
    owned = ordered_cards(card for card in profile.owned_cards() if kind == "Mlb Player"
                          and (wanted == "All Series" or card.get("series", "Live") == wanted))
    total = sum(wanted == "All Series" or attrs.get("series", "Live") == wanted
                for attrs, _ in profile.catalog.values()) if kind == "Mlb Player" else 0
    items = ET.Element("items", count=str(len(owned)), total=str(len(owned)), page="1", pages="1",
                       items_collected=str(len(owned)), items_total=str(total))
    for order, card in enumerate(owned, 1):
        ET.SubElement(items, "item", face(card, type_id=0, order=order, seq_level=0))
    filters = ET.Element("dynamic_filters")
    filter_options(filters, "filter_special", "Special", ["All Players"], "All Players", readonly=True)
    filter_options(filters, "filter_type", "Type", ["Mlb Player"], "Mlb Player", readonly=True)
    filter_options(filters, "filter_series", "Series", series, chosen)
    return response(items, filters)


@dataclass(frozen=True)
class LiveCollection:
    name: str
    texture: str
    members: tuple[str, ...]
    reward: tuple[str, int, str] | None
    children: tuple[int, ...] = ()


LIVE_ART = "COLLECT_LIVESERIES"
# Division, league and MLB tiles on the 1.00 disc (LIVECONTENT names, 2026-12-14 scan).
DIVISION_ART = ("COLLECT_ALEAST", "COLLECT_ALCENTRAL", "COLLECT_ALWEST",
                "COLLECT_NLEAST", "COLLECT_NLCENTRAL", "COLLECT_NLWEST")
LEAGUE_ART = ("COLLECT_AL", "COLLECT_NL")
MLB_ART = "COLLECT_MLB"
# Series tiles on the 1.00 disc, keyed by the local series label. Others keep the Live Series tile.
SERIES_ART = {"Rookie": "COLLECT_ROOKIE", "Breakout": "COLLECT_BREAKOUT", "Veteran": "COLLECT_VETERAN",
              "All-Star": "COLLECT_ALLSTAR", "Postseason": "COLLECT_POSTSEASON", "2020 Postseason": "COLLECT_POSTSEASON",
              "Signature": "COLLECT_SIGNATURE"}
SPECIAL_ART = "COLLECT_SERIES"  # INFERRED group tile.
# Series tiles that only the 1.08 update carries (native 1.08 or the 1.00 art overlay).
SERIES_ART_108 = {"Awards": "COLLECT_AWARDS", "Future Stars": "COLLECT_FUTURESTARS", "Prime": "COLLECT_PRIME",
                  "Prestige": "COLLECT_PRESTIGE", "Faces of the Franchise": "COLLECT_FOF",
                  "Prospect": "COLLECT_PROSPECTS"}
# INFERRED local group and ids for imported special-edition stand-ins, one collection per series.
# They carry no reward; completing one records the receipt only.
SPECIAL_GROUP = "2"
SPECIAL_FIRST, SPECIAL_LAST = 141, 199


def live_collections(catalog):
    clubs = defaultdict(list)
    seen = set()
    # The catalogue lists disc rows first. A verified archived Live row can fill a missing MLB slot.
    for card, _ in catalog.values():
        club, pid = int(card["team_id"]), card["roster_player_id"]
        if card.get("series") == "Live" and 0 <= club < 30 and pid not in seen:
            clubs[club].append(card)
            seen.add(pid)
    entries = {}
    for club, cards in sorted(clubs.items()):
        entries[101 + club] = LiveCollection(
            cards[0].get("team_name", ""), cards[0].get("collection_texture", LIVE_ART),
            tuple(card["id"] for card in ordered_cards(cards)), CLUB_REWARDS[club])

    def add(cid, title, children, reward, texture):
        if all(child in entries and entries[child].reward[2] in catalog for child in children):
            members = tuple(entries[child].reward[2] for child in children)
            entries[cid] = LiveCollection(title, texture, members, reward, children)

    # INFERRED local IDs for division, league and MLB tiles.
    for cid, (title, club_ids, reward) in enumerate(DIVISIONS, 131):
        add(cid, title, tuple(101 + club for club in club_ids), reward, DIVISION_ART[cid - 131])
    for index, (title, reward) in enumerate(LEAGUE_REWARDS):
        add(137 + index, title, tuple(range(131 + 3 * index, 134 + 3 * index)), reward, LEAGUE_ART[index])
    add(139, "MLB", (137, 138), MLB_REWARD, MLB_ART)
    return entries


def special_collections(profile, art_108=False):
    by_series = defaultdict(list)
    for item in profile.imported:
        entry = profile.catalog.get(item)
        if entry is not None:
            by_series[entry[0].get("series", "")].append(entry[0])
    entries = {}
    for cid, (title, cards) in zip(range(SPECIAL_FIRST, SPECIAL_LAST + 1), sorted(by_series.items())):
        art = {**SERIES_ART, **SERIES_ART_108} if art_108 else SERIES_ART
        entries[cid] = LiveCollection(title, art.get(title, LIVE_ART),
                                      tuple(card["id"] for card in ordered_cards(cards)), None)
    return entries


def collection_quantities(entry, state):
    inventory = state["inventory"]
    if not entry.children:
        return {item: inventory.get(item, 0) for item in entry.members}
    saved = state.get("collections", {})
    return {item: inventory.get(item, 0) if saved.get(str(child), {}).get("receipt") else 0
            for item, child in zip(entry.members, entry.children)}


def collection_detail(profile, cid, entry, state, gained=""):
    saved = state.get("collections", {}).get(str(cid), {})
    locked = set(saved.get("locked", ()))
    title = entry.name if entry else ""
    if entry and entry.reward is None:
        text = f"Special Editions {title}. Imported stand-in cards."
    else:
        text = f"Live Series {title}. Local catalogue membership." if entry else ""
    result = ET.Element("collection", id=str(cid) if entry else "0", name=title, description=text,
                        is_complete=str(bool(saved.get("receipt"))).lower(), gained_item_ids=gained)
    items = ET.SubElement(result, "items")
    quantities = collection_quantities(entry, state) if entry else {}
    for item, quantity in quantities.items():
        # INFERRED Show 23 stand-in: 0 unlocked, 1 locked, 2 selected by the client.
        card = profile.catalog[item][0]
        ET.SubElement(items, "item", face(card, quantity=quantity, collection_index=int(item in locked),
                                        type_id=0, slot_type_id=0, sub_category_id=0, seq_level=0,
                                        no_sell=int(item in locked), short_description="Player card"))
    rewards = ET.SubElement(result, "rewards", progress_current=str(len(locked & quantities.keys())),
                            progress_max=str(max(1, len(quantities))), owned_current=str(sum(q > 0 for q in quantities.values())))
    if entry and entry.reward:
        name, rating, reward_id = entry.reward
        card = profile.catalog.get(reward_id)
        if card:
            row = ET.SubElement(rewards, "reward", item_id=reward_id, qty_required="0", xp="0", stubs="0",
                                has_collected=str(bool(saved.get("receipt"))).lower())
            label = name if int(card[0]["rank"]) == rating else f"{name} (local edition)"
            ET.SubElement(row, "item", face(card[0], name=label, quantity=1, type_id=0, no_sell=1,
                                            short_description=label))
    return response(result)


def advance_collection(profile, cid, entry, params):
    if entry is None:
        raise DDRequestError("That local collection is unavailable.")
    raw = params.get("item_ids")
    if not isinstance(raw, str) or len(raw) > 11 * len(entry.members):
        raise DDRequestError("Select eligible local cards to collect.")
    selected = set(raw.split(","))
    prior = profile.data.get("collections", {}).get(str(cid), {})
    eligible = collection_quantities(entry, profile.data)
    if any(not eligible.get(item, 0) for item in selected):
        raise DDRequestError("Every selected card must be owned and eligible.")
    locked = set(prior.get("locked", ()))
    if selected <= locked:
        return collection_detail(profile, cid, entry, profile.data)

    state = copy.deepcopy(profile.data)
    saved = state.setdefault("collections", {}).setdefault(str(cid), {})
    locked.update(selected)
    saved["locked"] = sorted(locked, key=int)
    gained = ""
    if not saved.get("receipt") and locked.issuperset(entry.members) and entry.reward is None:
        saved["receipt"] = {"item": None, "quantity": 0}
    elif not saved.get("receipt") and locked.issuperset(entry.members):
        reward_id = entry.reward[2]
        if reward_id not in profile.catalog:
            raise DDRequestError("The reward for that local collection is unavailable.")
        inventory = state["inventory"]
        inventory[reward_id] = inventory.get(reward_id, 0) + 1
        saved["receipt"] = {"item": reward_id, "quantity": 1}
        gained = reward_id
    reply = collection_detail(profile, cid, entry, state, gained)
    profile.save(state)
    return reply


def collections(profile, name, params, art_108=False):
    live = live_collections(profile.catalog)
    special = special_collections(profile, art_108) if profile.imported else {}
    state = profile.data
    if name == "collection.view_groups":
        groups = ET.Element("collection_groups")
        if live:
            ET.SubElement(groups, "collection_group", id="1", name="Live Series", texture_name=LIVE_ART)
        if special:
            ET.SubElement(groups, "collection_group", id=SPECIAL_GROUP, name="Special Editions", texture_name=SPECIAL_ART)
        return response(groups)
    if name == "collection.view_collections":
        items = ET.Element("collections")
        group = str(params.get("collection_group_id", 1))
        if group in ("1", SPECIAL_GROUP):
            for cid, entry in (live if group == "1" else special).items():
                saved = state.get("collections", {}).get(str(cid), {})
                locked = len(set(saved.get("locked", ())).intersection(entry.members))
                owned = sum(q > 0 for q in collection_quantities(entry, state).values())
                ET.SubElement(items, "collection", id=str(cid), name=entry.name,
                              is_complete=str(bool(saved.get("receipt"))).lower(),
                              progress_current=str(locked), progress_max=str(len(entry.members)),
                              owned_current=str(owned), texture_name=entry.texture)
        return response(items)
    cid = request_number(params, "collection_id", 0, SPECIAL_LAST)
    entry = live.get(cid) or special.get(cid)
    if name == "collection.advance":
        return advance_collection(profile, cid, entry, params)
    return collection_detail(profile, cid, entry, state)


# The outer status and response are supplied by the listener.
ENTRY_LISTS = {
    "arena_audio.view": '<teams total="1"><team name="None" index="0"/></teams>'
                        '<locations total="1"><location name="None" index="0"/></locations>',
    "arena_created_player.view": "",
    "arena_season.view": "<season><rewards/></season>",
    "arena_squad.creation_card_picks": '<arena_cards/><draft_state round="0"/>',
    "arena_team.get_season_rewards": "<rewards/>",
    "arena_tutorial.check_y2y": '<y2y_tutorial complete="1"/>',
    "arena_tutorial.get_user_progress": (
        '<dd_tutorial_tasks current_step="1" mission_group="0" moment_group="0" moment_set="0"'
        ' post_game_summary_moment="0"><task id="1" moment_id="0" reward_item_id="0" complete="1"/>'
        '</dd_tutorial_tasks>'
    ),
    "arena_tutorial.ping": "",
    "arena_tutorial.singles_mission.view_groups": "<SinglesMissionGroups/>",
    "arena_tutorial.singles_mission.view_sets": "<SinglesMissionSets/>",
    "arena_tutorial.singles_mission.view_missions": "<SinglesMissionSet/>",
    "arena_tutorial.singles_mission.view_situations": "",
    "compendium.view": "<compendium/>",
    "mission.trigger": "",
    "mlb_quest.trigger": "",
    # refresh_time on the list starts a timer. Timed fields apply to mission rows.
    "mission.view_slots": "<missions/>",
    "mission.view_group": "<missions/>",
    "mission.view_groups": "<mission_groups/>",
    "mission.view_exchange": "<items/><feed/>",
    "mlb_login.check_daily": "<login_data/><items/><quests/><images/>",
    "mlb_players.original_teams": "<original_teams/>",
    "player_profile.survey_says": "",
    # Supplying this child selects the path that copies all twelve float outputs.
    "playnow_settings.view": "",
    "singles_mission.view_missions_by_ids": "<SinglesMissionSet/>",
    "singles_mission.view_progress": "<SinglesMissionProgress/>",
    "textures.screen": "",
    "player.view_unlocks": "<unlocks/>",
}

TEAM_WRITES = {
    "arena_team.create", "arena_team.edit_team", "arena_team.update_uniform", "arena_team.update_uniform_id",
    "arena_team.upload_creation", "arena_team.update_stadium", "arena_team.update_home_stadium",
}
LINEUP_READS = {"arena_squad.view_lineup", "arena_squad.generate_lineup", "arena_squad.change"}
SQUAD_WRITES = {"arena_squad.assign_player", "arena_squad.swap_player", "arena_squad.swap_position",
                "arena_squad.rename"}
COLLECTION_ROUTES = {"collection.view_groups", "collection.view_collections", "collection.view", "collection.advance"}
CONTENT_ACTIONS = {
    "arena_squad.creation_pick_a_card", "arena_squad.delete", "arena_squad.dupe",
    "arena_tutorial.debug.advance", "arena_tutorial.debug.complete", "arena_tutorial.debug.reset",
    "mission.advance",
    "mission.discard", "mlb_master.debug_operation",
    "singles_mission.reset_mission",
}
DD_ROUTES = frozenset(ENTRY_LISTS) | TEAM_WRITES | LINEUP_READS | SQUAD_WRITES | COLLECTION_ROUTES | CONTENT_ACTIONS | {
    "arena_team.check_arena_state", "arena_team.view", "arena_team.view_uniform",
    "arena_home.panels", "arena_squad.rarity_counts", "arena_squad.filter_inventory", "arena_squad.get_filter",
    "inventory.view_collection", "inventory.view", "inventory.view_item",
    "arena_buy_stadiums.unlocked_stadiums", "arena_buy_stadiums.unlocked_stadiums2",
}


def entry_reply(profile, name, params, blobs, art_108=False):
    if name in CONTENT_ACTIONS:
        raise DDRequestError("This action is unavailable in the local DD profile.")
    if name in TEAM_WRITES:
        profile.update_team(name, params, blobs)
    team = profile.data["team"]
    has_dh = profile.has_dh
    if name == "arena_team.check_arena_state":
        return arena_state(team is not None)
    if name == "arena_team.update_uniform_id":
        node = ET.fromstring(team_response(team, has_dh))
        ET.SubElement(node, "uniforms", {
            f"{side}_uniform_id": str(team.get(f"{side}_uniform_id", TEAM_ID)) for side in ("home", "away")
        })
        return ET.tostring(node, encoding="unicode")
    if name in TEAM_WRITES or name in {"arena_team.view", "arena_team.view_uniform"}:
        return team_response(team, has_dh)
    if name == "arena_squad.rename":
        state = copy.deepcopy(profile.data)
        state["squad_name"] = xml_text(params.get("name", state["squad_name"]), 64)
        profile.save(state)
        return lineup_response(profile)
    if name in SQUAD_WRITES:
        profile.edit_squad(name, params)
        return lineup_response(profile)
    if name in LINEUP_READS:
        return lineup_response(profile)
    if name == "arena_home.panels":
        return home_panels(profile)
    if name == "arena_squad.rarity_counts":
        return rarity_response(profile)
    if name == "arena_squad.filter_inventory":
        return filter_inventory(profile, params)
    if name == "arena_squad.get_filter":
        return response(ET.Element("search_filters"))
    if name == "inventory.view":
        items = ET.Element("items")
        for item, quantity in profile.data["inventory"].items():
            if item in profile.catalog:
                ET.SubElement(items, "item", id=item, quantity=str(quantity), is_new="0")
        return response(items)
    if name == "inventory.view_collection":
        return inventory_collection(profile, params)
    if name == "inventory.view_item":
        item = str(request_number(params, "item_id", 0, 0x7fffffff, 1))
        entry = profile.catalog.get(item)
        if entry is None:
            raise DDRequestError("That card is unavailable in the local catalogue.")
        attrs = dict(entry[0], item_id=item, quantity=str(profile.data["inventory"].get(item, 0)),
                     is_active="true", remaining_time="0")
        card_team(attrs, entry[0])
        attrs.pop("card_team_id", None)
        attrs.pop("card_team_name", None)
        return response(ET.Element("player", attrs))
    if name in COLLECTION_ROUTES:
        return collections(profile, name, params, art_108)
    if name in {"arena_buy_stadiums.unlocked_stadiums", "arena_buy_stadiums.unlocked_stadiums2"}:
        stadiums = ET.Element("stadiums")
        for index in range(30):
            ET.SubElement(stadiums, "stadium", id=str(index))
        return response(stadiums)
    if name in ENTRY_LISTS:
        return f"<response>{ENTRY_LISTS[name]}</response>"
    return None
