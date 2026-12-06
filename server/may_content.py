"""May 2020 program definitions: Third Inning, its Player Programs and May Monthly Awards."""

from april_content import MonthlyProgram, MonthlyStage, PlayerProgram


THIRD_INNING = 10103  # INFERRED local ID.
MAY_AWARDS = 10302  # INFERRED local ID.
MAY_GROUP = 61600  # INFERRED local group, set and Moment IDs.

# CONFIRMED May 1 milestones. Stubs at 240 substitute for the Classic Stadium
# choice (INFERRED), as in the earlier innings.
THIRD_INNING_ROWS = (
    (5, "pack", "show"), (100, "pack", "headliners-12"), (140, "pack", "show"),
    (150, "pack", "may-inning-henchmen"), (180, "pack", "prospect-1"), (200, "pack", "ballin"),
    (240, "stubs", 250), (280, "pack", "show-2"), (300, "pack", "may-inning-bosses"),
    (350, "pack", "box-5"), (400, "stubs", 2000), (450, "pack", "prospect-3"),
    (550, "pack", "headliners-13"), (600, "stubs", 3000),
)

# CONFIRMED players, editions where an import exists, CPU clubs, seven 6-point
# Moments and the 8-point All-Star-or-higher win. Each completed card credits
# 20 Third Inning stars. Local IDs, Moment opponents and the tiles are INFERRED.
PLAYER_PROGRAMS = {
    # Breakout Keith Hernandez, Cardinals. The disc card is the INFERRED fallback.
    10205: PlayerProgram("Keith Hernandez", 61440, 24, 23, "35ba92dba7d4ffcb70b1815f9c0008fd", "1016371",
                         "PROGRAM_SM", inning=THIRD_INNING),
    # Rookie Andre Dawson, Expos (local Nationals). No Rookie import exists, so the
    # disc card is the INFERRED reward.
    10206: PlayerProgram("Andre Dawson", 61450, 17, 18, "", "1015646", "PROGRAM_SM", inning=THIRD_INNING),
}

# CONFIRMED Moment names and difficulties (Rookie "0", Veteran "1", All-Star "2").
# The historical goals run up to five games with two stats each. These local
# goals use one player stat in a short window (INFERRED), as in the April batch.
PLAYER_CHALLENGES = {
    10205: (
        ("Opening Series", "Get two hits", "H", 2, 4, "1", 6),
        ("Keith Crushes The Astros", "Get an extra-base hit", "XBH", 1, 4, "2", 6, 14),
        ("Fear The Stache", "Get an extra-base hit", "XBH", 1, 3, "1", 6),
        ("Hernandez Hits Braves", "Get a hit", "H", 1, 3, "2", 6, 15),
        ("Hernandez Hitting Machine", "Get three hits", "H", 3, 5, "1", 6),
        ("MVP Race", "Get two extra-base hits", "XBH", 2, 5, "1", 6),
        ("NL Batting Title", "Get two hits", "H", 2, 4, "2", 6),
    ),
    10206: (
        ("First Career Home Run", "Hit a home run", "HR", 1, 4, "1", 6),
        ("Dawson's Breakout Begins", "Get two hits", "H", 2, 4, "1", 6),
        ("4-Hit Performance", "Get an extra-base hit", "XBH", 1, 4, "2", 6),
        ("Dawson Drops Cubs", "Get two extra-base hits", "XBH", 2, 5, "1", 6, 20),
        ("Awesome Dawson", "Get three hits", "H", 3, 5, "1", 6),
        ("The Hawk", "Get a hit", "H", 1, 3, "1", 6),  # Difficulty unlisted; Veteran is INFERRED.
        ("Rookie Of The Year", "Hit a home run", "HR", 1, 5, "1", 6),
    ),
}

# CONFIRMED featured players and CPU clubs. Crawford and Dietrich prefer their
# imported Monthly Awards editions. Every disc entry is an INFERRED substitute.
MAY_STAGES = (
    MonthlyStage("Brandon Crawford", 29, 27, "1014648", "52bba0492bf9dafb0adc932f95c72407"),
    MonthlyStage("Hector Neris", 19, 18, "1015571", pitching=True),
    MonthlyStage("Derek Dietrich", 21, 22, "1015160", "2fe8c763d38d70e7d3e00b95f22a48be"),
    MonthlyStage("Alex Wood", 27, 29, "1015184", pitching=True),
)
# INFERRED disc Correa for the May Monthly Awards (Lightning) edition.
MAY_REWARDS = (
    (25, "1014648", MAY_STAGES[0].archive), (50, "1015571", ""),
    (75, "1015160", MAY_STAGES[2].archive), (90, "1015184", ""), (100, "1015347", ""),
)
# CONFIRMED intermediate tiers. The yellow Lightning skin at 95 becomes Stubs (INFERRED).
MAY_OTHER_ROWS = (
    (10, "stubs", 500), (15, "pack", "show"), (20, "stubs", 1000), (30, "pack", "show-2"),
    (35, "stubs", 1000), (40, "pack", "april-show-3"), (45, "stubs", 1500), (55, "pack", "show"),
    (60, "stubs", 1500), (65, "pack", "april-show-3"), (70, "stubs", 2000), (80, "pack", "show-2"),
    (85, "stubs", 2000), (95, "stubs", 250),
)
MAY = MonthlyProgram(MAY_AWARDS, MAY_GROUP, "May", "may_awards", MAY_STAGES, MAY_REWARDS, MAY_OTHER_ROWS,
                     "the Giants, Phillies, Reds or Dodgers", 50311, 50315)
