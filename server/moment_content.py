"""Local Moments and editable starting situations for the base title."""

from dataclasses import dataclass


GROUP_ID = 61000
SET_ID = 61010
ART_LARGE = "MOM_SET_STARTER"
ART_SMALL = "MOM_SET_STARTER_SM"
SET_STUBS = 250
SET_XP = 300
SET_PACK = "show"
GRANDERSON_PROGRAM = 10201  # INFERRED local ID.
GRANDERSON_GROUP = 61200
GRANDERSON_SET = 61210
GRANDERSON_CARD = "199028920"  # Local archived Diamond edition.
TOPPS_GROUP = 61300  # INFERRED local group, set and Moment IDs.
TOPPS_SET = 61310


@dataclass(frozen=True)
class Start:
    # All starting values and club assignments are local stand-ins.
    user_club: int = 1
    opponent: int = 0
    inning: int = 9
    top: bool = False
    user_score: int = 0
    cpu_score: int = 0
    balls: int = 0
    strikes: int = 0
    outs: int = 0
    runners: tuple[int, int, int] = (-1, -1, -1)
    user_batter: int = 0
    cpu_batter: int = 0
    user_pitcher: int = 0
    cpu_pitcher: int = 0
    home: bool = True
    stadium: int = 1
    difficulty: str = "0"


@dataclass(frozen=True)
class Moment:
    id: int
    name: str
    objective: str
    mode: str
    field: str
    target: int
    loss_field: str
    loss_target: int
    duration: int
    start: Start
    stubs: int
    xp: int
    program_stars: int = 0
    card: str = ""
    set_id: int = SET_ID
    featured_card: str = ""
    games: int = 1
    duration_type: str = "outs"
    additional: tuple[str, int] | None = None
    program: int = 0

    @property
    def team_id(self):
        return self.id + 100


MOMENTS = (
    Moment(61011, "Walk It Off", "Score one run to walk it off in the bottom of the ninth.",
           "batting", "R", 1, "OUTS", 3, 3, Start(), 100, 150),
    Moment(61012, "One Big Swing", "Hit one home run before making three outs.",
           "batting", "HR", 1, "OUTS", 3, 3, Start(inning=8, cpu_score=1, user_batter=2),
           150, 200, program_stars=10),
    Moment(61013, "Two-Hit Afternoon", "Tally two hits before making three outs.",
           "batting", "H", 2, "OUTS", 3, 3, Start(inning=7, user_batter=1),
           125, 150, card="1003011"),
    Moment(61014, "Tie It Up", "Hit a home run with a runner aboard before making three outs.",
           "batting", "HR", 1, "OUTS", 3, 3,
           Start(user_score=1, cpu_score=3, balls=1, strikes=1, runners=(-1, 1, -1), user_batter=2),
           175, 200),
    Moment(61015, "Close It Out", "Strike out two batters without giving up a run.",
           "pitching", "K", 2, "RUNS", 1, 3,
           Start(top=True, user_score=1, balls=1, strikes=2, cpu_batter=1),
           125, 150),
)


def granderson(id, name, objective, field, target, difficulty, stubs, xp, *, games=1,
               opponent=0, appearances=4, additional=None):
    # INFERRED club lineups, stadium, inning, counts, plate appearances and
    # per-Moment splits. Local splits sum to the CONFIRMED 2,750 Stubs / 6,950 XP.
    return Moment(id, name, objective, "batting", field, target, "", 0, appearances,
                  Start(user_club=2, opponent=opponent, stadium=2, inning=1, difficulty=difficulty),
                  stubs, xp, program_stars=6, set_id=GRANDERSON_SET, featured_card=GRANDERSON_CARD,
                  games=games, duration_type="plate_appearances", additional=additional,
                  program=GRANDERSON_PROGRAM)


# CONFIRMED names, difficulties, game counts and six points (content-extract.md §3).
# INFERRED local objectives where the native score map can carry only one total
# per actor ID. Two-stat goals use one player stat and one Yankees team stat.
MOMENTS += (
    granderson(61211, "Curtis Celebrates ASG Selection", "Hit 1 HR with Granderson and 3 XBH with the Yankees.",
               "HR", 1, "1", 400, 1000, games=3, additional=("XBH", 3)),
    granderson(61212, "2011 All-Star Game", "Get 1 hit with Granderson.",
               "H", 1, "2", 250, 600, appearances=1),
    granderson(61213, "Series vs. Angels", "Hit 4 XBH with Granderson and drive in 7 runs with the Yankees.",
               "XBH", 4, "0", 450, 1150, games=3, opponent=10, additional=("RBI", 7)),
    granderson(61214, "The Grandy Man", "Hit 1 HR with Granderson.",
               "HR", 1, "0", 250, 600, appearances=1),
    granderson(61215, "Granderson's 40th Homer", "Hit 1 HR with Granderson.",
               "HR", 1, "0", 250, 600, appearances=1),
    granderson(61216, "Season vs. Rangers", "Get 14 hits with Granderson and 6 XBH with the Yankees.",
               "H", 14, "1", 650, 1650, games=9, opponent=13, additional=("XBH", 6)),
    granderson(61217, "2011 ALDS", "Get 5 hits with Granderson and 2 XBH with the Yankees.",
               "H", 5, "1", 500, 1350, games=5, opponent=7, additional=("XBH", 2)),
)


# CONFIRMED six names and objectives (content-extract.md §3). INFERRED starts,
# local Live lineups, missing featured identities (Machado and Abreu), duration,
# scoring attribution and zero per-Moment Stubs/XP because amounts are unknown.
MOMENTS += (
    Moment(61311, "Lieutenant Dansby", "Hit 1 HR with Dansby Swanson.", "batting", "HR", 1, "", 0, 4,
           Start(user_club=15, opponent=19, stadium=15, inning=1), 0, 0,
           set_id=TOPPS_SET, featured_card="1015996", duration_type="plate_appearances"),
    Moment(61312, "King Kenta", "Pitch 8 innings, strike out 12 with Kenta Maeda and allow at most 1 hit.",
           "pitching", "K", 12, "HITS", 2, 8, Start(user_club=9, opponent=22, stadium=9, inning=1, top=True), 0, 0,
           set_id=TOPPS_SET, featured_card="1016004", duration_type="innings", additional=("IP", 8)),
    Moment(61313, "Welcome to Slam Diego", "Hit 1 HR with Manny Machado and drive in 4 runs with San Diego.",
           "batting", "HR", 1, "", 0, 1, Start(user_club=28, opponent=13, stadium=28, runners=(0, 1, 2)), 0, 0,
           set_id=TOPPS_SET, featured_card="1015004", duration_type="plate_appearances", additional=("RBI", 4)),
    Moment(61314, "Dr. Sticks Shoves", "Pitch 6 innings, strike out 10 with Triston McKenzie and allow at most 1 run.",
           "pitching", "K", 10, "RUNS", 2, 6, Start(user_club=6, opponent=7, stadium=6, inning=1, top=True,
                                                  difficulty="1"), 0, 0,
           set_id=TOPPS_SET, featured_card="1016988", duration_type="innings", additional=("IP", 6)),
    Moment(61315, "Grish for Three", "Get 3 extra-base hits with Trent Grisham.", "batting", "XBH", 3, "", 0, 4,
           Start(user_club=28, opponent=13, stadium=28, inning=1), 0, 0,
           set_id=TOPPS_SET, featured_card="1017222", duration_type="plate_appearances"),
    Moment(61316, "Bombs Away", "Get 4 hits with José Abreu and 2 extra-base hits with Chicago.",
           "batting", "H", 4, "", 0, 4, Start(user_club=5, opponent=20, stadium=5, inning=1, difficulty="1"), 0, 0,
           set_id=TOPPS_SET, featured_card="1015324", games=2, duration_type="plate_appearances", additional=("XBH", 2)),
)


@dataclass(frozen=True)
class MomentSet:
    id: int
    group_id: int
    group: str
    name: str
    description: str
    repeatable: bool = False
    stubs: int = 0
    xp: int = 0
    pack: str = ""


SETS = (
    MomentSet(SET_ID, GROUP_ID, "Starter Moments", "First Steps", "Win each Moment to earn a pack.",
              True, SET_STUBS, SET_XP, SET_PACK),
    MomentSet(GRANDERSON_SET, GRANDERSON_GROUP, "Player Programs", "Curtis Granderson",
              "Earn six Curtis Granderson Program points for each Moment."),
    MomentSet(TOPPS_SET, TOPPS_GROUP, "Topps Now", "August 17–23",
              "Complete all six Moments to choose two Topps Now cards.", pack="topps-august-17-23"),
)
