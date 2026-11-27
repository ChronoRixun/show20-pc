"""Show 20 Moments browser, club rosters, and repeatable attempt settlement."""

import copy
import hashlib
import json
import xml.etree.ElementTree as ET
from contextvars import ContextVar
from dataclasses import asdict

from cpu import ABBREVIATIONS, arena_roster
from dd import DDRequestError, request_number, response, team_response
from moment_content import ART_LARGE, ART_SMALL, GROUP_ID, MOMENTS, SET_ID, SET_PACK, SET_STUBS, SET_XP
from pack_types import BY_KEY
from progression import WALLET_LIMIT, node
from shop import grant_pack


SINGLES = "singles_mission."
MOMENT_SCORE = SINGLES + "score_post"
PROGRAM_SITUATIONS = "arena_tutorial.singles_mission.view_situations"
MOMENT_WRITE_ROUTES = {SINGLES + "view_teams", SINGLES + "reset_mission", MOMENT_SCORE, "raids.start_node"}
MOMENT_ROUTES = {SINGLES + method for method in (
    "get_checksum", "get_groups_list", "view_groups", "view_sets", "view_missions", "view_missions_by_ids",
    "view_situations", "view_progress", "view_group_progress", "view_set_progress",
)} | MOMENT_WRITE_ROUTES | {PROGRAM_SITUATIONS}

EMPTY_TOTALS = {"winning_totals": [], "losing_totals": []}
TEAM_CRITERION_IDS = {-1, 0, 0xffffffff}
GROUP_NAME = "Starter Moments"
SET_NAME = "First Steps"
BROWSER_REVISION = 3
AVAILABLE = 2
COMPLETE = 4


def encode(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def id_list(value, default=()):
    if value is None:
        return tuple(default)
    text = str(value)
    if len(text) > 2048:
        raise DDRequestError("Too many Moments IDs.")
    fields = [part.strip() for part in text.split(",") if part.strip()]
    if any(not field.isascii() or not field.isdecimal() or len(field) > 10 for field in fields):
        raise DDRequestError("Invalid Moments ID list.")
    return tuple(dict.fromkeys(map(int, fields)))


def criteria(moment, losing=False):
    field = moment.loss_field if losing else moment.field
    target = moment.loss_target if losing else moment.target
    label = {
        "batting": {"R": "runs", "HR": "home runs", "H": "hits", "OUTS": "outs made"},
        "pitching": {"K": "strikeouts", "RUNS": "runs allowed"},
    }[moment.mode][field]
    return encode({"stat_binder": 0, "stat_conditions": [
        {"mode": moment.mode, "field": field, "condition": ">=", "value": target, "id": -1,
         "pre": "Reach " if not losing else "Avoid ", "post": f" {label}", "post_singular": f" {label}"},
    ]})


def options(moment):
    start = moment.start
    gameplay = dict(Balks="Off", Ejections="Off", GuessPitch="Off", HittingDifficulty=start.difficulty,
                    PitchingDifficulty=start.difficulty, Injuries="Off", NumInnings=9, PresMode="Fast Play",
                    QuickCounts="Off", Stadium=str(start.stadium), Time="1100", UmpireClosePlays="On",
                    UmpiringAccuracy="Perfect", Weather="0", BlackAndWhiteMode=False, VideoName="",
                    StrikeZone="On", HotZones="Off")
    initial = dict(situationId=moment.id, userCurrentBatter=start.user_batter, cpuCurrentBatter=start.cpu_batter,
                   userCurrentPitcher=start.user_pitcher, cpuCurrentPitcher=start.cpu_pitcher,
                   userCurrentPitcherIsStarter=True, cpuCurrentPitcherIsStarter=True,
                   firstBase=start.runners[0], secondBase=start.runners[1], thirdBase=start.runners[2])
    return encode({"OptionsList": [
        dict(GameplaySetupData=gameplay, OpponentTeamData=dict(TeamType="mlb_team", TeamId=start.opponent),
             UsersTeamData=dict(TeamType="custom_team", TeamId=moment.team_id, allowLineupEditing=False),
             StartingSituationData=initial, DurationData=dict(Type="outs", Value=moment.duration)),
    ]})


def situation(moment):
    start = moment.start
    first, second, third = start.runners
    data = dict(version=1, name=moment.name, inning=start.inning, inningIsTop=start.top, userIsHome=start.home,
                scoreUser=start.user_score, scoreCPU=start.cpu_score, outs=start.outs, balls=start.balls,
                strikes=start.strikes, runnerOnFirst=first >= 0, runnerOnSecond=second >= 0,
                runnerOnThird=third >= 0)
    return ET.Element("Situation", id=str(moment.id), data=encode(data))


def criterion_hint(value):
    flag = str(value).lower()
    if flag in ("", "false", "0", "none"):
        return False
    if flag in ("true", "1", "-1", "4294967295"):
        return True
    raise DDRequestError("The Moment criterion marker is invalid.")


def check_score(moment, query):
    if request_number(query, "game_id", -1, 0) != 0:
        raise DDRequestError("This Moment has one game option, at index zero.")
    data = query.get("data")
    if isinstance(data, str):
        if len(data) > 4096:
            raise DDRequestError("The Moment totals are too large.")
        try:
            data = json.loads(data)
        except (ValueError, RecursionError) as error:
            raise DDRequestError("The Moment totals are invalid.") from error
    if not isinstance(data, dict) or data.keys() != EMPTY_TOTALS.keys():
        raise DDRequestError("Expected winning and losing totals for this Moment.")

    def tally(name, threshold):
        rows = data[name]
        if not isinstance(rows, list) or len(rows) > 1:
            raise DDRequestError("Expected one team criterion for this Moment.")
        if not rows:
            return False
        row, = rows
        if (not isinstance(row, dict) or row.keys() != {"id", "value", "success"}
                or type(row["id"]) is not int or row["id"] not in TEAM_CRITERION_IDS
                or type(row["value"]) is not int or not 0 <= row["value"] <= 0x7fffffff
                or type(row["success"]) not in (bool, int) or row["success"] not in (0, 1)):
            raise DDRequestError("The Moment criterion row is invalid.")
        if bool(row["success"]) != (row["value"] >= threshold):
            raise DDRequestError("The Moment criterion and its stat total disagree.")
        return bool(row["success"])

    won = tally("winning_totals", moment.target)
    lost = tally("losing_totals", moment.loss_target)
    flags = ("winning_criteria_achieved", won), ("losing_criteria_achieved", lost)
    if (won and lost) or any(name in query and criterion_hint(query[name]) != result for name, result in flags):
        raise DDRequestError("The Moment result flags disagree with its criteria.")
    return won, encode(data)


class Moments:
    def __init__(self, profile, cpu, progression, log, *, art_108=False):
        self.profile = profile
        self.cpu = cpu
        self.progression = progression
        self.log = log
        self.moments = {moment.id: moment for moment in MOMENTS
                        if moment.start.user_club in cpu.clubs and moment.start.opponent in cpu.clubs}
        self.teams = {moment.team_id: moment for moment in self.moments.values()}
        self.situation_ids = ContextVar("program_moment_situations", default=())
        self.art_large, self.art_small = ("MOM_1STINN", "MOM_1STINN_SM") if art_108 else (ART_LARGE, ART_SMALL)
        data = [asdict(moment) for moment in self.moments.values()]
        # The guest reuses cached group and set XML while the checksum matches.
        manifest = [BROWSER_REVISION, GROUP_ID, SET_ID, SET_STUBS, SET_XP, SET_PACK, data]
        if art_108:
            manifest.extend((self.art_large, self.art_small))
        self.checksum = hashlib.sha256(encode(manifest).encode()).hexdigest()

    @property
    def progress(self):
        return self.profile.data.get("moments", {})

    def lookup(self, query):
        mid = request_number(query, "mission_id", 0, 0x7fffffff, 1)
        moment = self.moments.get(mid)
        if moment is None:
            raise DDRequestError("That local Moment is unavailable.")
        return moment

    def definition(self, parent, moment, order):
        start = moment.start
        card = moment.card if moment.card in self.profile.catalog else 0
        row = node(parent, "SinglesMission", Id=moment.id, GroupId=GROUP_ID, SetsId=SET_ID,
                   Name=moment.name, Description=moment.objective, Large_Texture=self.art_large,
                   Order=order, StartDate=0, EndDate=0, Timed="False", TimeText="", Repeatable="True", NumRepeats=0,
                   ShowBeforeStart="True", NumGames=1, BuyInCostStubs=0, BuyInCostTix=0,
                   UnlockCriteriaInitialState=AVAILABLE, UnlockCriteriaType=0,
                   UnlockCriteriaDesc="", UnlockCriteriaDetail="{}",
                   WinningCriteriaType=0, WinningCriteriaDetail=criteria(moment),
                   LosingCriteriaType=0, LosingCriteriaDetail=criteria(moment, losing=True),
                   RewardsStubs=moment.stubs, RewardsXp=moment.xp, RewardsTix=0, RewardsItem=card,
                   RewardsItemQty=int(bool(card)), RewardsItemNoSell="True",
                   UserJerseyTeamId=start.user_club, OppJerseyTeamId=start.opponent,
                   UserAbbreviation=ABBREVIATIONS[start.user_club], OppAbbreviation=ABBREVIATIONS[start.opponent],
                   PerGameOptions=options(moment))
        if card:
            reward = self.progression.reward_attrs("card", card)
            record = self.profile.catalog[card][0]
            reward.update(bat_hand=record.get("bat_hand", "0"), throw_hand=record.get("throw_hand", "0"))
            node(row, "item", **reward)

    def browser(self, method, query):
        available = bool(self.moments)
        groups_requested = id_list(query.get("group_ids"), (GROUP_ID,))
        want_group = available and GROUP_ID in groups_requested
        if method == "get_checksum":
            return response(ET.Element("Checksum", value=self.checksum))
        if method == "get_groups_list":
            raid = str(query.get("raid_groups", False)).lower() in ("true", "1")
            return response(ET.Element("SinglesMissionGroups", ids=str(GROUP_ID) if available and not raid else ""))
        if method == "view_groups":
            groups = ET.Element("SinglesMissionGroups")
            if want_group:
                node(groups, "Group", id=GROUP_ID, name=GROUP_NAME, Description="Replayable club-roster challenges.",
                     ddOnly="False", order=0, textureLarge=self.art_large, textureSmall=self.art_small,
                     unlockCriteriaType=0, unlockCriteriaInitialState=AVAILABLE,
                     unlockCriteriaDesc="", unlockCriteriaDetail="{}",
                     TimeText="", EndDate=0)
            self.log(f"[show20] moment_browser groups={len(groups)}")
            return response(groups)
        if method == "view_sets":
            sets = ET.Element("SinglesMissionGroup")
            if want_group:
                node(sets, "Set", Id=SET_ID, GroupId=GROUP_ID, Name=SET_NAME, Description="Win each Moment to earn a pack.",
                     DdOnly="False", Order=0, NumGames=len(self.moments), TextureLarge=self.art_large,
                     TextureSmall=self.art_small, UnlockCriteriaType=0, UnlockCriteriaInitialState=AVAILABLE,
                     UnlockCriteriaDesc="", UnlockCriteriaDetail="{}", TimeText="", EndDate=0, Repeatable="true",
                     RewardsStubs=SET_STUBS, RewardsXp=SET_XP, RewardsTix=0,
                     RewardsItem=0, RewardsItemQty=0, RewardsItemNoSell="False")
            return response(sets)
        cycles = self.progress.get("set_cycles", 0)
        state = COMPLETE if cycles else AVAILABLE
        if method == "view_group_progress":
            groups = ET.Element("SinglesGroupProgress")
            if available and (not groups_requested or want_group):
                node(groups, "Group", group_id=GROUP_ID, state=state, repeats_completed=cycles)
            return response(groups)
        sets = ET.Element("SinglesSetProgress")
        # The guest constructs set_ids from the visible rows, which can be
        # empty before the first progress reply has made the set visible.
        if available and SET_ID in (id_list(query.get("set_ids")) or (SET_ID,)):
            node(sets, "Set", set_id=SET_ID, state=state, repeats_completed=cycles)
            self.log(f"[show20] moment_set_progress set={SET_ID} state={state}")
        return response(sets)

    def definitions(self, method, query):
        if method == "view_missions_by_ids":
            selected = [mid for mid in id_list(query.get("moment_ids")) if mid in self.moments]
            self.situation_ids.set(tuple(selected))
        else:
            selected = self.moments if SET_ID in id_list(query.get("set_ids"), (SET_ID,)) else ()
        rows = ET.Element("SinglesMissionSet", set_id=str(SET_ID))
        for order, mid in enumerate(selected):
            self.definition(rows, self.moments[mid], order)
        self.log(f"[show20] moment_set set={SET_ID} count={len(rows)}")
        return response(rows)

    def view_progress(self, query):
        group = ET.Element("SinglesMissionProgress")
        active = self.progress.get("active")
        for mid in id_list(query.get("mission_ids")) or self.moments:
            if mid not in self.moments:
                continue
            wins = self.progress.get("wins", {}).get(str(mid), 0)
            complete = wins and (active is None or active["moment"] != mid)
            node(group, "Mission", mission_id=mid, state=COMPLETE if complete else AVAILABLE, games_completed=0,
                 repeats_completed=wins, data=encode(EMPTY_TOTALS))
        return response(group)

    def program_goals(self):
        wins = self.progress.get("wins", {})
        return [dict(id=moment.id, name=moment.name, description=moment.objective, tickets=moment.program_stars,
                     progress_current=int(bool(wins.get(str(moment.id)))), progress_max=1)
                for moment in self.moments.values() if moment.program_stars]

    def arm(self, moment, retry=False):
        existing = self.progress.get("active")
        if existing and existing["moment"] == moment.id and existing.get("revision") == self.checksum:
            attempt = existing["attempt"]
            resumed = 1
        else:
            state = copy.deepcopy(self.profile.data)
            progress = state.setdefault("moments", {})
            attempt = progress.get("sequence", 0) + 1
            progress.update(sequence=attempt, active={"moment": moment.id, "attempt": attempt, "revision": self.checksum})
            self.profile.save(state)
            resumed = 0
        self.log(f"[show20] moment_attempt moment={moment.id} attempt={attempt} retry={int(retry)} resumed={resumed}")

    def roster(self, query):
        ids = id_list(query.get("team_ids"))
        moment = self.teams.get(ids[0]) if len(ids) == 1 else None
        if moment is None or "raid_team_id" in query:
            raise DDRequestError("That Moment club roster is unavailable.")
        start = moment.start
        club = start.user_club
        team, squad = self.cpu.opponent(club)
        players = arena_roster(squad)
        if len(players) != 26:
            raise DDRequestError("The Moment requires a 26-player club roster.")
        teams = dict(team, id=moment.team_id, jersey_team_id=club, jersey_index=0, jersey_index_away=0, use_dh="true")
        self.arm(moment)
        self.log(f"[show20] moment_roster moment={moment.id} club={club} opponent={start.opponent} players=26")
        self.log(f"[show20] moment_setup moment={moment.id} inning={start.inning} half={'top' if start.top else 'bottom'} "
                 f"score={start.user_score}-{start.cpu_score} count={start.balls}-{start.strikes} outs={start.outs} "
                 f"runners={','.join(map(str, start.runners))} batter={start.user_batter}")
        return team_response(teams, has_dh=True, roster=players)

    def reset(self, moment):
        active = self.progress.get("active")
        if active and active["moment"] == moment.id:
            state = copy.deepcopy(self.profile.data)
            state["moments"]["active"] = None
            self.profile.save(state)
        self.log(f"[show20] moment_reset moment={moment.id}")
        return response()

    def retry(self, query):
        if query:
            return None
        active = self.progress.get("active")
        if active and active["moment"] in self.moments:
            self.arm(self.moments[active["moment"]], retry=True)
            return response(ET.Element("raid", started="1"))
        mid = self.progress.get("last")
        record = self.progress.get("scores", {}).get(str(mid))
        if mid not in self.moments or not record or record["won"]:
            return None
        self.arm(self.moments[mid], retry=True)
        return response(ET.Element("raid", started="1"))

    def settle(self, moment, query, *, new_request=False):
        won, data = check_score(moment, query)
        key = str(moment.id)
        previous = self.progress
        active = previous.get("active")
        saved = previous.get("scores", {}).get(key)
        implicit = not active or active["moment"] != moment.id
        if not implicit:
            if active.get("revision") != self.checksum:
                raise DDRequestError("Reload the Moment after a local starting-situation change.")
            attempt = active["attempt"]
        else:
            if not new_request and saved and saved["data"] == data and saved["won"] == won:
                self.log(f"[show20] moment_score moment={moment.id} attempt={saved['attempt']} replay=1 stubs=0 xp=0")
                return saved["response"]
            attempt = previous.get("sequence", 0) + 1

        state = copy.deepcopy(self.profile.data)
        progress = state.setdefault("moments", {})
        wins = progress.setdefault("wins", {})
        cycle = progress.get("set_cycles", 0)
        current = wins.get(key, 0)
        wallet = state["wallet"]
        initial_stubs = wallet["stubs"]
        item = pack = xp = 0
        tiers = []
        set_completed = False
        if won:
            current += 1
            wins[key] = current
            stubs, xp = moment.stubs, moment.xp
            if moment.card in self.profile.catalog:
                inventory = state["inventory"]
                inventory[moment.card] = inventory.get(moment.card, 0) + 1
                item = moment.card
            next_cycle = min(wins.get(str(mid), 0) for mid in self.moments)
            set_completed = next_cycle > cycle
            if set_completed:
                cycle = progress["set_cycles"] = next_cycle
                stubs += SET_STUBS
                xp += SET_XP
                product = BY_KEY[SET_PACK]
                if self.progression.shop.available(product):
                    pack = grant_pack(state, product)
                else:
                    stubs += product["cost"]
            wallet["stubs"] = min(WALLET_LIMIT, wallet["stubs"] + stubs)
            xp, tiers = self.progression.award_progress(state, xp, stars=moment.program_stars)

        stubs = wallet["stubs"] - initial_stubs
        result = ET.Element("SinglesMissionProgress", state="4" if won else "0",
                            games_completed=str(int(won)), repeats_completed=str(current), data=data,
                            xp_earned=str(xp), stubs_earned=str(stubs))
        node(result, "MomentsRewardsAchieved", item=item, item_quantity=int(bool(item)))
        node(result, "SetRewardsAchieved", item=pack, item_quantity=int(bool(pack)))
        reply = response(result)
        progress.setdefault("scores", {})[key] = dict(attempt=attempt, won=won, data=data, response=reply)
        progress.update(sequence=attempt, active=None, last=moment.id)
        self.profile.save(state)
        if implicit:
            retry = int(previous.get("last") == moment.id)
            self.log(f"[show20] moment_attempt moment={moment.id} attempt={attempt} retry={retry} resumed=0 implicit=1")
        self.log(f"[show20] moment_score moment={moment.id} attempt={attempt} won={int(won)} replay=0 "
                 f"stubs={stubs} xp={xp} repeats={current}")
        if set_completed:
            self.log(f"[show20] moment_set_reward set={SET_ID} cycle={cycle} item={pack}")
        self.progression.log_tiers(f"moment-{attempt}", tiers)
        return reply

    def reply(self, name, query, *, new_score_request=False):
        if name == "raids.start_node":
            return self.retry(query)
        if name == PROGRAM_SITUATIONS:
            return response(*(situation(self.moments[mid]) for mid in self.situation_ids.get()))
        method = name.removeprefix(SINGLES)
        if method in ("view_missions", "view_missions_by_ids"):
            return self.definitions(method, query)
        if method == "view_situations":
            ids = id_list(query.get("situation_ids"), self.moments)
            return response(*(situation(self.moments[mid]) for mid in ids if mid in self.moments))
        if method == "view_progress":
            return self.view_progress(query)
        if method == "view_teams":
            return self.roster(query)
        if method == "reset_mission":
            return self.reset(self.lookup(query))
        if method == "score_post":
            return self.settle(self.lookup(query), query, new_request=new_score_request)
        return self.browser(method, query)
