"""Opt-in local Conquest starter campaign."""

import copy
import hashlib
import xml.etree.ElementTree as ET

from cpu import DIFFICULTIES, SHORT_GAME_OPTIONS, SIDES, decode_result, match_outcome, report_id, report_sub_mode
from dd import DDRequestError, TEAM_ID, bounded_int, request_number, response
from progression import node
from protocol import WireError


PREFIX = "arena_quests."
SUB_MODE = 7
CHALLENGE = 62001
NAME = "Fenway Foothold"
PREVIEW = "CONQUEST_STARTER_PREVIEW"
INNINGS = 3
OPPONENT = 1
MINE, EMPTY = 30, 63
HOME, FRONT, STRONGHOLD = 107, 108, 109
CAPITALS = {HOME, STRONGHOLD}
CELLS = {106: (MINE, 2), HOME: (MINE, 8), FRONT: (MINE, 5), STRONGHOLD: (OPPONENT, 5)}
CAPTURE_STUBS = 300
ATTACK, STEAL, REINFORCE, MOVE, VICTORY = 0, 3, 4, 5, 8
TURN_PHASE = {ATTACK: STEAL, STEAL: REINFORCE, REINFORCE: MOVE, MOVE: ATTACK}

# The base executable uses these masks in row and most-significant-bit order.
GRID_MASKS = (
    0x08000000, 0x3FC000C6, 0x1FFFF0FB, 0x3FFFFEFE, 0x3FFFFFFE, 0x7FFFFFFE,
    0x7FFFFFFC, 0x7FFFFFF8, 0x3FFFFFF8, 0x3FFFFFF8, 0x3FFFFFF8, 0x3FFFFFF0,
    0x0FFFFFF0, 0x07FFFFE0, 0x00FFFFE0, 0x001FFFE0, 0x000BCC70, 0x00038030, 0x00018010,
)
GRID_SIZE = sum(mask.bit_count() for mask in GRID_MASKS)
NEIGHBORS = {tile: {other for other in (tile - 1, tile + 1) if other in CELLS} for tile in CELLS}

MAP_WRITES = {PREFIX + key for key in (
    "update_active", "restart", "skip_phase", "reinforce", "move", "challenge_team_view", "fight",
)}
MAP_ROUTES = MAP_WRITES | {PREFIX + key for key in (
    "view_challenges", "view", "get_connected_capital", "get_connected_terr", "move_fans_sources",
    "steal_fans_view", "attack_empty", "sim", "def_cards", "def_pick",
)}
HISTORY_ROUTES = {"arena_game.summary", "arena_game.details", "mlb_game.view_details"}
CONQUEST_ROUTES = MAP_ROUTES | HISTORY_ROUTES | {"game_option.view", "mlb_game.create", "arena_squad.get_loading_screen"}


def fresh_run(cycle=1):
    return dict(cycle=cycle, turn=1, phase=ATTACK, pool=0, revision=0, shown=-1, last=None, pending=None,
                cells={str(tile): list(cell) for tile, cell in CELLS.items()})


def number(query, key, limit=0x7fffffff, *, minimum=0):
    try:
        return bounded_int(query.get(key), limit, minimum=minimum)
    except ValueError as error:
        raise DDRequestError(f"Invalid Conquest {key}.") from error


def connected(run, source):
    cells = run["cells"]
    if source not in NEIGHBORS or cells[str(source)][0] != MINE:
        return set()
    seen, to_visit = {source}, [source]
    while to_visit:
        for tile in NEIGHBORS[to_visit.pop()] - seen:
            if cells[str(tile)][0] == MINE:
                seen.add(tile)
                to_visit.append(tile)
    return seen


def connected_reply(ids, tag="con"):
    links = ET.Element("connected")
    for tile in sorted(ids):
        node(links, tag, id=tile)
    return response(links)


def goal(parent, run):
    done = int(run["phase"] == VICTORY)
    award = node(parent, "goal", id=CHALLENGE + 1, number=1, description="Win the stronghold game.",
                 complete=done, is_repeatable=1, display_index=0, has_progress=1,
                 progress_cur=done, progress_max=1, stubs_amount=CAPTURE_STUBS, xp_amount=0, item_id=0)
    node(award, "item", id=0, type_id=0, rarity_id=0, rank=0, name="", texture_name="")


def ack():
    return response(ET.Element("stories"))


class Conquest:
    def __init__(self, profile, cpu, log, *, art_108=False):
        self.profile = profile
        self.cpu = cpu
        self.log = log
        self.texture = "CONQUEST_STARTER" if art_108 else PREVIEW

    def state(self):
        state = copy.deepcopy(self.profile.data)
        conquest = state.setdefault("conquest", {})
        if "run" not in conquest:
            conquest["run"] = fresh_run()
        return state, conquest["run"]

    def chooser(self):
        run = self.profile.data.get("conquest", {}).get("run") or fresh_run()
        group = ET.Element("challenges", auto_load="-1")
        if OPPONENT in self.cpu.clubs:
            board = node(group, "challenge", id=CHALLENGE, name=NAME, description="Take one stronghold in a CPU game.",
                         preview_texture=PREVIEW, texture_name=self.texture, requires_szn=0, timed=0, time_text="")
            goal(node(board, "goals", num_complete=int(run["phase"] == VICTORY)), run)
        self.log(f"[show20] conquest_chooser count={len(group)}")
        return response(group)

    def board(self):
        state, run = self.state()
        pending = run["pending"]
        if pending and pending.get("options") and not any(key in pending for key in ("uuid", "result", "teams")):
            run["pending"] = None
        run["shown"] = run["revision"]
        self.profile.save(state)
        words = [EMPTY << 14] * GRID_SIZE
        fans = territories = 0
        for tile, (owner, mobile) in run["cells"].items():
            tile = int(tile)
            garrison = int(tile == STRONGHOLD and owner == OPPONENT)
            words[tile] = (1 << 21) | (int(tile in CAPITALS) << 20) | (owner << 14) | (mobile << 7) | garrison
            if owner == MINE:
                fans += mobile
                territories += 1
        group = ET.Element("quests")
        cursor = FRONT if run["phase"] == ATTACK else HOME
        node(group, "quest", chal_id=CHALLENGE, turn=run["turn"], phase=run["phase"], start_hex=cursor,
             cap_tally=territories, fan_tally=fans, skip=0, get_story=0, reinforce=run["pool"],
             reinforcements=run["pool"], team_lookup=",".join(map(str, range(31))), bits=",".join(map(str, words)),
             cq___a_a_d_pyxl4=NAME)
        node(node(group, "container", empty=1), "hash", terr_id_me=FRONT,
             terr_id_them=STRONGHOLD, difficulty=0, difficulty_name="Rookie")
        teams = node(group, "teams")
        for club in range(31):
            node(teams, "team", team_id=TEAM_ID if club == MINE else club)
        goals = node(group, "completed_goals")
        if run["phase"] == VICTORY:
            goal(goals, run)
        self.log(f"[show20] conquest_board cycle={run['cycle']} turn={run['turn']} phase={run['phase']} "
                 f"territories={territories} fans={fans} pool={run['pool']}")
        return response(group)

    def play(self, run, source, target):
        if OPPONENT not in self.cpu.clubs or not self.profile.data.get("squad"):
            raise DDRequestError("Conquest requires a complete DD squad and the opponent club roster.")
        if target != STRONGHOLD or run["cells"][str(target)][0] != OPPONENT:
            raise DDRequestError("Choose the enemy stronghold.")
        if source == -1:
            if run["phase"] != STEAL or run["cells"][str(target)][1] == 0:
                raise DDRequestError("There are no Steal Fans games at this phase.")
        elif (run["phase"] != ATTACK or target not in NEIGHBORS.get(source, ())
              or run["cells"][str(source)][0] != MINE or run["cells"][str(source)][1] < 2):
            raise DDRequestError("Attack the stronghold from an adjacent tile with at least two fans.")
        pending = run["pending"]
        if pending and (pending["source"], pending["target"]) == (source, target):
            return pending
        if pending and ("uuid" in pending or "result" in pending):
            raise DDRequestError("Finish the pending Conquest game.")
        pending = {"source": source, "target": target, "revision": run["revision"]}
        run["pending"] = pending
        return pending

    def change(self, route, query):
        state, run = self.state()
        phase = run["phase"]
        stamp = [route, query]
        if run["last"] == stamp and run["shown"] != run["revision"]:
            return ack()
        pending = run["pending"]
        if route != "restart" and pending and any(key in pending for key in ("uuid", "result")):
            raise DDRequestError("Finish the pending Conquest game or restart the map.")
        if route == "restart":
            replacement = fresh_run(run["cycle"] + 1)
            state["conquest"]["run"] = run = replacement
        elif route == "skip_phase":
            if phase == VICTORY:
                return ack()
            run["phase"] = TURN_PHASE[phase]
            run["pool"] = self.growth(run) if phase == STEAL else 0
            if phase == MOVE:
                run["turn"] += 1
        elif route == "reinforce":
            tile, amount = number(query, "terr_id"), number(query, "amount", 127, minimum=1)
            if phase != REINFORCE or tile not in connected(run, HOME):
                raise DDRequestError("Reinforce a connected territory during Reinforce.")
            dest = run["cells"][str(tile)]
            if amount > min(run["pool"], 127 - dest[1]):
                raise DDRequestError("The territory or reinforcement pool cannot hold that move.")
            dest[1] += amount
            run["pool"] -= amount
        else:
            origin, tile = number(query, "terr_from_id"), number(query, "terr_to_id")
            amount = number(query, "amount", 127, minimum=1)
            if phase != MOVE or tile == origin or tile not in connected(run, origin):
                raise DDRequestError("Move fans between connected territories during Move.")
            src, dest = (run["cells"][str(n)] for n in (origin, tile))
            if amount >= src[1] or amount > 99 - dest[1]:
                raise DDRequestError("Leave one fan at the source and at most 99 at the destination.")
            src[1] -= amount
            dest[1] += amount
        run.update(last=stamp, pending=None, revision=run["revision"] + 1)
        self.profile.save(state)
        self.log(f"[show20] conquest_{route} cycle={run['cycle']} turn={run['turn']} phase={run['phase']} "
                 f"pool={run['pool']} revision={run['revision']}")
        return ack()

    @staticmethod
    def growth(run):
        return max(1, sum(owner == MINE for owner, _ in run["cells"].values()) // 3)

    def map_reply(self, route, query):
        if route == "view_challenges":
            return self.chooser()
        if route == "view":
            return self.board()
        if route in ("sim", "attack_empty"):
            raise DDRequestError("Win a CPU game to capture the active enemy territory.")
        if route in ("def_cards", "def_pick"):
            raise DDRequestError("Defender assignments are unavailable on this map.")
        if route in ("skip_phase", "move", "reinforce", "restart"):
            return self.change(route, query)
        if route == "fight":
            return self.fight(query)
        state, run = self.state()
        if route == "update_active":
            if number(query, "challenge_id") != CHALLENGE:
                raise DDRequestError("Choose the local Conquest map.")
            self.profile.save(state)
            return response()
        if route == "challenge_team_view":
            source = number(query, "terr_id_from", minimum=-1)
            target = number(query, "terr_id_to")
            self.play(run, source, target)
            self.profile.save(state)
            matchup = ET.Element("challenge", bar_pos="4", cq________a_6cvl="Stronghold")
            for label in DIFFICULTIES:
                node(matchup, "skill_level", name=label, locked=0)
            return response(matchup)
        if route == "steal_fans_view":
            root = ET.Element("steal_fans")
            teams = node(root, "teams")
            owner, mobile = run["cells"][str(STRONGHOLD)]
            if run["phase"] == STEAL and owner == OPPONENT and mobile and OPPONENT in self.cpu.clubs:
                team, _ = self.cpu.opponent(OPPONENT)
                row = node(teams, "team", team_id=OPPONENT, team_name=team["name"], aux=mobile + 1)
                for index, name in enumerate(DIFFICULTIES):
                    node(row, "skill", skill_name=name, value=min(index + 1, mobile), terr_id=STRONGHOLD)
            return response(root)
        if route == "get_connected_capital":
            return connected_reply(tile for tile in connected(run, HOME) if run["cells"][str(tile)][1] < 127)
        if route == "get_connected_terr":
            source = number(query, "terr_id")
            return connected_reply(tile for tile in connected(run, source) - {source} if run["cells"][str(tile)][1] < 99)
        return connected_reply((tile for tile in connected(run, HOME) if run["cells"][str(tile)][1] > 1), "owned")

    def options(self):
        state, run = self.state()
        if run["phase"] == STEAL:
            battle = self.play(run, -1, STRONGHOLD)
        else:
            battle = run["pending"]
        if not battle:
            raise DDRequestError("Select a Conquest matchup first.")
        battle["options"] = True
        self.profile.save(state)
        self.log(f"[show20] conquest_options game_type=ARENACONQ sub_mode={SUB_MODE} innings={INNINGS}")
        return response(ET.Element("game_options", SHORT_GAME_OPTIONS, innings=str(INNINGS)))

    def loading(self, query):
        run = self.profile.data.get("conquest", {}).get("run", {})
        battle = run.get("pending")
        teams = {side: request_number(query, f"{side}_team_id", -1, TEAM_ID) for side in SIDES}
        if not battle or not (battle.get("options") or battle.get("uuid")) or set(teams.values()) != {OPPONENT, TEAM_ID}:
            return None
        body = self.cpu.loading(query, save=False)
        state, run = self.state()
        run["pending"]["teams"] = teams
        self.profile.save(state)
        self.log(f"[show20] conquest_loading home={teams['home']} away={teams['away']} cards=36")
        return body

    def fight(self, query):
        source, target = number(query, "terr_from", minimum=-1), number(query, "terr_id")
        skill = number(query, "skill_level", len(DIFFICULTIES) - 1)
        key = report_id(query.get("uuid"))
        if key is None or number(query, "action") != 1:
            raise DDRequestError("Invalid Conquest fight.")
        state, run = self.state()
        receipts = state["conquest"].get("receipts", {})
        if not run["pending"] and any((row["uuid"], row["source"], row["target"], row["skill"]) ==
                                      (key, source, target, skill) for row in receipts.values()):
            return response()
        battle = self.play(run, source, target)
        if battle.get("uuid", key) != key or battle.get("skill", skill) != skill:
            raise DDRequestError("This Conquest fight already has a different binding.")
        if "result" in battle and report_id(battle["result"]["uuid"]) != key:
            raise DDRequestError("The fight and uploaded game have different IDs.")
        battle.update(uuid=key, skill=skill)
        self.log(f"[show20] conquest_fight uuid={key} source={source} target={target} skill={skill}")
        return self.settle(state, run)

    def upload(self, blob):
        try:
            if report_sub_mode(blob) != SUB_MODE:
                return None
            result = decode_result(blob, version=self.cpu.version)
        except WireError:
            return None
        key = result.pop("key")
        digest = hashlib.sha256(blob).hexdigest()
        state, run = self.state()
        if digest in state["conquest"].get("receipts", {}):
            self.log(f"[show20] conquest_upload uuid={key} replay=1")
            return response()
        battle = run["pending"]
        if not battle or not (battle.get("options") or battle.get("uuid")):
            raise DDRequestError("Start the selected Conquest game first.")
        if battle.get("uuid", key) != key or battle.get("digest", digest) != digest:
            raise DDRequestError("The upload does not match the selected Conquest fight.")
        mine, rival, club = self.cpu.matchup(result)
        teams = {mine: TEAM_ID, rival: club}
        if club != OPPONENT or result["clubs"][mine] != TEAM_ID or battle.get("teams", teams) != teams:
            raise DDRequestError("The upload teams do not match the Conquest matchup.")
        finished, _ = match_outcome(result, mine, rival)
        if (result["outcome"] not in ("FINISHED", "QUIT", "QUIT_ON")
                or (result["outcome"] == "FINISHED" and (not finished or result["innings"] < INNINGS))):
            raise DDRequestError("The result does not match a finished three-inning Conquest game or a quit.")
        battle.update(result=result, digest=digest, sides=[mine, rival])
        self.log(f"[show20] conquest_upload uuid={key} sub_mode={SUB_MODE} innings={result['innings']} "
                 f"complete={result['complete']} local={mine}")
        return self.settle(state, run)

    def settle(self, state, run):
        battle = run["pending"]
        if "uuid" not in battle or "result" not in battle:
            self.profile.save(state)
            self.log("[show20] conquest_waiting companion=1")
            return response()
        if battle["revision"] != run["revision"]:
            raise DDRequestError("The Conquest board changed during this game.")
        result, key = battle["result"], battle["uuid"]
        mine, rival = battle["sides"]
        finished, won = match_outcome(result, mine, rival)
        bonus = stolen = 0
        source, target = battle["source"], battle["target"]
        if finished and source == -1:
            dest = run["cells"][str(target)]
            stolen = min(dest[1], battle["skill"] + 1) if won else 0
            dest[1] -= stolen
            run.update(phase=REINFORCE, pool=self.growth(run) + stolen)
        elif finished and won:
            src = run["cells"][str(source)]
            run["cells"][str(target)] = [MINE, src[1] - 1]
            src[1] = 1
            run["phase"] = VICTORY
            bonus = CAPTURE_STUBS
        cpu = state.setdefault("cpu", {})
        game_id = self.cpu.allocate_id(cpu)
        record = self.cpu.record_match(state, result, mine, rival, OPPONENT, game_id, bonus=bonus)
        record["game_label"] = "Conquest"
        record_key = f"conquest:{game_id}"
        cpu.setdefault("games", {})[record_key] = record
        cpu["last"] = record_key
        state["conquest"].setdefault("receipts", {})[battle["digest"]] = {
            "uuid": key, "source": source, "target": target, "skill": battle["skill"], "cycle": run["cycle"],
        }
        run.update(revision=run["revision"] + 1, pending=None, last=None)
        self.profile.save(state)
        self.log(f"[show20] conquest_result cycle={run['cycle']} uuid={key} finished={int(finished)} "
                 f"won={int(finished and won)} captured={int(bool(bonus))} stolen={stolen} "
                 f"bonus={bonus} stubs={record['stubs']} xp={record['xp']} phase={run['phase']}")
        self.cpu.log_match(key, record)
        return response()

    def reply(self, name, query, blobs):
        if name in MAP_ROUTES:
            return self.map_reply(name.removeprefix(PREFIX), query)
        if name == "game_option.view" and query.get("game_type") == "ARENACONQ":
            return self.options()
        if name == "arena_squad.get_loading_screen":
            return self.loading(query)
        if name == "mlb_game.create":
            return self.upload(blobs.get("game_data", b""))
        if name in HISTORY_ROUTES:
            return self.cpu.result_reply(name, query, resolve_reused_uuid=True)
        return None
