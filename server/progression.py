"""Diamond Dynasty CPU missions, program views, and automatic tier rewards."""

import xml.etree.ElementTree as ET
from collections import namedtuple

from dd import face, granderson_disc, home_panels, response
from moment_content import GRANDERSON_CARD, GRANDERSON_PROGRAM, GRANDERSON_SET
from pack_types import BY_KEY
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
}
REPEAT_START = TIERS[XP_PATH][-1].threshold
TITLES = {
    XP_PATH: ("XP Reward Path", "Earn XP in Diamond Dynasty Play vs. CPU.", "ANN_XPREWARDPATH"),
    FIRST_INNING: ("1st Inning Program", "Finish CPU games and complete missions to earn Program Stars.", "PRO_1STINN"),
    GRANDERSON_PROGRAM: ("Curtis Granderson", "Clear seven Moments and defeat the Yankees on All-Star in Play vs. CPU.",
                         "PRO_1STINN"),  # INFERRED local art.
}
PROGRESSION_ROUTES = {
    "arena_home.panels", "program.list", "program.view", "mission.view_client",
    "mission.view_slots", "mission.view_group", "mission.view_groups",
}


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
    def __init__(self, profile, shop, log, *, art_108=False, version="1.00"):
        self.profile = profile
        self.shop = shop
        self.log = log
        self.art_108 = art_108
        # The 1.00 art overlay does not add entries to LiveContent directory scans.
        self.granderson_tile = "PRO_PLAYER_INN_1_GRANDERSON_CURTIS" if version == "1.08" else "PROGRAM_SM"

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

    def settle(self, state, stats, won, base_xp):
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

        xp, receipts = self.award_progress(state, base_xp + mission_xp, stars=10 + 15 * completed)
        return xp, mission_rows, receipts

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

    def award_player_program(self, state, program_id, goal, points):
        if (program_id != GRANDERSON_PROGRAM or GRANDERSON_CARD not in self.profile.catalog
                or granderson_disc(self.profile.catalog) is None):
            return []
        progression = state.setdefault("progression", {})
        program = progression.setdefault("player_programs", {}).setdefault(str(program_id), {})
        goals = program.setdefault("goals", [])
        if goal in goals:
            return []
        goals.append(goal)
        program["points"] = min(GRANDERSON_THRESHOLD, program.get("points", 0) + points)
        claims = progression.setdefault("claimed", [])
        tier, = TIERS[program_id]
        key = tier_key(program_id, tier)
        if program["points"] >= tier.threshold and key not in claims:
            claims.append(key)
            return [self.grant(state, program_id, tier)]
        return []

    def grant(self, state, program_id, tier):
        kind, value = self.prize(tier)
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
        if program_id == GRANDERSON_PROGRAM:
            return self.state.get("player_programs", {}).get(str(program_id), {}).get("points", 0)
        return self.state.get("stars", 0)

    def maximum(self, program_id):
        if program_id == XP_PATH and self.points(program_id) >= REPEAT_START:
            return self.repeat_tier(self.repeats()[0]).threshold
        return TIERS[program_id][-1].threshold

    @staticmethod
    def shown(program_id, value):
        """The XP path's reward headers read "LEVEL <tickets_required>", so its view counts in levels."""
        return 1 + value // XP_PER_LEVEL if program_id == XP_PATH else value

    def program_fields(self, program_id):
        name, desc, texture = TITLES[program_id]
        tile = "COLLECT_1STINNING" if self.art_108 and program_id == FIRST_INNING else texture
        points = self.shown(program_id, self.points(program_id))
        maximum = self.shown(program_id, self.maximum(program_id))
        return attrs(id=program_id, name=name, name_short=name, subtitle=desc, description=desc,
                     texture_name=tile, texture_name_bkg=texture, current_stage=0, remaining_time=0,
                     tickets_earned=min(points, maximum), max_program_tickets=maximum,
                     total_program_tickets=maximum, percent_complete=100 * min(points, maximum) // maximum,
                     is_complete=int(program_id != XP_PATH and points >= maximum), ui_type=0,
                     is_xp=int(program_id == XP_PATH),
                     is_prestige=0, has_unlimited_reward="False", just_completed_program="False")

    def program_view(self, program_id, moment_goals=()):
        program = ET.Element("program", self.program_fields(program_id))
        xp = self.points(program_id)
        points = self.shown(program_id, xp)
        maximum = self.shown(program_id, self.maximum(program_id))
        stage = node(node(program, "stages"), "stage", stage=0, is_unlocked=1, name=program.get("name"),
                     current_tickets=min(points, maximum), max_tickets=maximum)
        if program_id == XP_PATH:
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
            if program_id == FIRST_INNING:
                self.program_goals(stage)
            else:
                self.granderson_cpu_goal(stage)
            if moment_goals:
                desc = ("Play the linked Moment to earn Program Stars." if program_id == FIRST_INNING
                        else "Complete each linked Moment once for six Program points.")
                group = node(stage, "goals", id=3, type=1, is_group=1, name="Moments",
                             description=desc,
                             mode_name="Moments", is_complete=0, type_tab=0, tickets=0)
                for fields in moment_goals:
                    goal = node(group, "goal", type=1, type_tab=0, is_complete=int(fields["progress_current"] > 0),
                                mission_criteria_id=0, preview_count=0, mode_name="Moments", **fields)
                    node(goal, "items")

        rewards = node(program, "rewards")
        claims = self.state.get("claimed", ())
        tiers = [(tier, int(tier_key(program_id, tier) in claims)) for tier in TIERS[program_id]]
        if program_id == XP_PATH:
            # The repeatable last row always shows the next unpaid repeat.
            tiers.append((self.repeat_tier(self.repeats()[0]), 0))
        for index, (tier, unlocked) in enumerate(tiers, 1):
            kind, value = self.prize(tier)
            item_attrs = self.reward_attrs(kind, value, preview=True)
            level = self.shown(program_id, tier.threshold) if program_id == XP_PATH else index
            repeat = program_id == XP_PATH and tier.threshold > REPEAT_START
            label = (f"Repeatable every {REPEAT_STEP // XP_PER_LEVEL} levels: {item_attrs['name']}"
                     if repeat else item_attrs["name"])
            row = node(rewards, "reward", id=item_attrs["id"], level=level, name=label,
                       type_id=item_attrs["type_id"], tickets_required=self.shown(program_id, tier.threshold),
                       cur_val=min(points, maximum),
                       is_claimed=unlocked, status_index=unlocked, display_index=2 if kind == "stubs" else 1,
                       label_index=2 if kind == "stubs" else 1, start_of_stage=0, is_featured=0, no_sell=1)
            node(ET.SubElement(row, "item", item_attrs), "item_exclusives")
            node(node(row, "extras"), "extra", amount=value if kind == "stubs" else 0,
                 type_index=0, label="Stubs")
        return response(program)

    def granderson_cpu_goal(self, stage):
        saved = self.state.get("player_programs", {}).get(str(GRANDERSON_PROGRAM), {})
        complete = int(GRANDERSON_CPU_GOAL in saved.get("goals", ()))
        # INFERRED local goal ID and reuse of the known CPU goal view shape.
        name = "Defeat the Yankees on All-Star"
        desc = "Win a completed Play vs. CPU game against the Yankees on All-Star (local All-Star preset)."
        group = node(stage, "goals", id=2, type=2, name="Play vs. CPU", description=desc, mode_name="Play vs. CPU",
                     is_group=1, is_complete=complete, tickets=0, type_tab=0)
        goal = node(group, "goal", id=50201, type=2, name=name, description=desc, mode_name="Play vs. CPU",
                    tickets=GRANDERSON_CPU_POINTS, type_tab=0, is_complete=complete, mission_criteria_id=0,
                    progress_current=complete, progress_max=1, preview_count=0, stat="Wins")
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
                          GRANDERSON_PROGRAM if group == "10005" and granderson else 0)
            active = (self.program_fields(program_id) if program_id else
                      attrs(id=0, name="", name_short="", subtitle="", texture_name="",
                            is_complete=0, percent_complete=0))
            # Featured uses the current-program panel. The other categories use their own grids.
            programs = ET.Element("programs", display_mode="1" if program_id == FIRST_INNING else "0")
            if program_id:
                # Show 20 draws each grid cell from the indexed row's texture.
                texture = "PRO_TILE_1STINN" if program_id == FIRST_INNING else self.granderson_tile
                ET.SubElement(programs, "program", dict(active, texture_name=texture))
            self.log(f"[show20] program_list group={group!r} count={len(programs)}")
            return response(ET.Element("active_program", active), programs)
        if name == "program.view":
            requested = str(query.get("program_id", 0))
            if requested in ("0", str(FIRST_INNING)):
                program_id = FIRST_INNING
            elif requested == str(XP_PATH):
                program_id = XP_PATH
            elif requested == str(GRANDERSON_PROGRAM) and granderson:
                program_id = GRANDERSON_PROGRAM
            else:
                return response()
            event = "xp_path" if program_id == XP_PATH else "program_view"
            unit = "xp" if program_id == XP_PATH else "points" if program_id == GRANDERSON_PROGRAM else "stars"
            repeats = f" repeats={self.repeats()[0]}" if program_id == XP_PATH else ""
            self.log(f"[show20] {event} program={program_id} {unit}={self.points(program_id)} "
                     f"tiers={len(TIERS[program_id])}{repeats}")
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
