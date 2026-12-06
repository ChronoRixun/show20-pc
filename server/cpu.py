"""Local Diamond Dynasty CPU match setup, report decoding and settlement."""

import copy
import datetime
import re
import struct
import time
import uuid
import xml.etree.ElementTree as ET
from collections import defaultdict

from cards import DISC_ITEM_OFFSET, GROUP_SIZES, pick_squad
from dd import (
    DDRequestError, NO_DH_GROUP_SIZES, TEAM_ID, average_rating, bounded_int, card_team, face, request_number,
    response, team_response,
)
from progression import GRANDERSON_CPU_GOAL, GRANDERSON_CPU_POINTS, GRANDERSON_PROGRAM, WALLET_LIMIT
from protocol import ACCOUNT_ID, PROFILE, Reader, WireError


SIDES = ("home", "away")
DIFFICULTIES = ("Rookie", "Veteran", "All-Star", "Hall of Fame", "Legend")
DIVISIONS = ("AL East", "AL Central", "AL West", "NL East", "NL Central", "NL West")
ABBREVIATIONS = ("BAL", "BOS", "NYY", "TB", "TOR", "CWS", "CLE", "DET", "KC", "MIN", "LAA", "OAK", "SEA",
                 "TEX", "HOU", "ATL", "MIA", "WSH", "NYM", "PHI", "CHC", "CIN", "MIL", "PIT", "STL",
                 "ARI", "COL", "LAD", "SD", "SF")
STUBS_PER_GAME = 200
XP_PER_GAME = 500
BOSTON_CLUB = 1
BOSTON_UNIFORMS = (0, 8)
SHORT_GAME_OPTIONS = {
    "hitting_difficulty": "Rookie",
    "pitching_difficulty": "Rookie",
    "guess_pitch": "Off",
    "quick_counts": "Off",
    "strike_zone": "On",
    "hot_zones": "Off",
    "balks": "Off",
    "umpire_accuracy": "Perfect",
    "umpire_close_plays": "Perfect",
    "ejections": "Off",
    "injuries": "Off",
    "presentation_mode": "Broadcast",
}
CPU_ROUTES = {
    "arena_team.view_cpu_teams", "arena_team.view", "arena_team.view_by_team", "game_player.create_game_and_join_server_cpu",
    "arena_squad.get_loading_screen", "game_option.view", "player.set_player_settings",
    "mlb_game.create", "arena_game.summary", "arena_game.details", "mlb_game.view",
    "mlb_game.view_details", "mlb_game.view_post_game", "mlb_game.view_post_game2",
}


def node(parent, tag, **attrs):
    return ET.SubElement(parent, tag, {key: str(value) for key, value in attrs.items()})


def report_id(value):
    try:
        key = uuid.UUID(value).hex
    except (AttributeError, ValueError, TypeError):
        return None
    return key if key != "0" * 32 else None


def report_sub_mode(blob):
    reader = Reader(blob)
    for _ in range(3):
        reader.string()
    reader.u32()
    return reader.u32()


def decode_result(blob, *, version="1.00"):
    """Read the Show 20 report through the line-score log, leaving the stat tail opaque."""
    if not 0 < len(blob) <= 0x96000:
        raise WireError("invalid game_data length")
    reader = Reader(blob)
    game_type, outcome, raw_id = (reader.string() for _ in range(3))
    mode, sub_mode, team = (reader.u32() for _ in range(3))
    reader.string()   # tournament identifier
    stadium = reader.u32()
    reader.take(16)
    reader.u32()      # league game identifier
    players = {side: reader.u32() for side in SIDES}
    clubs = {side: reader.u32() for side in SIDES}
    arena, league, _, ai, complete, ranked = reader.take(6)
    if version not in ("1.00", "1.08"):
        raise WireError("unsupported Show 20 result version")
    update_word = reader.u32() if version == "1.08" else None
    innings, _ = reader.u32(), reader.u32()
    totals, mission_stats = {}, {}
    for side in SIDES:
        words = struct.unpack("<35I", reader.take(35 * 4))
        totals[side] = {"hits": words[0], "runs": words[7], "errors": words[17]}
        mission_stats[side] = {"hits": words[0], "home_runs": words[3], "strikeouts": words[27]}
    if reader.take(1) != b"\x1a":
        raise WireError("invalid game_data counter marker")
    reader.take(26 * 4)
    game_log = "".join(char for char in reader.string() if ord(char) >= 32 or char in "\t\r\n")
    key = report_id(raw_id)
    if key is None:
        raise WireError("invalid game UUID")
    result = dict(uuid=raw_id, key=key, game_type=game_type, outcome=outcome, mode=mode, sub_mode=sub_mode, team=team,
                  stadium=stadium, players=players, clubs=clubs, arena=arena, league=league, ai=ai, complete=complete,
                  ranked=ranked, innings=innings, totals=totals, mission_stats=mission_stats, game_log=game_log)
    if update_word is not None:
        result["update_word"] = update_word
    return result


def inning_runs(game_log, totals):
    score = {side: {} for side in SIDES}
    parts = re.split(r"\^c1\^Inning (\d+):\^c0\^", game_log)
    for inning, section in zip(parts[1::2], parts[2::2]):
        halves = re.findall(r"\^n\^Runs: (\d+) Hits: \d+ Walks: \d+ Errors: \d+ Pitches: \d+", section)
        for side, runs in zip(reversed(SIDES), halves):
            score[side][str(int(inning))] = int(runs)
    for side in SIDES:
        if sum(score[side].values()) != totals[side]["runs"]:
            score[side].clear()
    return score


def match_outcome(result, mine, rival):
    home, away = (result["totals"][side]["runs"] for side in SIDES)
    finished = (result["outcome"] == "FINISHED" and result["complete"] == 1
                and result["innings"] > 0 and home != away)
    return finished, result["totals"][mine]["runs"] > result["totals"][rival]["runs"]


def arena_roster(groups):
    # Play vs CPU's roster reader (0x138b9b0) builds every batting order from the rwodh_*/lwodh_*
    # fields only, so a DH never bats there. Sending the DH order in those fields was tried on
    # 2026-12-06 (walk-20261206-003627): the client put the starting pitcher in the DH's batting
    # slot instead, so the no-DH fields keep the pitcher-bats order.
    roster = ET.Element("arena_players")
    rows = [card for group in GROUP_SIZES for card, _, _ in groups[group]]
    roster.set("total", str(len(rows)))
    if not rows:
        return roster
    for attr in ("attribute_names", "appearance_names", "stat_names"):
        roster.set(attr, rows[0].get(attr, ""))

    def player(card, role=0, slot=0, **assignments):
        attrs = {k: v for k, v in card.items() if k not in (
            "attribute_names", "appearance_names", "stat_names", "card_team_id", "card_team_name", "collection_texture",
        )}
        card_team(attrs, card)
        attrs.update(item_id=card["id"], is_active="true")
        attrs.update({key: str(value) for key, value in assignments.items()})
        attrs.update(pitching_role=str(role), pitching_position=str(slot))
        node(roster, "arena_player", **attrs)

    no_dh_order = 0
    for index, (card, position, _) in enumerate(groups["lineup"]):
        slots = dict(rwdh_pos=position, lwdh_pos=position, rwdh_ord=index, lwdh_ord=index)
        if position != 9:
            slots.update(rwodh_pos=position, lwodh_pos=position, rwodh_ord=no_dh_order, lwodh_ord=no_dh_order)
            no_dh_order += 1
        player(card, **slots)
    for card, _, _ in groups["bench"]:
        player(card)
    for index, (card, _, _) in enumerate(groups["starters"]):
        slots = dict(rwodh_pos=0, lwodh_pos=0, rwodh_ord=8, lwodh_ord=8) if index == 0 else {}
        player(card, 1, index, **slots)
    bullpen = sorted(groups["relief"], key=lambda row: row[0]["role"] != "2")
    roles = [(2, 0), (3, 0), (3, 1), (4, 0), (4, 1), (4, 2), (4, 3), (5, 0)]
    for (card, _, _), (role, slot) in zip(bullpen, roles):
        player(card, role, slot)
    return roster


class CpuGames:
    def __init__(self, profile, log, progression, *, uniform="boston", innings=None, difficulty=None, version="1.00"):
        self.profile = profile
        self.version = version
        self.log = log
        self.progression = progression
        self.uniform = uniform
        self.innings = innings
        self.difficulty = difficulty
        self.preset_served = False
        stock = defaultdict(list)
        for card, _ in profile.catalog.values():
            club = int(card["team_id"])
            if club < 30 and int(card["id"]) == DISC_ITEM_OFFSET + int(card["roster_player_id"]):
                stock[club].append(card)
        self.clubs = {}
        for club, cards in stock.items():
            squad = pick_squad(cards, stock_club=True)
            if squad:
                self.clubs[club] = (cards[0]["team_name"], {
                    group: [(profile.catalog[item][0], position, order)
                            for order, (item, position) in enumerate(rows, 1)]
                    for group, rows in squad.items()
                })

    def team_list(self):
        board = ET.Element("vscpu_value")
        for difficulty in DIFFICULTIES:
            level = node(board, "skill_level", name=difficulty)
            for club, (_, groups) in sorted(self.clubs.items()):
                hitters = [card for group in ("lineup", "bench") for card, _, _ in groups[group]]
                pitchers = [card for group in ("starters", "relief") for card, _, _ in groups[group]]
                node(level, "team", team_id=club, division=DIVISIONS[club // 5],
                     ovr_val=average_rating(hitters + pitchers, "rank"),
                     con_val=average_rating(hitters, "contact_left", "contact_right"),
                     pwr_val=average_rating(hitters, "power_left", "power_right"),
                     pit_val=average_rating(pitchers, "rank"), def_val=average_rating(hitters, "fielding_ability"),
                     spd_val=average_rating(hitters, "speed"), record="0-0", team_avg=".000", team_era="0.00",
                     common=0, bronze=0, silver=0, gold=0, diamond=0)
        return response(board)

    def mine(self):
        sizes = GROUP_SIZES if self.profile.has_dh else NO_DH_GROUP_SIZES
        return {group: list(self.profile.lineup_cards(group))[:size] for group, size in sizes.items()}

    def opponent(self, club):
        name, groups = self.clubs[club]
        team = dict(id=club, name=name, abbreviation=ABBREVIATIONS[club], location="")
        return team, groups

    def view_team(self, params):
        club = request_number(params, "team_id", -1, TEAM_ID)
        me = self.profile.data["team"]
        saved = self.profile.data.get("cpu", {})
        if club in self.clubs:
            team, groups = self.opponent(club)
            wins = losses = 0
        elif club in (-1, TEAM_ID):
            team, groups = me, self.mine()
            wins, losses = saved.get("wins", 0), saved.get("losses", 0)
            if team is not None and self.uniform == "boston":
                team = dict(team, stock_uniform=BOSTON_CLUB)
        else:
            raise DDRequestError("That CPU club is unavailable.")
        roster = arena_roster(groups)
        if len(roster):
            self.log(f"[show20] cpu_roster team={team['id']} players={len(roster)}")
            if team["id"] == TEAM_ID:
                if self.uniform == "boston":
                    home, away = BOSTON_UNIFORMS
                    self.log(f"[show20] cpu_uniform team={TEAM_ID} club=BOS home={home} away={away}")
                else:
                    self.log(f"[show20] cpu_uniform team={TEAM_ID} custom=1")
        has_dh = any(position == 9 for _, position, _ in groups["lineup"])
        return team_response(team, has_dh, roster=roster, wins=wins, losses=losses)

    @staticmethod
    def allocate_id(cpu):
        game_id = cpu.get("next_id", 1)
        cpu["next_id"] = game_id + 1
        return game_id

    @staticmethod
    def pending(state):
        cpu = state.setdefault("cpu", {})
        if not cpu.get("pending"):
            cpu["pending"] = {"id": CpuGames.allocate_id(cpu)}
        return cpu["pending"]

    def create(self, params):
        if not self.profile.data["team"] or not self.profile.data.get("squad"):
            raise DDRequestError("Create a complete Diamond Dynasty squad first.")
        if params.get("game[game_type]", "ARENA") != "ARENA":
            raise DDRequestError("Only local Diamond Dynasty CPU games are available.")
        state = copy.deepcopy(self.profile.data)
        pending = self.pending(state)
        self.profile.save(state)
        self.log(f"[show20] cpu_setup id={pending['id']}")
        return response(ET.Element("game", id=str(pending["id"])))

    def loading(self, params, *, save=True):
        teams = {side: request_number(params, f"{side}_team_id", -1, TEAM_ID) for side in SIDES}
        if list(teams.values()).count(TEAM_ID) != 1:
            raise DDRequestError("The loading request must name the local Diamond Dynasty team.")
        opponent = next(team for team in teams.values() if team != TEAM_ID)
        if opponent not in self.clubs:
            raise DDRequestError("That CPU club is unavailable.")
        mine = self.mine()
        sizes = GROUP_SIZES if self.profile.has_dh else NO_DH_GROUP_SIZES
        if any(len(mine[group]) != size for group, size in sizes.items()):
            raise DDRequestError("Create a complete Diamond Dynasty squad first.")
        _, rivals = self.opponent(opponent)
        cards = ET.Element("cards")
        for side in SIDES:
            groups = mine if teams[side] == TEAM_ID else rivals
            # The loading preview looks up batting-order players and splits sides after row 18.
            for group in ("lineup", "bench", "starters"):
                for card, _, _ in groups[group]:
                    attrs = face(card, bat_hand=card.get("bat_hand", 0), throw_hand=card.get("throw_hand", 0),
                                 is_live_set=int(card.get("series") == "Live"))
                    ET.SubElement(cards, "player", attrs)
        if save:
            state = copy.deepcopy(self.profile.data)
            game = self.pending(state)
            game["teams"] = teams
            if self.difficulty and self.preset_served:
                game["difficulty"] = self.difficulty
            else:
                game.pop("difficulty", None)
            self.profile.save(state)
            self.log(f"[show20] cpu_loading id={game['id']} home={teams['home']} away={teams['away']} cards={len(cards)}")
        uniforms = ET.Element("uniforms")
        for side in SIDES:
            is_local = teams[side] == TEAM_ID
            uniform = ET.SubElement(uniforms, side)
            if is_local and self.uniform == "boston":
                uniform.set("stock_uniform", str(BOSTON_CLUB))
                uniform.set("ordinal", str(BOSTON_UNIFORMS[SIDES.index(side)]))
            elif not is_local:
                uniform.set("stock_uniform", str(teams[side]))
        return response(cards, ET.Element("tourncheck", home="0", away="0"), uniforms)

    def upload(self, blob):
        if not blob:
            raise DDRequestError("The CPU result has no game_data.")
        try:
            result = decode_result(blob, version=self.version)
        except WireError as error:
            raise DDRequestError(f"Invalid Show 20 game_data: {error}.") from error
        key = result.pop("key")
        current = self.profile.data.get("cpu", {})
        if key in current.get("games", {}):
            self.log(f"[show20] cpu_result uuid={key} replay=1 stubs=0 xp=0")
            return response()
        update = f" version=1.08 update_word={result['update_word']:#010x}" if "update_word" in result else ""
        self.log(f"[show20] cpu_upload uuid={key} bytes={len(blob)} mode={result['mode']} "
                 f"sub_mode={result['sub_mode']} arena={result['arena']} ai={result['ai']} "
                 f"innings={result['innings']} complete={result['complete']}{update}")
        mine, rival, club = self.matchup(result)
        teams = {mine: TEAM_ID, rival: club}
        pending = current.get("pending") or {}
        if pending.get("teams", teams) != teams:
            raise DDRequestError("The result does not match the selected CPU matchup.")

        state = copy.deepcopy(self.profile.data)
        game = self.pending(state)
        record = self.record_match(state, result, mine, rival, club, game["id"])
        # INFERRED local verification: native requests do not transmit the
        # selected difficulty in the known fields. Credit the preset only.
        if (result["sub_mode"] == 3 and record["finished"] and result["totals"][mine]["runs"] >
                result["totals"][rival]["runs"] and club == 2 and game.get("difficulty") == "All-Star"):
            record["tier_rewards"].extend(self.progression.award_player_program(
                state, GRANDERSON_PROGRAM, GRANDERSON_CPU_GOAL, GRANDERSON_CPU_POINTS))
        cpu = state["cpu"]
        cpu.setdefault("games", {})[key] = record
        cpu["last"] = key
        cpu["pending"] = None
        self.profile.save(state)
        self.log_match(key, record)
        return response()

    def matchup(self, result):
        if (result["game_type"], result["mode"], result["arena"], result["ai"], result["ranked"], result["team"]) != (
                "ARENA", 6, 1, 1, 0, TEAM_ID):
            raise DDRequestError("The result is outside local Diamond Dynasty Play vs CPU.")
        sides = [side for side in SIDES if result["players"][side] == ACCOUNT_ID]
        if len(sides) != 1 or self.profile.data["team"] is None:
            raise DDRequestError("The result must name the local account once.")
        mine = sides[0]
        rival = "away" if mine == "home" else "home"
        club = result["clubs"][rival]
        if club not in self.clubs:
            raise DDRequestError("The CPU club in the result is unavailable.")
        return mine, rival, club

    def record_match(self, state, result, mine, rival, club, game_id, *, bonus=0):
        finished, won = match_outcome(result, mine, rival)
        opponent, _ = self.opponent(club)
        identities = {mine: dict(self.profile.data["team"], owner_id=ACCOUNT_ID, owner_name=PROFILE),
                      rival: dict(opponent, owner_id=0, owner_name="CPU")}
        cpu = state.setdefault("cpu", {})
        cpu.setdefault("xp", 0)
        prior_stubs = state["wallet"]["stubs"]
        xp, mission_rows, receipts = 0, [], []
        if finished:
            state["wallet"]["stubs"] = min(prior_stubs + STUBS_PER_GAME + bonus, WALLET_LIMIT)
            xp, mission_rows, receipts = self.progression.settle(state, result["mission_stats"][mine], won, XP_PER_GAME)
        stubs = state["wallet"]["stubs"] - prior_stubs
        cpu["wins"] = cpu.get("wins", 0) + int(finished and won)
        cpu["losses"] = cpu.get("losses", 0) + int(finished and not won)
        return dict(result, id=game_id, mine=mine, teams=identities, stubs=stubs, xp=xp, finished=finished,
                    wins=cpu["wins"], losses=cpu["losses"], created_at=int(time.time()),
                    line=inning_runs(result["game_log"], result["totals"]), mission_progress=mission_rows,
                    tier_rewards=receipts)

    def log_match(self, key, result):
        totals = result["totals"]
        self.log(f"[show20] cpu_result uuid={key} id={result['id']} sub_mode={result['sub_mode']} "
                 f"home={totals['home']['runs']} away={totals['away']['runs']} finished={int(result['finished'])} "
                 f"replay=0 stubs={result['stubs']} xp={result['xp']}")
        if result["finished"]:
            self.progression.log_result(key, result["mission_progress"], result["tier_rewards"],
                                        self.profile.data["cpu"]["xp"])

    def result_reply(self, name, params, *, resolve_reused_uuid=False):
        cpu = self.profile.data.get("cpu", {})
        history = cpu.get("games", {})
        if name == "mlb_game.view":
            games = ET.Element("games")
            for record in sorted(history.values(), key=lambda row: -row["id"]):
                game = game_node(record)
                game.attrib.pop("game_log", None)
                games.append(game)
            return response(games)
        if "uuid" in params:
            key = report_id(params["uuid"])
            if resolve_reused_uuid and key:
                record = max((row for row in history.values() if report_id(row["uuid"]) == key),
                             key=lambda row: row["id"], default=None)
            else:
                record = history.get(key)
        elif "id" in params or "game_id" in params:
            index = str(params.get("id", params.get("game_id")))
            record = next((row for row in history.values() if str(row["id"]) == index), None)
        else:
            record = None if cpu.get("pending") else history.get(cpu.get("last"))
        if name in ("mlb_game.view_post_game", "mlb_game.view_post_game2"):
            post = ET.Element("post_game", xp_earned=str(record["xp"] if record else 0),
                              stubs_earned=str(record["stubs"] if record else 0), earned_tickets="0")
            self.progression.postgame(post, record)
            return response(post)
        if record is None:
            return response()
        if name == "mlb_game.view_details":
            return response(game_node(record))
        tag = "arena_game_summary" if name == "arena_game.summary" else "arena_game_details"
        self.log(f"[show20] cpu_summary uuid={report_id(record['uuid'])} outcome={record['outcome']} "
                 f"innings={record['innings']} ratings=0")
        return summary(record, tag)

    def reply(self, name, params, blobs):
        if name == "arena_team.view_cpu_teams":
            return self.team_list()
        if name in ("arena_team.view", "arena_team.view_by_team"):
            return self.view_team(params)
        if name == "game_player.create_game_and_join_server_cpu":
            return self.create(params)
        if name == "arena_squad.get_loading_screen":
            return self.loading(params)
        if name == "game_option.view":
            if (self.innings is None and self.difficulty is None) or params.get("game_type") != "ARENA":
                return response()
            innings = self.innings or 9
            options = ET.Element("game_options", SHORT_GAME_OPTIONS, innings=str(innings))
            if self.difficulty:
                options.attrib.update(hitting_difficulty=self.difficulty, pitching_difficulty=self.difficulty)
                self.preset_served = True
            self.log(f"[show20] cpu_game_options game_type=ARENA innings={innings}")
            return response(options)
        if name == "player.set_player_settings":
            return response()
        if name == "mlb_game.create":
            return self.upload(blobs.get("game_data", b""))
        return self.result_reply(name, params)


def game_node(record, teams=None):
    if teams is None:
        teams = record["teams"]
    game = ET.Element("game", id=str(record["id"]), uuid=record["uuid"], innings=str(record["innings"]),
                      game_log=record["game_log"], created_at=str(record["created_at"]))
    for side in SIDES:
        team = teams[side]
        game.set(f"{side}_player_id", str(record["players"][side]))
        game.set(f"{side}_name", team["name"])
        game.set(f"{side}_full_id", team["owner_name"])
        for stat, amount in record["totals"][side].items():
            game.set(f"{side}_{stat}", str(amount))
    for inning in map(str, range(1, 10)):
        game.set(f"inning_{inning}", inning)
        for side in SIDES:
            game.set(f"{side}_runs_{inning}", str(record["line"][side].get(inning, "-")))
    return game


def summary(record, tag):
    teams = {side: dict(team) for side, team in record["teams"].items()}
    mine = record["mine"]
    other = "away" if mine == "home" else "home"
    label = teams[mine]
    if label["name"].strip().casefold() in ("", "none"):
        label["name"] = label["location"].strip() or label.get("abbreviation") or "Local Club"
        label["location"] = " "
    # This screen uses the team ID for the logo. The match ledger retains the DD team ID.
    label["id"] = BOSTON_CLUB

    finished = record["finished"]
    if finished:
        winner, loser = sorted(SIDES, key=lambda side: -record["totals"][side]["runs"])
        result_detail = "Final"
    elif record["outcome"] == "QUIT":
        winner, loser = other, mine
        result_detail = "Quit by local player"
    else:
        winner = loser = None
        result_detail = "Game ended"
    date = datetime.datetime.fromtimestamp(record["created_at"]).date().isoformat()
    root = ET.Element(tag)
    root.attrib.update(winning_team=teams[winner]["name"] if winner else "No decision",
                       home_won=str(int(winner == "home")), sub_mode=str(record["sub_mode"]),
                       is_ai_game="true", is_winning_team="true" if finished and winner == record["mine"] else "false",
                       game_type=record.get("game_label", "Play vs. CPU"), created_at=date, display_index="0",
                       wins=str(record["wins"]), losses=str(record["losses"]), tickets_earned="0",
                       cum_wins=str(record["wins"]), stubs_earned=str(record["stubs"]), xp_earned=str(record["xp"]))
    # Compiled summary paths keyed by 0xec726f5d, 0x8d706872 and 0xbe161c74.
    root.attrib.update(s_____99z7rvf5xb__="0", s_____99z94war_a_9="0", s_____9z99alst9_z9="0")
    for prefix, side in (("home", "home"), ("away", "away"), ("win", winner), ("lose", loser)):
        for color in ("hue", "saturation", "brightness"):
            root.set(f"{prefix}_primary_{color}", str(teams.get(side, {}).get(f"primary_{color}", 0)))
    for reward in ("reward1", "reward2", "reward3", "reward4", "reward5", "cum_reward1", "cum_reward2",
                   "cum_reward3", "cum_reward4"):
        root.set(reward, str(record["wins"] + 1))
    game = game_node(record, teams)
    # The compact result caption in the compiled screen uses hash 0xf96a6a7c.
    game.set("s_____99z9vvcviz_3", result_detail)
    root.append(game)
    for side in SIDES:
        team = teams[side]
        node(root, f"{side}_team", id=team["id"], name=team["name"], location=team["location"] or " ",
             owner_id=team["owner_id"], owner_name=team["owner_name"], rating_init=0, rating_change=0, rating_end=0)
    return response(root)
