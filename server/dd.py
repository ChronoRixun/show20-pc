"""Persistent local Diamond Dynasty entry state and Show 20 reply shapes."""

import base64
import copy
import json
import math
import re
import uuid
import xml.etree.ElementTree as ET


TEAM_ID = 10001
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


def load_catalog(path):
    """Read local item records whose numeric IDs have been matched to the game."""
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
            if key == "starter":
                if type(value) is not bool:
                    raise ValueError("starter must be a Boolean")
                continue
            if not ATTRIBUTE.fullmatch(key) or not isinstance(value, (str, int, float)):
                raise ValueError("invalid card attribute")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("invalid card number")
            attrs[key] = xml_text(str(value), 256)
        for field, bound in (("id", 0x7fffffff), ("roster_player_id", 0x7fffffff),
                             ("team_id", 0x7fffffff), ("position", 9), ("rarity_id", 4)):
            if field not in row:
                raise ValueError(f"card record is missing {field}")
            attrs[field] = str(bounded_int(row[field], bound))
        if attrs["id"] == "0" or attrs["id"] in catalog:
            raise ValueError("invalid or duplicate card ID")
        catalog[attrs["id"]] = (attrs, row.get("starter", False))
    return catalog


class LocalProfile:
    def __init__(self, path, *, starting_stubs, starting_tickets, collection, catalog):
        self.path = path
        self.catalog = catalog
        self.collection = collection
        self.data = None
        if path.exists():
            self.data = json.loads(path.read_text(encoding="utf-8"))
            self.validate(self.data)
            state = copy.deepcopy(self.data)
        else:
            state = {
                "schema": 1, "team": None, "wallet": {"stubs": starting_stubs, "tickets": starting_tickets},
                "inventory": {}, "squad_name": "Squad 1",
            }
        self.grant_cards(state)
        self.save(state)

    @staticmethod
    def validate(state):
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
            if item != str(bounded_int(item, minimum=1)) or type(quantity) is not int or not 1 <= quantity <= 999:
                raise ValueError("invalid inventory quantity or item ID")
        xml_text(state.get("squad_name"), 64)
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

    def save(self, state):
        if state == self.data:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex}.part")
        try:
            with part.open("x", encoding="utf-8", newline="\n") as out:
                json.dump(state, out, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
                out.write("\n")
            part.replace(self.path)
        finally:
            part.unlink(missing_ok=True)
        self.data = state

    @property
    def wallet(self):
        return self.data["wallet"]

    def owned_cards(self):
        for item, quantity in self.data["inventory"].items():
            if item in self.catalog:
                yield dict(self.catalog[item][0], quantity=str(quantity))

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


def team_response(team):
    if team is None:
        return response()
    attrs = dict(team, onramp_step=0, onramp_done=1, onramp_show_opening=0, draft_state=0,
                 has_dh=0, wins=0, losses=0, rating=0, is_logo_approved="true")
    # The Show 20 team view reads the per-part uniform strings.
    for side in ("home", "away"):
        attrs.pop(f"{side}_uniform_id", None)
        attrs.pop(f"{side}_uniform_team_id", None)
    node = ET.Element("arena_team", {key: str(value) for key, value in attrs.items()})
    return response(node, ET.Element("arena_players"))


def lineup_response(profile):
    attrs = {"id": "0", "name": profile.data["squad_name"], "is_dd": "1", "has_dh": "0",
             "draft_state": "0", "wins": "0", "losses": "0"}
    lineup = ET.Element("arena_lineups", attrs)
    ET.SubElement(lineup, "stats", ovr="0")
    for group in ("lineup", "bench", "starters", "relief"):
        ET.SubElement(lineup, group)
    return response(lineup)


def rarity_response(profile):
    counts = ET.Element("counts")
    amounts = [[0] * 5 for _ in range(12)]
    pitching_roles = {"SP": 0, "RP": 1, "CP": 2}
    for card in profile.owned_cards():
        slot = int(card["position"])
        position = slot + 2 if slot else pitching_roles.get(card.get("display_position"), 0)
        amounts[position][int(card["rarity_id"])] += int(card["quantity"])
    for position in range(12):
        row = ET.SubElement(counts, "position", id=str(position))
        for rarity, amount in enumerate(amounts[position]):
            ET.SubElement(row, "rarity", id=str(rarity), amount=str(amount))
    squads = ET.Element("squads", active="0", has_curr_szn_squad="0")
    ET.SubElement(squads, "squad", id="0", name=profile.data["squad_name"], ovr="0", is_active="1")
    options = ET.Element("squad_options")
    ET.SubElement(options, "existing")
    ET.SubElement(options, "new")
    return response(counts, squads, options)


# The outer status and response are supplied by the listener.
ENTRY_LISTS = {
    "arena_audio.view": '<teams total="1"><team name="None" index="0"/></teams>'
                        '<locations total="1"><location name="None" index="0"/></locations>',
    "arena_created_player.view": "",
    "arena_home.panels": '<roster/><missions refresh_time="0"/>',
    "arena_season.view": "<season><rewards/></season>",
    "arena_squad.creation_card_picks": '<arena_cards/><draft_state round="0"/>',
    "arena_squad.get_filter": "<search_filters/>",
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
    "collection.view_groups": "<collection_groups/>",
    "collection.view_collections": "<collections/>",
    "collection.view": '<collection><items/><rewards progress_current="0" progress_max="1"/></collection>',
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
    "program.list": '<active_program id="0" name_short="" texture_name=""/><programs display_mode="list"/>',
    "program.view": "",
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
CONTENT_ACTIONS = {
    "arena_squad.assign_player", "arena_squad.creation_pick_a_card", "arena_squad.delete", "arena_squad.dupe",
    "arena_squad.swap_player", "arena_squad.swap_position",
    "arena_tutorial.debug.advance", "arena_tutorial.debug.complete", "arena_tutorial.debug.reset",
    "collection.advance", "inventory.quick_sell", "marketplace.submit_order", "mission.advance",
    "mission.discard", "mlb_master.debug_operation", "show_shop_product.redeem_all",
    "singles_mission.reset_mission",
}
DD_ROUTES = frozenset(ENTRY_LISTS) | TEAM_WRITES | LINEUP_READS | CONTENT_ACTIONS | {
    "arena_team.check_arena_state", "arena_team.view", "arena_team.view_uniform",
    "arena_squad.rarity_counts", "arena_squad.rename", "arena_squad.filter_inventory",
    "inventory.view_collection", "inventory.view",
    "arena_buy_stadiums.unlocked_stadiums", "arena_buy_stadiums.unlocked_stadiums2",
}


def entry_reply(profile, name, params, blobs):
    if name in CONTENT_ACTIONS:
        raise DDRequestError("This action is unavailable in the local DD profile.")
    if name in TEAM_WRITES:
        profile.update_team(name, params, blobs)
    team = profile.data["team"]
    if name == "arena_team.check_arena_state":
        return arena_state(team is not None)
    if name == "arena_team.update_uniform_id":
        node = ET.fromstring(team_response(team))
        ET.SubElement(node, "uniforms", {
            f"{side}_uniform_id": str(team.get(f"{side}_uniform_id", TEAM_ID)) for side in ("home", "away")
        })
        return ET.tostring(node, encoding="unicode")
    if name in TEAM_WRITES or name in {"arena_team.view", "arena_team.view_uniform"}:
        return team_response(team)
    if name == "arena_squad.rename":
        state = copy.deepcopy(profile.data)
        state["squad_name"] = xml_text(params.get("name", state["squad_name"]), 64)
        profile.save(state)
        return lineup_response(profile)
    if name in LINEUP_READS:
        return lineup_response(profile)
    if name == "arena_squad.rarity_counts":
        return rarity_response(profile)
    if name in {"inventory.view", "inventory.view_collection", "arena_squad.filter_inventory"}:
        collection = name == "inventory.view_collection"
        cards = ET.Element("arena_cards" if name == "arena_squad.filter_inventory" else "items")
        for attrs in profile.owned_cards():
            if name == "inventory.view":
                ET.SubElement(cards, "item", id=attrs["id"], quantity=attrs["quantity"], is_new="0")
            else:
                ET.SubElement(cards, "item" if collection else "arena_card", attrs)
        if collection:
            return response(cards, *(ET.Element(key) for key in
                                      ("dynamic_filters", "filter_series", "filter_special", "filter_type")))
        return response(cards)
    if name in {"arena_buy_stadiums.unlocked_stadiums", "arena_buy_stadiums.unlocked_stadiums2"}:
        stadiums = ET.Element("stadiums")
        for index in range(30):
            ET.SubElement(stadiums, "stadium", id=str(index))
        return response(stadiums)
    if name in ENTRY_LISTS:
        return f"<response>{ENTRY_LISTS[name]}</response>"
    return None
