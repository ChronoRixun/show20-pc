"""Local Moments and editable starting situations for the base title."""

from dataclasses import dataclass


GROUP_ID = 61000
SET_ID = 61010
ART_LARGE = "MOM_SET_STARTER"
ART_SMALL = "MOM_SET_STARTER_SM"
SET_STUBS = 250
SET_XP = 300
SET_PACK = "show"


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
