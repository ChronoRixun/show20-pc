"""Show 20 Moments browser, club rosters, and repeatable attempt settlement."""

import copy
import hashlib
import json
import xml.etree.ElementTree as ET
from contextvars import ContextVar
from dataclasses import asdict

from april_content import APRIL, APRIL_STAGE_STEP, local_edition, monthly_sets, player_sets
from may_content import MAY, PLAYER_CHALLENGES as MAY_CHALLENGES, PLAYER_PROGRAMS as MAY_PROGRAMS
from cpu import ABBREVIATIONS, arena_roster
from dd import DDRequestError, granderson_disc, request_number, response, team_response
from moment_content import ART_LARGE, ART_SMALL, GRANDERSON_SET, MOMENTS, SET_ID, SETS
from pack_types import BY_KEY
from progression import FIRST_INNING, MONTHLY, WALLET_LIMIT, Tier, node
from topps_content import TOPPS_SEPTEMBER, TOPPS_SEPTEMBER_MOMENTS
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
BROWSER_REVISION = 4
AVAILABLE = 2
COMPLETE = 4


def encode(value, *, ensure_ascii=True):
    return json.dumps(value, ensure_ascii=ensure_ascii, separators=(",", ":"), sort_keys=True)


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


def conditions(moment, actor, losing=False):
    if losing:
        return ((-1, moment.loss_field, moment.loss_target),) if moment.loss_field else ()
    primary = ((actor, moment.field, moment.target),)
    return primary + ((-1, *moment.additional),) if moment.additional else primary


def criteria(moment, actor, losing=False):
    labels = {
        "batting": {"R": "runs", "HR": "home runs", "H": "hits", "OUTS": "outs made",
                    "XBH": "extra-base hits", "RBI": "runs batted in"},
        "pitching": {"K": "strikeouts", "RUNS": "runs allowed", "HITS": "hits allowed", "IP": "innings pitched"},
    }[moment.mode]
    return encode({"stat_binder": 0, "stat_conditions": [
        {"mode": moment.mode, "field": field, "condition": ">=", "value": target, "id": subject,
         "pre": "Avoid " if losing else "Reach ", "post": f" {labels[field]}", "post_singular": f" {labels[field]}"}
        for subject, field, target in conditions(moment, actor, losing)
    ]})


def options(moment, actor, slot, *, user_team=None):
    start = moment.start
    gameplay = dict(Balks="Off", Ejections="Off", GuessPitch="Off", HittingDifficulty=start.difficulty,
                    PitchingDifficulty=start.difficulty, Injuries="Off", NumInnings=9, PresMode="Fast Play",
                    QuickCounts="Off", Stadium=str(start.stadium), Time="1100", UmpireClosePlays="On",
                    UmpiringAccuracy="Perfect", Weather="0", BlackAndWhiteMode=False, VideoName="",
                    StrikeZone="On", HotZones="Off")
    initial = dict(situationId=moment.id, userCurrentBatter=slot if actor > 0 and moment.mode == "batting"
                   else start.user_batter, cpuCurrentBatter=start.cpu_batter,
                   userCurrentPitcher=start.user_pitcher, cpuCurrentPitcher=start.cpu_pitcher,
                   userCurrentPitcherIsStarter=True, cpuCurrentPitcherIsStarter=True,
                   firstBase=start.runners[0], secondBase=start.runners[1], thirdBase=start.runners[2])
    user = dict(user_team or dict(TeamType="custom_team", TeamId=moment.team_id), allowLineupEditing=False)
    if actor > 0:
        # INFERRED Player / PlayerLocation placement, with fields read by 0x14807c6–0x1480891.
        user.update(isPlayerLock=True, Player=actor, PlayerLocation=slot,
                    isBaserunningOn=True, isFieldingOn=False)
    option = dict(GameplaySetupData=gameplay, OpponentTeamData=dict(TeamType="mlb_team", TeamId=start.opponent),
                  UsersTeamData=user, StartingSituationData=initial,
                  DurationData=dict(Type=moment.duration_type, Value=moment.duration))
    return encode({"OptionsList": [option] * moment.games})


def situation(moment):
    start = moment.start
    first, second, third = start.runners
    data = dict(version=1, name=moment.name, inning=start.inning, inningIsTop=start.top, userIsHome=start.home,
                scoreUser=start.user_score, scoreCPU=start.cpu_score, outs=start.outs, balls=start.balls,
                strikes=start.strikes, runnerOnFirst=first >= 0, runnerOnSecond=second >= 0,
                runnerOnThird=third >= 0)
    # The 01.00 situation reader stops at backslash escapes in JSON strings.
    return ET.Element("Situation", id=str(moment.id), data=encode(data, ensure_ascii=False))


def criterion_hint(value):
    flag = str(value).lower()
    if flag in ("", "false", "0", "none"):
        return False
    if flag in ("true", "1", "-1", "4294967295"):
        return True
    raise DDRequestError("The Moment criterion marker is invalid.")


def check_score(moment, query, actor):
    game = request_number(query, "game_id", -1, moment.games - 1)
    if not 0 <= game < moment.games:
        raise DDRequestError("Invalid Moment game option.")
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

    def tally(name, expected):
        rows = data[name]
        thresholds = {subject: threshold for subject, _, threshold in expected}
        achieved = set()
        seen = set()
        if not isinstance(rows, list) or len(rows) > len(thresholds):
            raise DDRequestError("Unexpected number of Moment criteria.")
        for row in rows:
            if not isinstance(row, dict) or row.keys() != {"id", "value", "success"} or type(row["id"]) is not int:
                raise DDRequestError("The Moment criterion row is invalid.")
            subject = -1 if row["id"] in TEAM_CRITERION_IDS else row["id"]
            if (subject not in thresholds or subject in seen
                    or type(row["value"]) is not int or not 0 <= row["value"] <= 0x7fffffff
                    or type(row["success"]) not in (bool, int) or row["success"] not in (0, 1)):
                raise DDRequestError("The Moment criterion row is invalid.")
            seen.add(subject)
            if bool(row["success"]) != (row["value"] >= thresholds[subject]):
                raise DDRequestError("The Moment criterion and its stat total disagree.")
            if row["success"]:
                achieved.add(subject)
        return achieved

    winning = conditions(moment, actor)
    winners = tally("winning_totals", winning)
    losers = tally("losing_totals", conditions(moment, actor, True))
    won, lost = len(winners) == len(winning), bool(losers)
    flags = ("winning_criteria_achieved", winners), ("losing_criteria_achieved", losers)
    for name, achieved in flags:
        if name not in query:
            continue
        raw = str(query[name]).lower()
        if actor < 0:
            agree = criterion_hint(raw) == bool(achieved)
        else:
            expected_ids = sorted(str(subject) for subject in achieved)
            agree = sorted(raw.split(",")) == expected_ids if raw else not achieved
        if not agree:
            raise DDRequestError("The Moment result flags disagree with its criteria.")
    if won and lost and moment.set_id == SET_ID:
        raise DDRequestError("The Moment result flags disagree with its criteria.")
    return game, won and not lost, lost, encode(data)


class Moments:
    def __init__(self, profile, cpu, progression, log, *, art_108=False, topps=False):
        self.profile = profile
        self.cpu = cpu
        self.progression = progression
        self.log = log
        self.topps = topps
        self.sets = {}
        self.set_moments = {}
        sets = [(entry, [moment for moment in MOMENTS if moment.set_id == entry.id]) for entry in SETS]
        if topps:
            sets.append((TOPPS_SEPTEMBER, list(TOPPS_SEPTEMBER_MOMENTS)))
        player_batches = [player_sets(profile.catalog, cpu.clubs)] if progression.april else []
        monthly_programs = [APRIL] if progression.april else []
        if progression.may:
            player_batches.append(player_sets(profile.catalog, cpu.clubs, MAY_PROGRAMS, MAY_CHALLENGES))
            monthly_programs.append(MAY)
        for batch in player_batches:
            for program_id, reward, entry, members in batch:
                progression.player_rewards[program_id] = reward
                sets.append((entry, members))
        for monthly in monthly_programs:
            cards = [Tier(points, "card", local_edition(profile.catalog, disc, archive))
                     for points, disc, archive in monthly.rewards]
            if all(tier.value is not None for tier in cards) and all(
                    {stage.club, stage.opponent} <= cpu.clubs.keys() for stage in monthly.stages):
                others = (Tier(*row) for row in monthly.other_tiers)
                progression.monthly_tiers[monthly.id] = tuple(sorted((*cards, *others)))
                sets.extend(monthly_sets(profile.catalog, monthly))
        for entry, members in sets:
            if entry.id == GRANDERSON_SET and granderson_disc(profile.catalog) is None:
                continue
            if not all(moment.start.user_club in cpu.clubs and moment.start.opponent in cpu.clubs
                       and (not moment.featured_card or moment.featured_card in profile.catalog)
                       for moment in members):
                continue
            if entry.pack and not entry.repeatable and not progression.shop.available(BY_KEY[entry.pack]):
                continue
            self.sets[entry.id] = entry
            self.set_moments[entry.id] = members
        self.moments = {moment.id: moment for members in self.set_moments.values() for moment in members}
        self.teams = {moment.team_id: moment for moment in self.moments.values()}
        self.situation_ids = ContextVar("program_moment_situations", default=())
        self.art_large, self.art_small = ("MOM_1STINN", "MOM_1STINN_SM") if art_108 else (ART_LARGE, ART_SMALL)
        data = [asdict(moment) for moment in self.moments.values()]
        # The guest reuses cached group and set XML while the checksum matches.
        manifest = [BROWSER_REVISION, [asdict(entry) for entry in self.sets.values()], data]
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
        self.require_stage(moment)
        return moment

    def require_stage(self, moment):
        monthly = MONTHLY.get(moment.program)
        if monthly and (self.progression.monthly_points(program_id=monthly.id)
                        < APRIL_STAGE_STEP * monthly.stage_for_set(moment.set_id)):
            raise DDRequestError(f"Complete the previous {monthly.month} Awards stage first.")

    def definition(self, parent, moment, order):
        start = moment.start
        entry = self.sets[moment.set_id]
        actor, slot, _ = self.featured_roster(moment)
        card = moment.card if moment.card in self.profile.catalog else 0
        row = node(parent, "SinglesMission", Id=moment.id, GroupId=entry.group_id, SetsId=entry.id,
                   Name=moment.name, Description=moment.objective, Large_Texture=self.art_large,
                   Order=order, StartDate=0, EndDate=0, Timed="False", TimeText="", Repeatable=str(entry.repeatable), NumRepeats=0,
                   ShowBeforeStart="True", NumGames=moment.games, BuyInCostStubs=0, BuyInCostTix=0,
                   UnlockCriteriaInitialState=AVAILABLE, UnlockCriteriaType=0,
                   UnlockCriteriaDesc="", UnlockCriteriaDetail="{}",
                   WinningCriteriaType=0, WinningCriteriaDetail=criteria(moment, actor),
                   LosingCriteriaType=0, LosingCriteriaDetail=criteria(moment, actor, losing=True),
                   RewardsStubs=moment.stubs, RewardsXp=moment.xp, RewardsTix=0, RewardsItem=card,
                   RewardsItemQty=int(bool(card)), RewardsItemNoSell="True",
                   UserJerseyTeamId=start.user_club, OppJerseyTeamId=start.opponent,
                   UserAbbreviation=ABBREVIATIONS[start.user_club], OppAbbreviation=ABBREVIATIONS[start.opponent],
                   PerGameOptions=options(moment, actor, slot))
        if card:
            reward = self.progression.reward_attrs("card", card)
            record = self.profile.catalog[card][0]
            reward.update(bat_hand=record.get("bat_hand", "0"), throw_hand=record.get("throw_hand", "0"))
            node(row, "item", **reward)

    def browser(self, method, query):
        group_entries = {}
        for entry in self.sets.values():
            group_entries.setdefault(entry.group_id, []).append(entry)
        group_ids = tuple(group_entries)
        groups_requested = id_list(query.get("group_ids"), group_ids)
        if method == "get_checksum":
            return response(ET.Element("Checksum", value=self.checksum))
        if method == "get_groups_list":
            raid = str(query.get("raid_groups", False)).lower() in ("true", "1")
            return response(ET.Element("SinglesMissionGroups", ids="" if raid else ",".join(map(str, group_ids))))
        if method == "view_groups":
            groups = ET.Element("SinglesMissionGroups")
            for order, (group_id, entries) in enumerate(group_entries.items()):
                if group_id not in groups_requested:
                    continue
                entry = entries[0]
                desc = "Replayable club-roster challenges." if entry.repeatable else entry.description
                if len(entries) > 1:
                    desc = "Choose a set to view its Moments."
                node(groups, "Group", id=entry.group_id, name=entry.group, Description=desc,
                     ddOnly="False", order=order, textureLarge=self.art_large, textureSmall=self.art_small,
                     unlockCriteriaType=0, unlockCriteriaInitialState=AVAILABLE,
                     unlockCriteriaDesc="", unlockCriteriaDetail="{}",
                     TimeText="", EndDate=0)
            self.log(f"[show20] moment_browser groups={len(groups)}")
            return response(groups)
        if method == "view_sets":
            sets = ET.Element("SinglesMissionGroup")
            for group_id, entries in group_entries.items():
                if group_id not in groups_requested:
                    continue
                for order, entry in enumerate(entries):
                    node(sets, "Set", Id=entry.id, GroupId=entry.group_id, Name=entry.name,
                         Description=entry.description, DdOnly="False", Order=order,
                         NumGames=len(self.set_moments[entry.id]), TextureLarge=self.art_large,
                         TextureSmall=self.art_small, UnlockCriteriaType=0, UnlockCriteriaInitialState=AVAILABLE,
                         UnlockCriteriaDesc="", UnlockCriteriaDetail="{}", TimeText="", EndDate=0,
                         Repeatable=str(entry.repeatable).lower(),
                         RewardsStubs=entry.stubs, RewardsXp=entry.xp, RewardsTix=0,
                         RewardsItem=0, RewardsItemQty=0, RewardsItemNoSell="False")
            return response(sets)
        if method == "view_group_progress":
            groups = ET.Element("SinglesGroupProgress")
            for group_id, entries in group_entries.items():
                if not groups_requested or group_id in groups_requested:
                    cycles = min(self.set_cycles(self.progress, entry.id) for entry in entries)
                    node(groups, "Group", group_id=group_id, state=COMPLETE if cycles else AVAILABLE,
                         repeats_completed=cycles)
            return response(groups)
        sets = ET.Element("SinglesSetProgress")
        # The guest constructs set_ids from the visible rows, which can be
        # empty before the first progress reply has made the set visible.
        for sid in id_list(query.get("set_ids")) or self.sets:
            if sid in self.sets:
                cycles = self.set_cycles(self.progress, sid)
                status = COMPLETE if cycles else AVAILABLE
                node(sets, "Set", set_id=sid, state=status, repeats_completed=cycles)
                self.log(f"[show20] moment_set_progress set={sid} state={status}")
        return response(sets)

    @staticmethod
    def set_cycles(progress, sid):
        if sid == SET_ID:
            return progress.get("set_cycles", 0)
        return progress.get("completed_sets", {}).get(str(sid), 0)

    def definitions(self, method, query):
        if method == "view_missions_by_ids":
            ids = tuple(mid for mid in id_list(query.get("moment_ids")) if mid in self.moments)
            self.situation_ids.set(ids)
            selected = [self.moments[mid] for mid in ids]
            set_ids = tuple(dict.fromkeys(moment.set_id for moment in selected))
        else:
            set_ids = tuple(sid for sid in id_list(query.get("set_ids"), (SET_ID,)) if sid in self.sets)
            selected = [moment for sid in set_ids for moment in self.set_moments[sid]]
        groups = []
        for sid in set_ids or (SET_ID,):
            rows = ET.Element("SinglesMissionSet", set_id=str(sid))
            for order, moment in enumerate(moment for moment in selected if moment.set_id == sid):
                self.definition(rows, moment, order)
            self.log(f"[show20] moment_set set={sid} count={len(rows)}")
            groups.append(rows)
        return response(*groups)

    def view_progress(self, query):
        group = ET.Element("SinglesMissionProgress")
        active = self.progress.get("active")
        for mid in id_list(query.get("mission_ids")) or self.moments:
            if mid not in self.moments:
                continue
            wins = self.progress.get("wins", {}).get(str(mid), 0)
            moment = self.moments[mid]
            repeatable = self.sets[moment.set_id].repeatable
            complete = wins and (not repeatable or active is None or active["moment"] != mid)
            series = self.progress.get("series", {}).get(str(mid), {})
            games = series.get("next_game", 0) if not complete else moment.games if not repeatable else 0
            node(group, "Mission", mission_id=mid, state=COMPLETE if complete else AVAILABLE, games_completed=games,
                 repeats_completed=wins, data=series.get("data", encode(EMPTY_TOTALS)))
        return response(group)

    def program_goals(self, program_id, *, set_id=None):
        wins = self.progress.get("wins", {})
        return [dict(id=moment.id, name=moment.name, description=moment.objective, tickets=moment.program_stars,
                     progress_current=int(bool(wins.get(str(moment.id)))), progress_max=1)
                for moment in self.moments.values()
                if moment.program_stars and (moment.program or FIRST_INNING) == program_id
                and (set_id is None or moment.set_id == set_id)]

    def featured_roster(self, moment):
        _, stock = self.cpu.opponent(moment.start.user_club)
        if not moment.featured_card:
            return -1, 0, stock
        card = self.profile.catalog[moment.featured_card][0]
        group = "lineup" if moment.mode == "batting" else "starters"
        rows = stock[group]
        desired = int(card["position"])
        slot = next((index for index, (_, position, _) in enumerate(rows) if position == desired), 0)
        squad = {key: list(value) for key, value in stock.items()}
        displaced, position, order = rows[slot]
        actor = card["roster_player_id"]
        for key in (group, "bench", "relief"):
            for index, (existing, previous_position, previous_order) in enumerate(stock[key]):
                if existing["roster_player_id"] == actor:
                    squad[key][index] = displaced, previous_position, previous_order
        squad[group][slot] = card, position, order
        return int(actor), slot, squad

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
        self.require_stage(moment)
        start = moment.start
        club = start.user_club
        team, _ = self.cpu.opponent(club)
        _, slot, squad = self.featured_roster(moment)
        players = arena_roster(squad)
        if len(players) != 26:
            raise DDRequestError("The Moment requires a 26-player club roster.")
        teams = dict(team, id=moment.team_id, jersey_team_id=club, jersey_index=0, jersey_index_away=0, use_dh="true")
        if self.sets[moment.set_id].repeatable or not self.progress.get("wins", {}).get(str(moment.id)):
            self.arm(moment)
        self.log(f"[show20] moment_roster moment={moment.id} club={club} opponent={start.opponent} players=26")
        self.log(f"[show20] moment_setup moment={moment.id} inning={start.inning} half={'top' if start.top else 'bottom'} "
                 f"score={start.user_score}-{start.cpu_score} count={start.balls}-{start.strikes} outs={start.outs} "
                 f"runners={','.join(map(str, start.runners))} batter={slot if moment.featured_card else start.user_batter}")
        return team_response(teams, has_dh=True, roster=players)

    def reset(self, moment):
        active = self.progress.get("active")
        key = str(moment.id)
        has_series = key in self.progress.get("series", {})
        if has_series or active and active["moment"] == moment.id:
            state = copy.deepcopy(self.profile.data)
            progress = state["moments"]
            if has_series:
                progress["series"].pop(key)
                if not progress.get("wins", {}).get(key):
                    progress.get("scores", {}).pop(key, None)
            if active and active["moment"] == moment.id:
                progress["active"] = None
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
        actor, _, _ = self.featured_roster(moment)
        game, won, lost, data = check_score(moment, query, actor)
        entry = self.sets[moment.set_id]
        key = str(moment.id)
        previous = self.progress
        active = previous.get("active")
        saved = previous.get("scores", {}).get(key)
        if not entry.repeatable:
            if previous.get("wins", {}).get(key):
                return saved["response"]
            series = previous.get("series", {}).get(key, {})
            expected_game = series.get("next_game", 0)
            if game != expected_game:
                if saved and saved.get("game") == game and saved["data"] == data and saved["won"] == won:
                    return saved["response"]
                raise DDRequestError("That Moment game is out of sequence.")
            if expected_game:
                prior = {row["id"]: row["value"] for row in json.loads(series["data"])["winning_totals"]}
                current = {row["id"]: row["value"] for row in json.loads(data)["winning_totals"]}
                if any(current.get(subject, 0) < value for subject, value in prior.items()):
                    raise DDRequestError("Moment series totals cannot decrease.")
            # Native totals include saved progress. The intermediate reply carries
            # the next option index and totals so the client can resume the series.
            continuing = not won and not lost and game + 1 < moment.games
        else:
            continuing = False
        implicit = not active or active["moment"] != moment.id
        if not implicit:
            if active.get("revision") != self.checksum:
                raise DDRequestError("Reload the Moment after a local starting-situation change.")
            attempt = active["attempt"]
        else:
            if entry.repeatable and not new_request and saved and saved["data"] == data and saved["won"] == won:
                self.log(f"[show20] moment_score moment={moment.id} attempt={saved['attempt']} replay=1 stubs=0 xp=0")
                return saved["response"]
            attempt = previous.get("sequence", 0) + 1

        state = copy.deepcopy(self.profile.data)
        progress = state.setdefault("moments", {})
        wins = progress.setdefault("wins", {})
        cycle = self.set_cycles(progress, entry.id)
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
            next_cycle = min(wins.get(str(member.id), 0) for member in self.set_moments[entry.id])
            set_completed = next_cycle > cycle
            if set_completed:
                cycle = next_cycle
                if entry.repeatable:
                    progress["set_cycles"] = cycle
                else:
                    progress.setdefault("completed_sets", {})[str(entry.id)] = cycle
                stubs += entry.stubs
                xp += entry.xp
                if entry.pack:
                    product = BY_KEY[entry.pack]
                    if self.progression.shop.available(product):
                        pack = grant_pack(state, product)
                    else:
                        stubs += product["cost"]
            wallet["stubs"] = min(WALLET_LIMIT, wallet["stubs"] + stubs)
            xp, tiers = self.progression.award_progress(
                state, xp, stars=0 if moment.program else moment.program_stars)
            if moment.program in self.progression.monthly_tiers:
                tiers.extend(self.progression.award_monthly(state, moment.program_stars, moment.program))
            elif moment.program:
                tiers.extend(self.progression.award_player_program(state, moment.program, str(moment.id),
                                                                   moment.program_stars))
            new_program = (moment.program in self.progression.monthly_tiers
                           or moment.program in self.progression.player_rewards)
            if new_program and not item:
                for reward in tiers:
                    if reward["program"] == moment.program and reward["kind"] == "card":
                        item = reward["value"]
                        break

        games = int(won) if entry.repeatable else game + 1 if won or continuing else 0
        status = COMPLETE if won else AVAILABLE if continuing else 0
        if continuing:
            progress.setdefault("series", {})[key] = {"next_game": games, "data": data}
        elif "series" in progress:
            progress["series"].pop(key, None)
        stubs = wallet["stubs"] - initial_stubs
        result = ET.Element("SinglesMissionProgress", state=str(status), games_completed=str(games),
                            repeats_completed=str(current), data=data,
                            xp_earned=str(xp), stubs_earned=str(stubs))
        node(result, "MomentsRewardsAchieved", item=item, item_quantity=int(bool(item)))
        node(result, "SetRewardsAchieved", item=pack, item_quantity=int(bool(pack)))
        reply = response(result)
        receipt = dict(attempt=attempt, won=won, data=data, response=reply)
        if not entry.repeatable:
            receipt.update(game=game, tier_rewards=tiers)
        progress.setdefault("scores", {})[key] = receipt
        progress.update(sequence=attempt, active=None, last=moment.id)
        self.profile.save(state)
        if implicit:
            retry = int(previous.get("last") == moment.id)
            self.log(f"[show20] moment_attempt moment={moment.id} attempt={attempt} retry={retry} resumed=0 implicit=1")
        self.log(f"[show20] moment_score moment={moment.id} attempt={attempt} won={int(won)} replay=0 "
                 f"stubs={stubs} xp={xp} repeats={current}")
        if set_completed:
            self.log(f"[show20] moment_set_reward set={entry.id} cycle={cycle} item={pack}")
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
