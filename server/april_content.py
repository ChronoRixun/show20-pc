"""April 2020 program definitions and locally authored offline challenges."""

from dataclasses import dataclass

from card_import import stand_in_id
from moment_content import GRANDERSON_GROUP, Moment, MomentSet, Start


SECOND_INNING = 10102
APRIL_AWARDS = 10301
APRIL_GROUP = 61500
APRIL_STAGE_STEP = 25
APRIL_WIN_POINTS = 5
APRIL_WINS_PER_STAGE = 2
APRIL_REPEAT_STEP = APRIL_WIN_POINTS * APRIL_WINS_PER_STAGE


@dataclass(frozen=True)
class PlayerProgram:
    name: str
    set_id: int
    club: int
    opponent: int
    edition: str
    disc: str
    tile_108: str
    pitching: bool = False
    inning: int = SECOND_INNING  # Program that the completed card credits with 20 stars.

    def reward(self, catalogue):
        return local_edition(catalogue, self.disc, self.edition)


def local_edition(catalogue, disc, archive=""):
    # INFERRED same-player disc fallback. An imported matching edition wins.
    if archive:
        imported = stand_in_id(archive)
        if imported in catalogue:
            return imported
    return disc if disc in catalogue else None


# Historical reward players and All-Star CPU opponents. Local IDs and fallback
# editions are INFERRED. The importer supplies the matching editions when available.
PLAYER_PROGRAMS = {
    10202: PlayerProgram("Al Kaline", 61410, 7, 6, "eaac44eefff218557692720f8a56af4e", "1003056", "PROGRAM_SM"),
    10203: PlayerProgram("Bob Gibson", 61420, 24, 23, "e6ceb6cde9578ed6229ba2da69234a14", "1003051",
                         "PRO_PLAYER_INN_2_GIBSON", pitching=True),
    10204: PlayerProgram("Jorge Posada", 61430, 2, 1, "3ca2b8b0c23b708334ab580a299f1ef6", "1000133",
                         "PRO_PLAYER_INN_2_POSADA"),
}


# Authored situations and point splits. The seven Kaline/Gibson and nine Posada
# goals are worth 42 total per player. An All-Star CPU win adds the other eight.
PLAYER_CHALLENGES = {
    10202: (
        ("Make Contact", "Get a hit", "H", 1, 2, "0", 6),
        ("Drive the Gap", "Get an extra-base hit", "XBH", 1, 3, "0", 6),
        ("Keep the Line Moving", "Get two hits", "H", 2, 4, "0", 6),
        ("Find the Seats", "Hit a home run", "HR", 1, 4, "0", 6),
        ("Two Hard Hits", "Get two extra-base hits", "XBH", 2, 5, "1", 6),
        ("Three Trips Aboard", "Get three hits", "H", 3, 5, "1", 6),
        ("Bring Them Home", "Drive in two runs", "RBI", 2, 4, "1", 6),
    ),
    10203: (
        ("Work the First", "Strike out one batter", "K", 1, 1, "0", 6),
        ("Finish the Frame", "Strike out two batters", "K", 2, 1, "0", 6),
        ("Through Two", "Strike out three batters", "K", 3, 2, "0", 6),
        ("Keep Missing Bats", "Strike out four batters", "K", 4, 3, "1", 6),
        ("Set Down Five", "Strike out five batters", "K", 5, 4, "1", 6),
        ("Protect the Lead", "Strike out six batters", "K", 6, 4, "1", 6),
        ("Seven Strikeouts", "Strike out seven batters", "K", 7, 5, "2", 6),
    ),
    10204: (
        ("First Swing", "Get a hit", "H", 1, 2, "0", 5),
        ("Off the Wall", "Get an extra-base hit", "XBH", 1, 3, "0", 5),
        ("Into the Bleachers", "Hit a home run", "HR", 1, 4, "0", 5),
        ("Another Chance", "Get two hits", "H", 2, 4, "0", 5),
        ("Extra Bases Twice", "Get two extra-base hits", "XBH", 2, 5, "0", 5),
        ("On Board Again", "Get three hits", "H", 3, 5, "1", 5),
        ("Cash In the Runner", "Drive in a run", "RBI", 1, 3, "1", 4),
        ("Two Runs In", "Drive in two runs", "RBI", 2, 4, "1", 4),
        ("Final At-Bats", "Get two hits", "H", 2, 4, "2", 4),
    ),
}


def challenge(id, row, *, player, card, program, set_id, club, opponent, pitching=False):
    # An optional eighth field names a Moment-specific opponent.
    name, objective, field, target, duration, difficulty, points, *override = row
    opponent = override[0] if override else opponent
    start = Start(user_club=club, opponent=opponent, stadium=club, inning=1,
                  top=pitching, user_score=int(pitching), difficulty=difficulty,
                  runners=(-1, 1, 2) if field == "RBI" else (-1, -1, -1))
    return Moment(id, name, f"{objective} with {player}.", "pitching" if pitching else "batting",
                  field, target, "", 0, duration, start, 0, 0,
                  program_stars=points, set_id=set_id, featured_card=card,
                  duration_type="innings" if pitching else "plate_appearances", program=program)


def player_sets(catalogue, clubs, programs=PLAYER_PROGRAMS, challenges=PLAYER_CHALLENGES):
    for program_id, program in programs.items():
        card = program.reward(catalogue)
        if card is None or not {program.club, program.opponent} <= clubs.keys():
            continue
        entry = MomentSet(program.set_id, GRANDERSON_GROUP, "Player Programs", program.name,
                          f"Earn points for the {program.name} Player Program.")
        featured = program.disc if program.disc in catalogue else card
        members = [
            challenge(program.set_id + index, row, player=program.name, card=featured,
                      program=program_id, set_id=program.set_id, club=program.club,
                      opponent=program.opponent, pitching=program.pitching)
            for index, row in enumerate(challenges[program_id], 1)
        ]
        if not {member.start.opponent for member in members} <= clubs.keys():
            continue
        yield program_id, card, entry, members


@dataclass(frozen=True)
class MonthlyStage:
    player: str
    club: int
    opponent: int
    disc: str
    archive: str = ""
    pitching: bool = False


# CONFIRMED featured players and CPU clubs. Each disc entry below is an
# INFERRED substitute for that player's 2020 Monthly Awards edition.
APRIL_STAGES = (
    MonthlyStage("Ryan Zimmerman", 17, 18, "1003631", "746fa5b27a8a3fdef80f4425117c31aa"),
    MonthlyStage("Patrick Corbin", 25, 27, "1014892", pitching=True),
    MonthlyStage("Tim Anderson", 5, 6, "1016117", "9f31aa0b674ca2c515ecadd7fd077bc6"),
    MonthlyStage("Tyler Glasnow", 3, 1, "1015663", pitching=True),
)
# INFERRED disc Didi when the imported Monthly Awards edition is absent.
APRIL_REWARDS = (
    (25, "1003631", APRIL_STAGES[0].archive), (50, "1014892", ""),
    (75, "1016117", APRIL_STAGES[2].archive), (90, "1015663", ""),
    (100, "1015029", "9bdfecfe66fecf56fd005e745f960c81"),
)

APRIL_FINAL = APRIL_STAGE_STEP * len(APRIL_STAGES)

# CONFIRMED player, pack, and Stubs thresholds. The skin at 95 becomes Stubs (INFERRED).
APRIL_OTHER_ROWS = (
    (15, "pack", "show"), (30, "pack", "show"), (40, "pack", "april-show-3"),
    (55, "pack", "show"), (60, "stubs", 500), (65, "pack", "april-show-3"),
    (70, "stubs", 1000), (80, "pack", "show"), (85, "stubs", 750), (95, "stubs", 250),
)


@dataclass(frozen=True)
class MonthlyProgram:
    """A gated 25/50/75/100 Monthly Awards program and its saved-state key."""
    id: int
    group: int
    month: str
    state_key: str
    stages: tuple
    rewards: tuple  # (points, disc ID, imported archive UUID or "")
    other_tiers: tuple  # (points, kind, value)
    clubs_text: str
    goal_base: int
    repeat_goal: int

    @property
    def name(self):
        return f"{self.month} Monthly Awards"

    @property
    def final(self):
        return APRIL_STAGE_STEP * len(self.stages)

    def stage_for_set(self, set_id):
        return (set_id - self.group) // 10 - 1

    def stage_starts(self, thresholds):
        """The first reward row inside each stage carries the client's stage marker."""
        return {min(point for point in thresholds if point > index * APRIL_STAGE_STEP)
                for index in range(len(self.stages))}


APRIL = MonthlyProgram(APRIL_AWARDS, APRIL_GROUP, "April", "april_awards", APRIL_STAGES, APRIL_REWARDS,
                       APRIL_OTHER_ROWS, "the Nationals, Diamondbacks, White Sox or Rays", 50301, 50305)

# Locally authored short challenges. Each stage gives 15 points through
# five Moments, followed or preceded by two 5-point CPU wins.
MONTHLY_BATTING = (
    ("Reach Safely", "Get a hit", "H", 1, 2, "0", 3),
    ("Find Open Grass", "Get an extra-base hit", "XBH", 1, 4, "0", 3),
    ("Two Hits", "Get two hits", "H", 2, 4, "0", 3),
    ("Clear the Fence", "Hit a home run", "HR", 1, 4, "1", 3),
    ("Drive In the Lead", "Drive in two runs", "RBI", 2, 4, "1", 3),
)
MONTHLY_PITCHING = (
    ("Strike One", "Strike out one batter", "K", 1, 1, "0", 3),
    ("Two Strikeouts", "Strike out two batters", "K", 2, 2, "0", 3),
    ("Three Strikeouts", "Strike out three batters", "K", 3, 3, "0", 3),
    ("Four Strikeouts", "Strike out four batters", "K", 4, 3, "1", 3),
    ("Five Strikeouts", "Strike out five batters", "K", 5, 4, "1", 3),
)


def april_stage_for_set(set_id):
    return APRIL.stage_for_set(set_id)


def monthly_sets(catalogue, program=APRIL):
    for index, stage in enumerate(program.stages, 1):
        set_id = program.group + 10 * index
        rows = MONTHLY_PITCHING if stage.pitching else MONTHLY_BATTING
        entry = MomentSet(set_id, program.group, program.name, stage.player,
                          f"{program.month} stage {index}. Earn three points per Moment after unlocking this stage.")
        featured = stage.disc if stage.disc in catalogue else local_edition(catalogue, stage.disc, stage.archive)
        members = [
            challenge(set_id + offset, row, player=stage.player, card=featured, program=program.id,
                      set_id=set_id, club=stage.club, opponent=stage.opponent, pitching=stage.pitching)
            for offset, row in enumerate(rows, 1)
        ]
        yield entry, members
