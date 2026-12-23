"""Diamond Dynasty CPU missions, program views, and automatic tier rewards."""

import xml.etree.ElementTree as ET
from collections import namedtuple

from april_content import (
    APRIL, APRIL_AWARDS, APRIL_REPEAT_STEP, APRIL_STAGE_STEP, APRIL_WIN_POINTS, APRIL_WINS_PER_STAGE,
    PLAYER_PROGRAMS as APRIL_PLAYER_PROGRAMS, SECOND_INNING,
)
from may_content import MAY, PLAYER_PROGRAMS as MAY_PLAYER_PROGRAMS, THIRD_INNING, THIRD_INNING_ROWS
from dd import face, granderson_disc, home_panels, response
from moment_content import GRANDERSON_CARD, GRANDERSON_PROGRAM, GRANDERSON_SET
from pack_types import BY_KEY, CLUBS
from shop import CHOICE_TYPE, RANDOM, card_attributes, description, grant_pack, pack_type


XP_PATH = 10029
FIRST_INNING = 10101
MISSION_GROUP = 10000
XP_PER_LEVEL = 500
XP_LIMIT = 0x7fffffff
WALLET_LIMIT = 2**24

Mission = namedtuple("Mission", "id key name target xp")
MISSIONS = (
    Mission(50001, "hits", "Get Hits", 20, 500),
    Mission(50002, "home_runs", "Hit Home Runs", 3, 1000),
    Mission(50003, "strikeouts", "Strike Out Batters", 6, 500),
    Mission(50004, "wins", "Win Games", 3, 1000),
)

Tier = namedtuple("Tier", "threshold kind value")
# CONFIRMED offline reward path (content-extract.md §§1, 3). The catalogue
# supplies a local archived Diamond edition for the historical player reward.
GRANDERSON_THRESHOLD = 50
GRANDERSON_CPU_POINTS = 8
GRANDERSON_CPU_GOAL = "yankees_all_star"


def level_xp(level):
    """Cumulative XP for a Bronze level at XP_PER_LEVEL a level (level 1 starts at 0)."""
    return (level - 1) * XP_PER_LEVEL


# Stand-in XP Reward Path, editable. Pack values are shop product keys. The first three
# thresholds are the original short path; their saved claims stay valid.
XP_LADDER = (
    (4, "stubs", 250), (5, "pack", "show"), (6, "card", "1003011"),
    (8, "stubs", 1000), (10, "pack", "xp-silver"), (12, "pack", "ballin"),
    (15, "stubs", 2500), (18, "pack", "box-5"), (20, "pack", "xp-gold"),
    (25, "stubs", 5000), (30, "pack", "headliners-choice"), (35, "pack", "box-10"),
    (40, "pack", "xp-diamond-live"), (45, "stubs", 10000), (50, "pack", "flashbacks"),
    (60, "pack", "xp-high-live"), (70, "stubs", 15000), (80, "pack", "xp-high"),
    (90, "pack", "box-20"), (100, "pack", "xp-endgame"),
)
# After the last tier, every REPEAT_STEP XP pays the next reward in this rotation, forever.
REPEAT_STEP = 5000
REPEAT_REWARDS = (("pack", "box-5"), ("stubs", 5000), ("pack", "xp-reward"))
REPEATS_PER_RESULT = 20  # bound one transaction; any remainder pays on the next result
INNING_REPEAT_STEP = 100

TIERS = {
    XP_PATH: tuple(Tier(level_xp(level), kind, value) for level, kind, value in XP_LADDER),
    # PARTIAL historical ladder (content-extract.md §1). The unspecific Prospect tiers
    # use Set 1 (INFERRED). The player-only catalogue substitutes 250 Stubs (INFERRED)
    # at 700 for the historical Classic Stadium choice.
    FIRST_INNING: (
        Tier(100, "pack", "headliners-1"), Tier(150, "pack", "inning-1-henchman"),
        Tier(200, "pack", "ballin"), Tier(300, "pack", "inning-1-boss"),
        Tier(400, "pack", "box-5"), Tier(600, "pack", "prospect-1"), Tier(700, "stubs", 250),
        Tier(750, "pack", "box-10"), Tier(800, "pack", "ballin"), Tier(900, "pack", "box-10"),
        Tier(950, "pack", "prospect-1"), Tier(1000, "pack", "box-20"),
    ),
    GRANDERSON_PROGRAM: (Tier(GRANDERSON_THRESHOLD, "card", GRANDERSON_CARD),),
    # CONFIRMED milestones. Stubs at 600 substitute for the stadium choice.
    SECOND_INNING: (
        Tier(100, "pack", "headliners-9"), Tier(150, "pack", "april-inning-henchmen"),
        Tier(200, "pack", "ballin"), Tier(300, "pack", "april-inning-bosses"),
        Tier(350, "pack", "box-5"), Tier(500, "pack", "prospect-2"), Tier(600, "stubs", 250),
    ),
    THIRD_INNING: tuple(Tier(*row) for row in THIRD_INNING_ROWS),
}
# Later innings keep separate saved balances and repeat counts. After each
# ladder's last tier, every INNING_REPEAT_STEP stars pays five Show packs (INFERRED).
INNING_KEYS = {SECOND_INNING: "second_inning", THIRD_INNING: "third_inning"}
INNINGS = (FIRST_INNING, SECOND_INNING, THIRD_INNING)
PLAYER_PROGRAMS = {**APRIL_PLAYER_PROGRAMS, **MAY_PLAYER_PROGRAMS}
MONTHLY = {APRIL.id: APRIL, MAY.id: MAY}
REPEAT_START = TIERS[XP_PATH][-1].threshold
TITLES = {
    XP_PATH: ("XP Reward Path", "Earn XP in Diamond Dynasty Play vs. CPU.", "ANN_XPREWARDPATH"),
    FIRST_INNING: ("1st Inning Program", "Finish CPU games and complete missions to earn Program Stars.", "PRO_1STINN"),
    SECOND_INNING: ("2nd Inning Program", "Finish CPU games and complete missions to earn Program Stars.", "PRO_2NDINN"),
    # The 1.08 collection texture serves as the tile. The program background is generic.
    THIRD_INNING: ("3rd Inning Program", "Finish CPU games and complete missions to earn Program Stars.", "PROGRAM_SM"),
    GRANDERSON_PROGRAM: ("Curtis Granderson", "Clear seven Moments and defeat the Yankees on All-Star in Play vs. CPU.",
                         "PRO_1STINN"),  # INFERRED local art.
}
TITLES.update({
    program_id: (program.name, "Clear the linked Moments and win the Play vs. CPU goal.", "PRO_1STINN")
    for program_id, program in PLAYER_PROGRAMS.items()
})
TITLES.update({
    program.id: (program.name, "Clear each stage's Moments and win two Play vs. CPU games.", "BKG_MONTHLYAWARDS")
    for program in MONTHLY.values()
})
# Monthly list tiles found on the 1.00 disc. May has none on either build.
MONTHLY_TILES = {APRIL.id: "PRO_MONTHLY_APRIL"}
PROGRESSION_ROUTES = {
    "arena_home.panels", "program.list", "program.view", "mission.view_client",
    "mission.view_slots", "mission.view_group", "mission.view_groups",
}

APRIL_OTHER_TIERS = tuple(Tier(*row) for row in APRIL.other_tiers)


def attrs(**fields):
    return {key: str(value) for key, value in fields.items()}


def node(parent, tag, **fields):
    return ET.SubElement(parent, tag, attrs(**fields))


def profile_xp_fields(xp):
    step, progress = divmod(xp, XP_PER_LEVEL)
    return attrs(xp=xp, client_xp=xp, level=min(100, 1 + step), prestige=0,
                 level_prog=100 if step >= 99 else progress * 100 // XP_PER_LEVEL,
                 cur_level_xp=min(99, step) * XP_PER_LEVEL,
                 next_level_xp=min(100, 1 + step) * XP_PER_LEVEL)


def tier_key(program_id, tier):
    return f"{program_id}:{tier.threshold}"


def mission_description(mission):
    return f"{mission.name} in Play vs. CPU. Every {mission.target} earns {mission.xp} XP."


def mission_row(parent, mission, units, cycles=0):
    row = node(parent, "mission", id=mission.id, mission_slot_id=mission.id,
               name=mission.name, description=mission_description(mission),
               current_progress=units, max_progress=mission.target, progress_current=units, progress_max=mission.target,
               cycles_completed=cycles, is_complete=int(cycles > 0), type_tab=0, timed_tab=0, submode=0,
               criteria_id=0, sub_mode=3)
    reward = node(row, "reward")
    node(node(reward, "extras"), "extra", amount=mission.xp * max(1, cycles), type_index=1, label="XP")
    return row


class Progression:
    def __init__(self, profile, shop, log, *, art_108=False, version="1.00", april=None, may=False):
        self.profile = profile
        self.shop = shop
        self.log = log
        self.art_108 = art_108
        self.version = version
        # Standalone May callers (including the walk seed) inherit April unless specified.
        self.april = may if april is None else april
        self.may = may
        self.player_rewards = {}
        self.monthly_tiers = {}  # Program ID -> tiers, for each enabled Monthly program.
        # 1.08 art: native 1.08, or 1.00 with the engine's art overlay (which also lists update-only files).
        self.granderson_tile = "PRO_PLAYER_INN_1_GRANDERSON_CURTIS" if art_108 else "PROGRAM_SM"

    def prize(self, tier):
        if tier.kind == "card" and tier.value not in self.profile.catalog:
            return "stubs", 250
        if tier.kind == "pack" and not self.shop.available(BY_KEY[tier.value]):
            return "stubs", 250
        return tier.kind, tier.value

    def repeats(self, state=None):
        """Repeatable XP tiers paid so far and earned by the current XP total."""
        data = self.profile.data if state is None else state
        xp = data.get("cpu", {}).get("xp", 0)
        earned = max(0, xp - REPEAT_START) // REPEAT_STEP
        return data.get("progression", {}).get("xp_repeats", 0), earned

    @staticmethod
    def repeat_tier(index):
        kind, value = REPEAT_REWARDS[index % len(REPEAT_REWARDS)]
        return Tier(REPEAT_START + (index + 1) * REPEAT_STEP, kind, value)

    def reward_attrs(self, kind, value, *, quantity=1, pack_instance=0, preview=False):
        if kind == "card":
            card = self.profile.catalog[value][0]
            name = card.get("name") or " ".join((card.get("first_name", ""), card.get("last_name", ""))).strip()
            if preview:
                fields = card_attributes(card, 0, quantity, False)
                fields["name"] = name
                return fields
            return face(card, name=name, type_id=0, quantity=quantity, no_sell=1)
        if kind == "pack":
            pack = BY_KEY[value]
            item_type = pack_type(pack)
            fields = attrs(id=pack_instance, item_id=pack_instance, type_id=item_type, quantity=quantity, no_sell=1,
                           name=pack["name"], texture_name=self.shop.pack_texture(pack), rank=0,
                           rarity_id=4 if item_type == CHOICE_TYPE else 0, odds_valid=0, anim_index=0,
                           item_draft_pack_id=pack_instance if item_type == CHOICE_TYPE else 0)
            if preview:
                fields["description"] = description(pack)
            return fields
        return attrs(id=0, item_id=0, type_id=-1, quantity=0, name="Stubs", texture_name="", rank=0, rarity_id=0)

    def settle(self, state, stats, won, base_xp, *, play_cpu=False):
        """Update an uncommitted CPU result transaction and return its award receipt."""
        progression = state.setdefault("progression", {})
        units = progression.setdefault("missions", {})
        mission_xp = 0
        mission_rows = []
        completed = 0
        for mission in MISSIONS:
            credited = int(won) if mission.key == "wins" else stats[mission.key]
            previous = units.get(mission.key, 0)
            units[mission.key] = previous + credited
            cycles, remainder = divmod(units[mission.key], mission.target)
            new_cycles = cycles - previous // mission.target
            completed += new_cycles
            mission_xp += new_cycles * mission.xp
            mission_rows.append({"id": mission.id, "progress": remainder, "cycles": new_cycles})

        stars = 10 + 15 * completed
        xp, receipts = self.award_progress(state, base_xp + mission_xp, stars=stars)
        # Route A (supervisor): earlier innings keep their credit and each later inning
        # advances on its own ladder. Retail may have credited only the current inning.
        if play_cpu:
            for program_id in self.innings():
                receipts.extend(self.award_inning(state, program_id, stars))
        return xp, mission_rows, receipts

    def innings(self):
        """The enabled innings that keep a separate star balance."""
        return tuple(program_id for program_id, enabled in ((SECOND_INNING, self.april), (THIRD_INNING, self.may))
                     if enabled)

    def award_progress(self, state, xp, *, stars=0):
        """Credit XP and First Inning stars inside the caller's profile transaction."""
        cpu = state.setdefault("cpu", {})
        xp_before = cpu.get("xp", 0)
        xp = min(xp, XP_LIMIT - xp_before)
        cpu["xp"] = xp_before + xp
        progression = state.setdefault("progression", {})
        progression["stars"] = min(TIERS[FIRST_INNING][-1].threshold,
                                   progression.get("stars", 0) + stars)
        receipts = []
        claims = progression.setdefault("claimed", [])
        for program_id, points in ((XP_PATH, cpu["xp"]), (FIRST_INNING, progression["stars"])):
            for tier in TIERS[program_id]:
                key = tier_key(program_id, tier)
                if points >= tier.threshold and key not in claims:
                    receipts.append(self.grant(state, program_id, tier))
                    claims.append(key)
        paid, earned = self.repeats(state)
        for index in range(paid, min(earned, paid + REPEATS_PER_RESULT)):
            receipt = self.grant(state, XP_PATH, self.repeat_tier(index))
            receipt["repeat"] = index + 1
            receipts.append(receipt)
            progression["xp_repeats"] = index + 1
        return xp, receipts

    def tiers(self, program_id):
        if program_id in MONTHLY:
            return self.monthly_tiers.get(program_id, ())
        if program_id in self.player_rewards:
            return (Tier(GRANDERSON_THRESHOLD, "card", self.player_rewards[program_id]),)
        return TIERS[program_id]

    def award_second_inning(self, state, stars):
        return self.award_inning(state, SECOND_INNING, stars)

    def award_third_inning(self, state, stars):
        return self.award_inning(state, THIRD_INNING, stars)

    def award_inning(self, state, program_id, stars):
        if program_id not in self.innings():
            return []
        key = INNING_KEYS[program_id]
        progression = state.setdefault("progression", {})
        total = progression.get(f"{key}_stars", 0) + stars
        progression[f"{key}_stars"] = total
        receipts = self.award_tiers(state, program_id, total)
        final = TIERS[program_id][-1].threshold
        paid = progression.get(f"{key}_repeats", 0)
        earned = max(0, total - final) // INNING_REPEAT_STEP
        for index in range(paid, min(earned, paid + REPEATS_PER_RESULT)):
            receipts.append(self.grant(state, program_id, self.inning_repeat_tier(index, program_id)))
            progression[f"{key}_repeats"] = index + 1
        return receipts

    @staticmethod
    def inning_repeat_tier(index, program_id=SECOND_INNING):
        final = TIERS[program_id][-1].threshold
        return Tier(final + (index + 1) * INNING_REPEAT_STEP, "pack", "box-5")

    def inning_repeats(self, program_id):
        return self.state.get(f"{INNING_KEYS[program_id]}_repeats", 0)

    def award_tiers(self, state, program_id, points):
        claims = state.setdefault("progression", {}).setdefault("claimed", [])
        receipts = []
        for tier in self.tiers(program_id):
            key = tier_key(program_id, tier)
            if points >= tier.threshold and key not in claims:
                receipts.append(self.grant(state, program_id, tier))
                claims.append(key)
        return receipts

    def award_player_program(self, state, program_id, goal, points):
        if program_id == GRANDERSON_PROGRAM:
            if GRANDERSON_CARD not in self.profile.catalog or granderson_disc(self.profile.catalog) is None:
                return []
        elif program_id not in self.player_rewards:
            return []
        progression = state.setdefault("progression", {})
        program = progression.setdefault("player_programs", {}).setdefault(str(program_id), {})
        goals = program.setdefault("goals", [])
        if goal in goals:
            return []
        goals.append(goal)
        program["points"] = min(GRANDERSON_THRESHOLD, program.get("points", 0) + points)
        receipts = self.award_tiers(state, program_id, program["points"])
        if receipts and program_id in self.player_rewards:
            # INFERRED offline substitute for manually collecting the reward card.
            receipts.extend(self.award_inning(state, PLAYER_PROGRAMS[program_id].inning, 20))
        return receipts

    @staticmethod
    def monthly_repeat_tier(index, program_id=APRIL_AWARDS):
        return Tier(MONTHLY[program_id].final + (index + 1) * APRIL_REPEAT_STEP, "pack", "show")

    @staticmethod
    def monthly_state(data, program_id=APRIL_AWARDS):
        return data.get("progression", {}).get(MONTHLY[program_id].state_key, {})

    def monthly_points(self, state=None, program_id=APRIL_AWARDS):
        data = self.profile.data if state is None else state
        return self.monthly_state(data, program_id).get("points", 0)

    def award_monthly(self, state, points, program_id=APRIL_AWARDS):
        program = MONTHLY[program_id]
        saved = state.setdefault("progression", {}).setdefault(program.state_key, {})
        total = saved.get("points", 0) + points
        saved["points"] = total
        receipts = self.award_tiers(state, program_id, total)
        paid = saved.get("repeats", 0)
        earned = max(0, total - program.final) // APRIL_REPEAT_STEP
        for index in range(paid, min(earned, paid + REPEATS_PER_RESULT)):
            receipts.append(self.grant(state, program_id, self.monthly_repeat_tier(index, program_id)))
            saved["repeats"] = index + 1
        return receipts

    def monthly_cpu_win(self, state, club, program_id=APRIL_AWARDS):
        program = MONTHLY[program_id]
        points = self.monthly_points(state, program_id)
        if points >= program.final:
            if any(stage.club == club for stage in program.stages):
                return self.award_monthly(state, APRIL_WIN_POINTS, program_id)
            return []
        index = points // APRIL_STAGE_STEP
        if program.stages[index].club != club:
            return []
        saved = state.setdefault("progression", {}).setdefault(program.state_key, {})
        wins = saved.setdefault("wins", {})
        stage = str(index)
        won = wins.get(stage, 0)
        if won >= APRIL_WINS_PER_STAGE:
            return []
        wins[stage] = won + 1
        return self.award_monthly(state, APRIL_WIN_POINTS, program_id)

    def award_cpu_goals(self, state, club, difficulty):
        receipts = []
        if club == 2 and difficulty == "All-Star":
            receipts.extend(self.award_player_program(
                state, GRANDERSON_PROGRAM, GRANDERSON_CPU_GOAL, GRANDERSON_CPU_POINTS))
        if difficulty in ("All-Star", "Hall of Fame", "Legend"):
            for program_id in self.player_rewards:
                if PLAYER_PROGRAMS[program_id].club == club:
                    receipts.extend(self.award_player_program(state, program_id, "cpu_win", 8))
            for program_id in self.monthly_tiers:
                receipts.extend(self.monthly_cpu_win(state, club, program_id))
        return receipts

    def grant(self, state, program_id, tier):
        kind, value = self.prize(tier)
        if kind != tier.kind:
            # The card or pack isn't available, so the tier pays Stubs and counts as claimed. No shipped
            # catalogue reaches this (test_reward_fallback); if one ever does, the tier is on record here.
            key = tier_key(program_id, tier)
            state.setdefault("progression", {}).setdefault("fallbacks", []).append(key)
            self.log(f"[show20] reward_fallback tier={key} wanted={tier.kind}:{tier.value} paid={kind}:{value}")
        receipt = {"program": program_id, "threshold": tier.threshold, "kind": kind, "value": value, "amount": 1}
        if kind == "stubs":
            wallet = state["wallet"]
            receipt["amount"] = min(value, WALLET_LIMIT - wallet["stubs"])
            wallet["stubs"] += receipt["amount"]
        elif kind == "pack":
            pack = BY_KEY[value]
            if "children" in pack:
                # A box arrives as its separate packs, as it does when bought from the shop.
                items = [grant_pack(state, RANDOM.choice(self.shop.child_candidates(child)))
                         for child in pack["children"]]
                receipt.update(item=items[0], amount=len(items))
            else:
                receipt["item"] = grant_pack(state, pack)
        else:
            inventory = state["inventory"]
            inventory[value] = inventory.get(value, 0) + 1
        return receipt

    def log_result(self, key, rows, receipts, xp):
        progress = " ".join(f"{m.key}={row['progress']}/{m.target}:{row['cycles']}"
                            for m, row in zip(MISSIONS, rows))
        self.log(f"[show20] mission_progress uuid={key} xp_total={xp} {progress}")
        self.log_tiers(key, receipts)

    def log_tiers(self, key, receipts):
        for reward in receipts:
            name = ("xp_repeat" if "repeat" in reward else
                    "xp_tier" if reward["program"] == XP_PATH else "program_tier")
            item = reward.get("item", reward["value"] if reward["kind"] == "card" else "-")
            self.log(f"[show20] {name} uuid={key} program={reward['program']} threshold={reward['threshold']} "
                     f"reward={reward['kind']} amount={reward['amount']} item={item}")

    def postgame(self, post, record):
        rewards = node(post, "rewards")
        missions = node(post, "missions")
        if record is None:
            return
        for earned in record.get("tier_rewards", ()):
            kind, value, amount = (earned[key] for key in ("kind", "value", "amount"))
            if amount and (kind == "pack" or kind == "card" and value in self.profile.catalog):
                fields = self.reward_attrs(kind, value, quantity=amount, pack_instance=earned.get("item", 0))
                fields["source_name"] = TITLES[earned["program"]][0]
                ET.SubElement(rewards, "reward", fields)
        for mission, data in zip(MISSIONS, record.get("mission_progress", ())):
            mission_row(missions, mission, data["progress"], data["cycles"])

    @property
    def state(self):
        return self.profile.data.get("progression", {})

    def points(self, program_id):
        if program_id == XP_PATH:
            return self.profile.data.get("cpu", {}).get("xp", 0)
        if program_id == GRANDERSON_PROGRAM or program_id in self.player_rewards:
            return self.state.get("player_programs", {}).get(str(program_id), {}).get("points", 0)
        if program_id in INNING_KEYS:
            return self.state.get(f"{INNING_KEYS[program_id]}_stars", 0)
        if program_id in MONTHLY:
            return self.monthly_points(program_id=program_id)
        return self.state.get("stars", 0)

    def monthly_repeats(self, program_id):
        return self.monthly_state(self.profile.data, program_id).get("repeats", 0)

    def maximum(self, program_id):
        if program_id == XP_PATH and self.points(program_id) >= REPEAT_START:
            return self.repeat_tier(self.repeats()[0]).threshold
        if program_id in INNING_KEYS and self.points(program_id) >= TIERS[program_id][-1].threshold:
            return self.inning_repeat_tier(self.inning_repeats(program_id), program_id).threshold
        if program_id in MONTHLY and self.points(program_id) >= MONTHLY[program_id].final:
            return self.monthly_repeat_tier(self.monthly_repeats(program_id), program_id).threshold
        return self.tiers(program_id)[-1].threshold

    @staticmethod
    def shown(program_id, value):
        """The XP path's reward headers read "LEVEL <tickets_required>", so its view counts in levels."""
        return 1 + value // XP_PER_LEVEL if program_id == XP_PATH else value

    def program_fields(self, program_id):
        name, desc, texture = TITLES[program_id]
        if program_id == SECOND_INNING and not self.art_108:
            texture = "PROGRAM_SM"
        tile = "COLLECT_1STINNING" if self.art_108 and program_id == FIRST_INNING else texture
        # INFERRED: the 1.00 disc also carries COLLECT_2NDINNING and COLLECT_3RDINNING (1.08 replaces them).
        if program_id == SECOND_INNING and not self.art_108:
            tile = "COLLECT_2NDINNING"
        if program_id == THIRD_INNING:
            tile = "COLLECT_3RDINNING"
        points = self.shown(program_id, self.points(program_id))
        maximum = self.shown(program_id, self.maximum(program_id))
        stage = (min(len(MONTHLY[program_id].stages) - 1, points // APRIL_STAGE_STEP)
                 if program_id in MONTHLY else 0)
        return attrs(id=program_id, name=name, name_short=name, subtitle=desc, description=desc,
                     texture_name=tile, texture_name_bkg=texture, current_stage=stage, remaining_time=0,
                     tickets_earned=min(points, maximum), max_program_tickets=maximum,
                     total_program_tickets=maximum, percent_complete=100 * min(points, maximum) // maximum,
                     is_complete=int(program_id not in (XP_PATH, *INNING_KEYS, *MONTHLY)
                                     and points >= maximum), ui_type=0,
                     is_xp=int(program_id == XP_PATH),
                     is_prestige=0, has_unlimited_reward="False", just_completed_program="False")

    def program_view(self, program_id, moment_goals=(), *, monthly_goals=()):
        program = ET.Element("program", self.program_fields(program_id))
        xp = self.points(program_id)
        points = self.shown(program_id, xp)
        maximum = self.shown(program_id, self.maximum(program_id))
        stages = node(program, "stages")
        if program_id not in MONTHLY:
            stage = node(stages, "stage", stage=0, is_unlocked=1, name=program.get("name"),
                         current_tickets=min(points, maximum), max_tickets=maximum)
        if program_id in MONTHLY:
            self.monthly_stages(stages, MONTHLY[program_id], monthly_goals, points, maximum)
        elif program_id == XP_PATH:
            program.set("xp_earned", str(xp))
            program.set("level_prog", profile_xp_fields(xp)["level_prog"])
            goals = node(stage, "goals", id=1, type=10, is_group=0, is_complete=0, type_tab=0,
                         name="Earn XP", description=f"Finish games and complete missions. Each level is {XP_PER_LEVEL} XP.",
                         tickets=0, mode_name="")
            goal = node(goals, "goal", id=1, type=10, name="Earn XP", description=goals.get("description"),
                        progress_current=min(points, maximum), progress_max=maximum, is_complete=0,
                        tickets=0, type_tab=0, stat="Level", mission_criteria_id=0, preview_count=0)
            node(goal, "items")
        else:
            if program_id in INNINGS:
                self.program_goals(stage)
            elif program_id == GRANDERSON_PROGRAM:
                self.granderson_cpu_goal(stage)
            else:
                self.april_cpu_goal(stage, program_id)
            if moment_goals:
                descriptions = {
                    FIRST_INNING: "Play the linked Moment to earn Program Stars.",
                    GRANDERSON_PROGRAM: "Complete each linked Moment once for six Program points.",
                }
                self.moment_goal_group(stage, moment_goals, descriptions.get(
                    program_id, "Complete each linked Moment to earn Program points."))

        rewards = node(program, "rewards")
        claims = self.state.get("claimed", ())
        tiers = [(tier, int(tier_key(program_id, tier) in claims)) for tier in self.tiers(program_id)]
        if program_id == XP_PATH:
            # The repeatable last row always shows the next unpaid repeat.
            tiers.append((self.repeat_tier(self.repeats()[0]), 0))
        elif program_id in INNING_KEYS:
            tiers.append((self.inning_repeat_tier(self.inning_repeats(program_id), program_id), 0))
        elif program_id in MONTHLY:
            tiers.append((self.monthly_repeat_tier(self.monthly_repeats(program_id), program_id), 0))
        stage_starts = MONTHLY[program_id].stage_starts([tier.threshold for tier, _ in tiers]) \
            if program_id in MONTHLY else ()
        for index, (tier, unlocked) in enumerate(tiers, 1):
            kind, value = self.prize(tier)
            item_attrs = self.reward_attrs(kind, value, preview=True)
            level = self.shown(program_id, tier.threshold) if program_id == XP_PATH else index
            repeat = program_id == XP_PATH and tier.threshold > REPEAT_START
            label = (f"Repeatable every {REPEAT_STEP // XP_PER_LEVEL} levels: {item_attrs['name']}"
                     if repeat else item_attrs["name"])
            if program_id in INNING_KEYS and tier.threshold > TIERS[program_id][-1].threshold:
                label = f"Repeatable every {INNING_REPEAT_STEP} stars: {item_attrs['name']}"
            if program_id in MONTHLY and tier.threshold > MONTHLY[program_id].final:
                label = f"Repeatable every {APRIL_REPEAT_STEP} points: {item_attrs['name']}"
            start_of_stage = int(tier.threshold in stage_starts)
            row = node(rewards, "reward", id=item_attrs["id"], level=level, name=label,
                       type_id=item_attrs["type_id"], tickets_required=self.shown(program_id, tier.threshold),
                       cur_val=min(points, maximum),
                       is_claimed=unlocked, status_index=unlocked, display_index=2 if kind == "stubs" else 1,
                       label_index=2 if kind == "stubs" else 1, start_of_stage=start_of_stage, is_featured=0, no_sell=1)
            node(ET.SubElement(row, "item", item_attrs), "item_exclusives")
            node(node(row, "extras"), "extra", amount=value if kind == "stubs" else 0,
                 type_index=0, label="Stubs")
        return response(program)

    def monthly_stages(self, parent, program, monthly_goals, points, maximum):
        saved = self.monthly_state(self.profile.data, program.id)
        for index, definition in enumerate(program.stages):
            start = index * APRIL_STAGE_STEP
            last = index == len(program.stages) - 1
            end = maximum if last else start + APRIL_STAGE_STEP
            stage = node(parent, "stage", stage=index, name=definition.player,
                         current_tickets=max(0, min(points, end) - start), max_tickets=end - start,
                         is_unlocked=int(points >= start))
            club = CLUBS[definition.club][0]
            wins = saved.get("wins", {}).get(str(index), 0)
            self.cpu_goal(stage, program.goal_base + index, f"Defeat the {club}",
                          f"Win two Play vs. CPU games against the {club} on All-Star or higher. "
                          "Each win earns five points.", APRIL_WIN_POINTS, wins, target=APRIL_WINS_PER_STAGE)
            self.moment_goal_group(stage, monthly_goals[index],
                                   f"Complete each Moment for three {program.month} points.")
            if last and points >= program.final:
                self.cpu_goal(stage, program.repeat_goal, f"Repeat {program.month} CPU Wins",
                              f"Win against {program.clubs_text} on All-Star or higher.",
                              APRIL_WIN_POINTS, (points - program.final) % APRIL_REPEAT_STEP // APRIL_WIN_POINTS,
                              target=APRIL_WINS_PER_STAGE, group_id=4)

    @staticmethod
    def moment_goal_group(stage, goals, desc):
        group = node(stage, "goals", id=3, type=1, is_group=1, name="Moments", description=desc,
                     mode_name="Moments", is_complete=0, type_tab=0, tickets=0)
        for fields in goals:
            goal = node(group, "goal", type=1, type_tab=0, is_complete=int(fields["progress_current"] > 0),
                        mission_criteria_id=0, preview_count=0, mode_name="Moments", **fields)
            node(goal, "items")

    def granderson_cpu_goal(self, stage):
        saved = self.state.get("player_programs", {}).get(str(GRANDERSON_PROGRAM), {})
        complete = int(GRANDERSON_CPU_GOAL in saved.get("goals", ()))
        self.cpu_goal(stage, 50201, "Defeat the Yankees on All-Star",
                      "Win a completed Play vs. CPU game against the Yankees on All-Star (local All-Star preset).",
                      GRANDERSON_CPU_POINTS, complete)

    def april_cpu_goal(self, stage, program_id):
        club = CLUBS[PLAYER_PROGRAMS[program_id].club][0]
        saved = self.state.get("player_programs", {}).get(str(program_id), {})
        complete = int("cpu_win" in saved.get("goals", ()))
        self.cpu_goal(stage, 40000 + program_id, f"Defeat the {club}",
                      f"Win a completed Play vs. CPU game against the {club} on All-Star or higher.", 8, complete)

    @staticmethod
    def cpu_goal(stage, goal_id, name, desc, points, progress, *, target=1, group_id=2):
        complete = int(progress >= target)
        group = node(stage, "goals", id=group_id, type=2, name="Play vs. CPU", description=desc, mode_name="Play vs. CPU",
                     is_group=1, is_complete=complete, tickets=0, type_tab=0)
        goal = node(group, "goal", id=goal_id, type=2, name=name, description=desc, mode_name="Play vs. CPU",
                    tickets=points, type_tab=0, is_complete=complete, mission_criteria_id=0,
                    progress_current=progress, progress_max=target, preview_count=0, stat="Wins")
        node(goal, "items")

    def program_goals(self, stage):
        group = node(stage, "goals", id=2, type=2, name="Play vs. CPU Missions",
                     description="Repeat these missions to earn XP and Program Stars.", mode_name="Play vs. CPU",
                     is_group=1, is_complete=0, tickets=0, type_tab=0)
        units = self.state.get("missions", {})
        for mission in MISSIONS:
            goal = node(group, "goal", id=mission.id, type=2, name=mission.name, description=mission_description(mission),
                        mode_name="Play vs. CPU", tickets=15, type_tab=0, is_complete=0, mission_criteria_id=0,
                        progress_current=units.get(mission.key, 0) % mission.target, progress_max=mission.target,
                        preview_count=0, stat=mission.key.replace("_", " ").title())
            node(goal, "items")

    def reply(self, name, query, moments):
        granderson = GRANDERSON_SET in moments.sets
        if name == "arena_home.panels":
            return home_panels(self.profile, ET.Element("program", self.program_fields(FIRST_INNING)))
        if name == "program.list":
            group = str(query.get("program_group_id", 10000))
            program_id = (FIRST_INNING if group in ("10000", "10001") else
                          GRANDERSON_PROGRAM if group == "10005" and granderson else
                          next(iter(self.monthly_tiers)) if group == "10006" and self.monthly_tiers else 0)
            active = (self.program_fields(program_id) if program_id else
                      attrs(id=0, name="", name_short="", subtitle="", texture_name="",
                            is_complete=0, percent_complete=0))
            # Featured uses the current-program panel. The other categories use their own grids.
            programs = ET.Element("programs", display_mode="1" if program_id == FIRST_INNING else "0")
            if program_id:
                # Show 20 draws each grid cell from the indexed row's texture.
                texture = ("PRO_TILE_1STINN" if program_id == FIRST_INNING else
                           self.granderson_tile if program_id == GRANDERSON_PROGRAM else
                           MONTHLY_TILES.get(program_id, "PROGRAM_SM"))
                ET.SubElement(programs, "program", dict(active, texture_name=texture))
            if group == "10005":
                for player in self.player_rewards:
                    tile = PLAYER_PROGRAMS[player].tile_108 if self.art_108 else "PROGRAM_SM"
                    node(programs, "program", **dict(self.program_fields(player), texture_name=tile))
            if self.april and group in ("10000", "10001"):
                tile = "PRO_TILE_2NDINN" if self.art_108 else "COLLECT_2NDINNING"
                node(programs, "program", **dict(self.program_fields(SECOND_INNING), texture_name=tile))
            if self.may and group in ("10000", "10001"):
                node(programs, "program", **self.program_fields(THIRD_INNING))
            if group == "10006":
                for monthly in list(self.monthly_tiers)[1:]:
                    node(programs, "program", **dict(self.program_fields(monthly),
                                                     texture_name=MONTHLY_TILES.get(monthly, "PROGRAM_SM")))
            self.log(f"[show20] program_list group={group!r} count={len(programs)}")
            return response(ET.Element("active_program", active), programs)
        if name == "program.view":
            players = {str(player): player for player in self.player_rewards}
            if granderson:
                players[str(GRANDERSON_PROGRAM)] = GRANDERSON_PROGRAM
            requested = str(query.get("program_id", 0))
            if requested in ("0", str(FIRST_INNING)):
                program_id = FIRST_INNING
            elif requested == str(XP_PATH):
                program_id = XP_PATH
            elif self.april and requested == str(SECOND_INNING):
                program_id = SECOND_INNING
            elif self.may and requested == str(THIRD_INNING):
                program_id = THIRD_INNING
            elif requested.isdecimal() and int(requested) in self.monthly_tiers:
                program_id = int(requested)
            elif requested in players:
                program_id = players[requested]
            else:
                return response()
            event = "xp_path" if program_id == XP_PATH else "program_view"
            unit = "xp" if program_id == XP_PATH else "stars" if program_id in INNINGS else "points"
            repeats = f" repeats={self.repeats()[0]}" if program_id == XP_PATH else ""
            self.log(f"[show20] {event} program={program_id} {unit}={self.points(program_id)} "
                     f"tiers={len(self.tiers(program_id))}{repeats}")
            if program_id in MONTHLY:
                monthly = MONTHLY[program_id]
                monthly_goals = [moments.program_goals(program_id, set_id=monthly.group + index * 10)
                                 for index in range(1, len(monthly.stages) + 1)]
                return self.program_view(program_id, monthly_goals=monthly_goals)
            return self.program_view(program_id, moments.program_goals(program_id))
        if name == "mission.view_groups":
            groups = ET.Element("mission_groups")
            if query.get("mission_group_category", "") in ("", "mission"):
                node(groups, "mission_group", id=MISSION_GROUP, name="Play vs. CPU Missions",
                     description="Repeatable Diamond Dynasty stat missions.")
            return response(groups)
        missions = ET.Element("missions")
        if self.profile.data["team"] is not None and (
                name != "mission.view_group" or str(query.get("mission_group_id", MISSION_GROUP)) == str(MISSION_GROUP)):
            units = self.state.get("missions", {})
            for mission in MISSIONS:
                mission_row(missions, mission, units.get(mission.key, 0) % mission.target)
        return response(missions)
