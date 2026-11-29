"""Opt-in Showdown catalogue, draft, and solo run state."""

import copy
import uuid
import xml.etree.ElementTree as ET
from contextvars import ContextVar
from dataclasses import dataclass

from cards import GROUP_SIZES
from cpu import ABBREVIATIONS, arena_roster
from dd import (COMPARISON_FIELDS, DDRequestError, TEAM_ID, lineup_element, request_number, response,
                team_response)
from moment_content import Moment, Start
from moments import PROGRAM_SITUATIONS, SINGLES, encode, id_list, options, situation
from pack_types import BY_KEY
from progression import WALLET_LIMIT, node
from protocol import ACCOUNT_ID
from shop import card_attributes, grant_pack


ENTER = "raids.enter"
RAID_ID = 64001
RIB_ID = 64100
FEATURED_CARD = "1003011"
BLANK_TEAM = "00000000-0000-0000-0000-000000000000"
SHOWDOWN_WRITES = {"raids." + route for route in (
    "create_team", "pay_entry_fees", "pick_card", "start_node", "update_progress",
    "skip_ahead", "abandon", "swap_equipped_perk",
)}
RAID_ROUTES = SHOWDOWN_WRITES | {ENTER} | {"raids." + route for route in (
    "get_progress", "join_team", "get_picks", "view_lineup", "check_for_draft", "view_team", "generate_lineup",
)}
MISSIONS = SINGLES + "view_missions_by_ids"
RAID_TEAM = SINGLES + "view_teams"
TEAM_VIEWS = {"arena_team.view", "arena_team.view_by_team"}
SHOWDOWN_ROUTES = RAID_ROUTES | TEAM_VIEWS | {
    MISSIONS, RAID_TEAM, PROGRAM_SITUATIONS, SINGLES + "get_groups_list", "textures.screen",
}


@dataclass(frozen=True)
class RaidNode:
    moment: Moment
    kind: int
    bank: int = 0
    boss: str = ""
    pack: str = ""


@dataclass(frozen=True)
class Raid:
    name: str
    description: str
    cover: str
    fee: int
    nodes: tuple[RaidNode, ...]


def rally(mid, name, club, outs, stubs=0, xp=0, *, score=0, difficulty="0", runners=(-1, -1, -1), card=""):
    start = Start(opponent=club, stadium=club, runners=runners, cpu_score=score, difficulty=difficulty)
    return Moment(mid, name, "", "batting", "R", score + 1, "", 0, outs, start, stubs, xp, card=card)


RAIDS = {
    # INFERRED free Starter. Art and the featured card carry over from the previous chooser.
    RAID_ID: Raid("Starter Showdown", "Draft a squad and win two batting rallies.", "SHOWDOWN_STARTER", 0, (
        RaidNode(rally(64011, "Opening Rally", 0, 3, 100), 3, bank=1),
        RaidNode(rally(64012, "Final Showdown", 1, 6, 300, 500, score=2, card=FEATURED_CARD), 4),
    )),
    # PARTIAL Run It Back situations and finale reward (content extract, Showdowns).
    # INFERRED shortened track, fee, bank credit, lineup indexes and Live editions.
    RIB_ID: Raid("Run It Back", "Face Clippard and Wainwright in a short local adaptation.",
                 "SHOWDOWN_ALCENTRAL", 500, (
        RaidNode(rally(64111, "Clippard Showdown", 9, 6, difficulty="1", runners=(-1, 7, 8)), 3, bank=3,
                 boss="1008594"),
        RaidNode(rally(64112, "Wainwright Final Showdown", 24, 16, 1500, score=12, difficulty="1"), 4,
                 boss="1003706", pack="rib"),
    )),
}
MISSION_RAID = {stage.moment.id: rid for rid, raid in RAIDS.items() for stage in raid.nodes}
# INFERRED local offer IDs and neutral effects. The four icon handles are on disc.
PERKS = {
    "64201": ("Rattled", "PERK_ICON_RATTLED"),
    "64202": ("Outlaw", "PERK_ICON_OUTLAW"),
    "64203": ("Off the Radar", "PERK_ICON_OFFRADAR"),
    "64204": ("Heart Attack", "PERK_ICON_HEARTATTACK"),
}


def perk_fields(item):
    name, texture = PERKS[item]
    return dict(id=item, type_id=8, series_id=0, rarity_id=1, name=name, texture_name=texture, quantity=1,
                description="Local draft perk.", quick_sell_value=0, is_discovered=1,
                behavior=0, strength=0, active_counts=0, active_runner_situation=0, active_score=0, active_outs=0)


def draft_ready(run):
    return run["paid"] and len(run["picks"]) == len(run["draft"])


def team_id_text(value):
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return None


class Showdown:
    def __init__(self, profile, cpu, progression, log, *, art_108=False):
        self.profile = profile
        self.cpu = cpu
        self.progression = progression
        self.log = log
        self.art_108 = art_108
        self.context = ContextVar("showdown_raid", default=None)

    @property
    def saved(self):
        return self.profile.data.get("showdown", {}).get("runs", {})

    def available(self, raid_id):
        return all(stage.moment.start.opponent in self.cpu.clubs
                   and (not stage.boss or stage.boss in self.profile.catalog)
                   and (not stage.pack or self.progression.shop.available(BY_KEY[stage.pack]))
                   for stage in RAIDS[raid_id].nodes)

    def find_run(self, query):
        team = team_id_text(query.get("raid_team_id", query.get("team_id")))
        return next((run for run in self.saved.values() if run["id"] == team), None)

    @staticmethod
    def active(run):
        return draft_ready(run) and not run.get("terminal")

    def progress(self, raid_id, run=None):
        state = 0 if run is None else run.get("terminal") or (2 if draft_ready(run) else 1)
        progress = ET.Element("RaidProgress", State=str(state), TeamId=run["id"] if run else "",
                              PlayerIds=str(ACCOUNT_ID) if run else "",
                              EquippedPerks=",".join(run["equipped"]) if run else "")
        items = node(progress, "items")
        if run:
            for item in run["picks"]:
                if item in PERKS:
                    node(items, "item", **perk_fields(item))
        data = node(progress, "Data")
        results = run["results"] if run else []
        for index, stage in enumerate(RAIDS[raid_id].nodes):
            # INFERRED state values follow the later game's resume flow.
            status = 4
            if index < len(results):
                status = int(results[index] == "won")
            elif state == 2 and index == len(results):
                status = 7 if run.get("pending") == index else 3
            node(data, "Node", State=status, MomentId=stage.moment.id)
        return progress

    def featured(self):
        featured = self.profile.catalog.get(FEATURED_CARD)
        if featured is None:
            return None
        card = featured[0]
        fields = card_attributes(card, 1, 1, False)
        fields.update(bat_hand=card.get("bat_hand", "0"), throw_hand=card.get("throw_hand", "0"))
        return fields

    def catalogue(self):
        self.context.set(None)
        available, continued = ET.Element("AvailableRaids"), ET.Element("InProgressRaids")
        featured = self.featured()
        for raid_id, definition in RAIDS.items():
            if raid_id != RAID_ID and not self.available(raid_id):
                continue
            run = self.saved.get(str(raid_id))
            resume = run and self.active(run)
            cover = "SHOWDOWN_1STINNING" if raid_id == RAID_ID and self.art_108 else definition.cover
            raid = node(continued if resume else available, "Raid", Id=raid_id, Name=definition.name,
                        Description=definition.description, CoverTexture=cover, Timed="false", TimeText="",
                        IsCoop="false", EntryPrice=definition.fee, DraftData="{}")
            for stage in definition.nodes:
                moment = stage.moment
                item = featured if moment.card else (
                    self.progression.reward_attrs("pack", stage.pack, preview=True) if stage.pack else None)
                row = node(raid, "Node", type=stage.kind, fail="true")
                rewards = node(row, "Rewards", stubs=moment.stubs, xp=moment.xp, score_modifier=stage.bank,
                               item_quantity=int(item is not None))
                node(rewards, "RaidItems")
                players = node(rewards, "PlayerItems")
                if item is not None:
                    node(players, "item", **item)
            if resume:
                raid.append(self.progress(raid_id, run))
        self.log(f"[show20] showdown_select raid={RAID_ID} available={len(available)} "
                 f"in_progress={len(continued)} featured={int(featured is not None)}")
        return response(available, continued)

    def create(self, query):
        raid_id = request_number(query, "raid_id", 0, RIB_ID)
        if raid_id not in RAIDS or not self.available(raid_id) or not self.profile.data["team"]:
            raise DDRequestError("Showdown requires a DD team and complete local rosters.")
        run = self.saved.get(str(raid_id))
        if not run or run.get("terminal"):
            squad, draft = self.seed_draft()
            run = dict(id=str(uuid.uuid4()), raid_id=raid_id, paid=False, fee=RAIDS[raid_id].fee,
                       squad=squad, draft=draft, picks=[], equipped=[], results=[], bank=0)
            state = copy.deepcopy(self.profile.data)
            state.setdefault("showdown", {}).setdefault("runs", {})[str(raid_id)] = run
            self.profile.save(state)
            self.log(f"[show20] showdown_created raid={raid_id} team={run['id']} rounds={len(draft)}")
        self.context.set(raid_id)
        team = ET.Element("TeamId")
        team.text = run["id"]
        return response(team)

    def seed_draft(self):
        # INFERRED loans from the catalogue. The draft has its own squad.
        _, stock = self.cpu.opponent(min(self.cpu.clubs))
        squad = {group: [[card["id"], position] for card, position, _ in stock[group]] for group in GROUP_SIZES}
        used = {card["roster_player_id"] for rows in stock.values() for card, _, _ in rows}
        draft = []
        for index, (_, position) in enumerate(squad["lineup"]):
            if position == 9:
                continue
            candidates = {}
            for card, _ in self.profile.catalog.values():
                if int(card["position"]) != position or card["roster_player_id"] in used:
                    continue
                previous = candidates.get(card["roster_player_id"])
                if previous is None or int(card["rank"]) > int(previous["rank"]):
                    candidates[card["roster_player_id"]] = card
            offers = sorted(candidates.values(), key=lambda card: (-int(card["rank"]), int(card["id"])))[:4]
            if len(offers) == 4:
                draft.append(dict(slot=index, offers=[card["id"] for card in offers]))
                used.update(card["roster_player_id"] for card in offers)
            if len(draft) == 2:
                break
        if len(draft) != 2:
            raise DDRequestError("The local catalogue needs four alternatives at two fielding positions.")
        draft.append(dict(offers=list(PERKS)))
        return squad, draft

    def groups(self, run):
        return {group: [(self.profile.catalog[item][0], position, index)
                        for index, (item, position) in enumerate(run["squad"][group], 1)] for group in GROUP_SIZES}

    def picks(self, run):
        index = len(run["picks"])
        total = len(run["draft"]) if run["paid"] else 0
        offers = run["draft"][index]["offers"] if index < total and not run.get("terminal") else []
        cards, rewards = ET.Element("arena_cards", count=str(len(offers)), total=str(len(offers))), ET.Element("rewards")
        for slot, item in enumerate(offers, 1):
            if item in PERKS:
                fields = dict.fromkeys(COMPARISON_FIELDS, "0")
                fields.update(perk_fields(item))
                fields.update(position=0, role=0, new_position=0, roster_player_id=0, rank=0, is_oop=0,
                              oop_arm_accuracy=0, oop_fielding_ability=0, oop_reaction_time=0, oop_blocking=0)
            else:
                fields = card_attributes(self.profile.catalog[item][0], slot, 1, False)
            fields.update(pick0=0, pick1=0)
            node(cards, "arena_card", **fields)
            node(rewards, "card", **fields)
        return response(ET.Element("draft_state", round=str(max(1, min(index + 1, total))),
                                   max_round=str(total), is_first_draft=str(int(bool(offers)))), cards, rewards)

    def roster(self, run):
        team = dict(self.profile.data["team"], jersey_team_id=0, jersey_index=0, jersey_index_away=0, use_dh="true")
        return team_response(team, has_dh=True, roster=arena_roster(self.groups(run)))

    def opponent(self, stage):
        club = stage.moment.start.opponent
        team, groups = self.cpu.opponent(club)
        if stage.boss:
            boss = self.profile.catalog[stage.boss][0]
            groups = {key: list(rows) for key, rows in groups.items()}
            displaced, pos, order = groups["starters"][0]
            groups["starters"][0] = boss, pos, order
            for group, start in (("starters", 1), ("relief", 0)):
                for index in range(start, len(groups[group])):
                    card, previous_pos, previous_order = groups[group][index]
                    if card["roster_player_id"] == boss["roster_player_id"]:
                        groups[group][index] = displaced, previous_pos, previous_order
        team = dict(team, jersey_team_id=club, jersey_index=0, jersey_index_away=0, use_dh="true")
        return team_response(team, has_dh=True, roster=arena_roster(groups))

    def definitions(self, raid_id, ids):
        run = self.saved.get(str(raid_id))
        rows = ET.Element("SinglesMissionSet", set_id=str(raid_id))
        for index, stage in enumerate(RAIDS[raid_id].nodes):
            moment = stage.moment
            if moment.id not in ids:
                continue
            bank = run["bank"] if run and stage.kind == 4 else 0
            start = moment.start
            description = f"Start {bank}-{start.cpu_score}. Take the lead before making {moment.duration} outs."
            if start.runners[1] >= 0:
                description += " Start with runners on second and third."
            node(rows, "SinglesMission", Id=moment.id, GroupId=raid_id, SetsId=raid_id,
                 Name=moment.name, Description=description, Large_Texture="BKG_SHOWDOWN_BOSS", Order=index,
                 StartDate=0, EndDate=0, Timed="false", Repeatable="false", NumGames=1,
                 RewardsXp=moment.xp, RewardsStubs=moment.stubs, RewardsItem=0,
                 UnlockCriteriaType=0, UnlockCriteriaDesc="", UnlockCriteriaDetail="{}",
                 WinningCriteriaType=0, WinningCriteriaDetail=encode({"outs_remaining": moment.duration}),
                 LosingCriteriaType=0, LosingCriteriaDetail='{"stat_conditions":[]}',
                 PerGameOptions=options(moment, -1, 0, user_team=dict(TeamType="user_dd_team", TeamId=TEAM_ID)),
                 UserJerseyTeamId=0, OppJerseyTeamId=start.opponent, UserAbbreviation="LOC",
                 OppAbbreviation=ABBREVIATIONS[start.opponent])
        return response(rows)

    def settled_reply(self, run, item=None):
        rewards = ET.Element("NodeRewards")
        players = node(rewards, "PlayerItems")
        if item:
            node(players, "item", **item)
        return response(rewards, self.progress(run["raid_id"], run))

    def result(self, state, run, query):
        raid_id = run["raid_id"]
        index = request_number(query, "node_index", -1, len(RAIDS[raid_id].nodes) - 1)
        result = str(query.get("raid_success")).lower()
        if (index < 0 or result not in ("true", "false", "1", "0")
                or request_number(query, "player_id", 0, ACCOUNT_ID) != ACCOUNT_ID
                or request_number(query, "raid_id", 0, RIB_ID) != raid_id):
            raise DDRequestError("That result does not identify this Showdown node.")
        won = result in ("true", "1")
        if index < len(run["results"]):
            # A cleanup loss after a recorded win carries no new rewards.
            item = run.get("items", {}).get(str(index)) if won else None
            return self.settled_reply(run, item)
        if not self.active(run) or run.get("pending") != index or index != len(run["results"]):
            raise DDRequestError("Start this Showdown node before reporting a result.")
        stage = RAIDS[raid_id].nodes[index]
        moment = stage.moment
        item = None
        run["results"].append("won" if won else "lost")
        del run["pending"]
        if not won or stage.kind == 4:
            run["terminal"] = 3 if won else 4
        if won:
            run["bank"] += stage.bank
            wallet = state["wallet"]
            wallet["stubs"] = min(WALLET_LIMIT, wallet["stubs"] + moment.stubs)
            if moment.xp:
                self.progression.award_progress(state, moment.xp)
            if moment.card and not state["showdown"].get("starter_card") and moment.card in self.profile.catalog:
                state["inventory"][moment.card] = state["inventory"].get(moment.card, 0) + 1
                state["showdown"]["starter_card"] = True
                item = self.featured()
            if stage.pack:
                pack = grant_pack(state, BY_KEY[stage.pack])
                item = self.progression.reward_attrs("pack", stage.pack, pack_instance=pack)
            if item:
                run.setdefault("items", {})[str(index)] = item
        self.profile.save(state)
        self.log(f"[show20] showdown_result raid={raid_id} node={index} won={int(won)} "
                 f"bank={run['bank']} state={run.get('terminal', 2)}")
        return self.settled_reply(run, item)

    def change(self, name, query, previous):
        state = copy.deepcopy(self.profile.data)
        run = state["showdown"]["runs"][str(previous["raid_id"])]
        raid = RAIDS[run["raid_id"]]
        if name == "update_progress":
            return self.result(state, run, query)
        if name == "pay_entry_fees":
            if (request_number(query, "raid_id", 0, RIB_ID) != run["raid_id"]
                    or id_list(query.get("player_ids")) != (ACCOUNT_ID,)):
                raise DDRequestError("Entry must match this solo Showdown and account.")
            if not run["paid"]:
                if run.get("terminal"):
                    raise DDRequestError("This Showdown run has ended.")
                if state["wallet"]["stubs"] < run["fee"]:
                    raise DDRequestError("Not enough Stubs for this Showdown.")
                state["wallet"]["stubs"] -= run["fee"]
                run["paid"] = True
                self.profile.save(state)
            result = ET.Element("StateId")
            result.text = "1"
            return response(result)
        if name == "abandon":
            if not run.get("terminal"):
                run["terminal"] = 4
                run.pop("pending", None)
                self.profile.save(state)
            self.context.set(None)
            return response()
        if run.get("terminal"):
            raise DDRequestError("This Showdown run has ended.")
        if name == "pick_card":
            selected = str(request_number(query, "item_mlb_player_id", 0, 0x7fffffff))
            if selected in run["picks"]:
                return response()
            index = len(run["picks"])
            if not run["paid"] or index >= len(run["draft"]) or selected not in run["draft"][index]["offers"]:
                raise DDRequestError("Select one of this draft round's offers.")
            if selected in PERKS:
                run["equipped"] = [selected]
            else:
                slot = run["draft"][index]["slot"]
                run["squad"]["lineup"][slot][0] = selected
            run["picks"].append(selected)
        elif name == "swap_equipped_perk":
            added = str(request_number(query, "add_item_id", 0, 0x7fffffff))
            removed = str(request_number(query, "remove_item_id", 0, 0x7fffffff))
            if added != "0" and (added not in PERKS or added not in run["picks"]):
                raise DDRequestError("Equip a perk drafted in this Showdown.")
            if removed in run["equipped"]:
                run["equipped"].remove(removed)
            if added != "0":
                run["equipped"] = [added]
            self.profile.save(state)
            cards = ET.Element("arena_cards")
            for item in run["equipped"]:
                node(cards, "arena_card", **perk_fields(item))
            return response(cards)
        elif name == "skip_ahead":
            if not self.active(run) or "pending" in run:
                raise DDRequestError("Finish the draft or the active node before skipping.")
            count = len(raid.nodes) - len(run["results"]) - 1
            if count <= 0:
                return response()
            run["results"].extend(["skipped"] * count)
        elif name == "start_node":
            index = request_number(query, "node_index", -1, len(raid.nodes) - 1)
            if not self.active(run) or index != len(run["results"]):
                raise DDRequestError("Finish the draft and select the current Showdown node.")
            if run.get("pending") == index:
                return response()
            run["pending"] = index
            self.log(f"[show20] showdown_start raid={run['raid_id']} node={index} bank={run['bank']}")
        self.profile.save(state)
        return response()

    def raid_reply(self, route, query):
        if route == ENTER:
            return self.catalogue()
        if route == "raids.create_team":
            return self.create(query)
        run = self.find_run(query)
        if run is None:
            if route in ("raids.get_progress", "raids.join_team") and team_id_text(
                    query.get("team_id", BLANK_TEAM)) == BLANK_TEAM:
                return response(self.progress(self.context.get() or RAID_ID))
            raise DDRequestError("That Showdown team is unavailable.")
        self.context.set(run["raid_id"])
        if route in SHOWDOWN_WRITES:
            return self.change(route.removeprefix("raids."), query, run)
        if route == "raids.get_picks":
            return self.picks(run)
        if route in ("raids.view_lineup", "raids.generate_lineup"):
            lineup = lineup_element(self.groups(run), RAIDS[run["raid_id"]].name, True)
            lineup.attrib.update(draft_state=str(len(run["picks"])),
                                 draft_max=str(len(run["draft"]) if run["paid"] else 0))
            return response(lineup)
        if route == "raids.check_for_draft":
            needs_draft = run["paid"] and not draft_ready(run) and not run.get("terminal")
            return response(ET.Element("raid", needs_draft=str(int(needs_draft))))
        if route == "raids.view_team":
            return self.roster(run)
        progress = self.progress(run["raid_id"], run)
        if route == "raids.join_team":
            team = ET.Element("TeamId")
            team.text = run["id"]
            return response(team, progress)
        return response(progress)

    def reply(self, route, query):
        if route == "raids.start_node" and not query:
            self.context.set(None)
            return None  # The ordinary Moments retry menu uses a bare request.
        if route in RAID_ROUTES:
            return self.raid_reply(route, query)
        raid_id = self.context.get()
        if route == MISSIONS:
            ids = id_list(query.get("moment_ids"))
            definitions = {MISSION_RAID[mid] for mid in ids if mid in MISSION_RAID}
            if not definitions:
                self.context.set(None)
                return None
            if len(definitions) != 1 or not all(mid in MISSION_RAID for mid in ids):
                raise DDRequestError("Load one Showdown's node definitions at a time.")
            raid_id, = definitions
            self.context.set(raid_id)
            return self.definitions(raid_id, ids)
        if route == RAID_TEAM and "raid_team_id" in query:
            run = self.find_run(query)
            if run is None or not self.active(run):
                raise DDRequestError("Finish drafting this Showdown team.")
            self.context.set(run["raid_id"])
            return self.roster(run)
        if route == SINGLES + "get_groups_list" or (route == "textures.screen"
                and str(query.get("screen", "")).lower() == "dd_navdiamonddynasty"):
            self.context.set(None)
        if raid_id is None:
            return None
        if route == PROGRAM_SITUATIONS:
            # INFERRED: native setup adds banked runs from the node rewards.
            return response(*(situation(stage.moment) for stage in RAIDS[raid_id].nodes))
        if route in TEAM_VIEWS and "player_id" not in query:
            run = self.saved.get(str(raid_id))
            if run and "pending" in run:
                stage = RAIDS[raid_id].nodes[run["pending"]]
                if request_number(query, "team_id", -1, 29) == stage.moment.start.opponent:
                    return self.opponent(stage)
        return None
