"""September 11 Topps Now Moments, staged behind the experimental "topps-content" switch."""

from moment_content import TOPPS_GROUP, Moment, MomentSet, Start


TOPPS_SEPTEMBER_SET = 61320  # INFERRED local set and Moment IDs, after the August set 61310.
TOPPS_SEPTEMBER_PACK = "topps-september-11"

# CONFIRMED by SDS (September 11, 2020): finishing the set lets the player choose
# 3 of these 6 Diamond Topps Now cards; the clubs and positions are SDS's.
# INFERRED: the Moment names, objectives, opponents, starts and the zero per-Moment
# Stubs/XP. SDS did not publish the week's Moments. Each player's disc Live card
# bats for his club in the slot for his position.
TOPPS_SEPTEMBER_PLAYERS = (
    # player, disc Live card, club, opponent, Moment name, objective, field, target, plate appearances
    ("Trea Turner", "1015887", 17, 18, "Turner Sets the Table", "Get two hits", "H", 2, 4),
    ("Adam Duvall", "1015534", 15, 16, "Duvall Goes Deep", "Hit a home run", "HR", 1, 4),
    ("Eugenio Suárez", "1015506", 21, 23, "Suárez Finds the Gap", "Get an extra-base hit", "XBH", 1, 3),
    ("Brad Miller", "1015216", 24, 20, "Miller Drives Them In", "Drive in two runs", "RBI", 2, 4),
    ("Franmil Reyes", "1016725", 6, 7, "Franmil Leaves the Yard", "Hit a home run", "HR", 1, 4),
    ("Alex Dickerson", "1015873", 29, 27, "Dickerson Stays Hot", "Get two hits", "H", 2, 4),
)

TOPPS_SEPTEMBER = MomentSet(
    TOPPS_SEPTEMBER_SET, TOPPS_GROUP, "Topps Now", "September 11",
    "Complete all six Moments to choose three Topps Now cards.", pack=TOPPS_SEPTEMBER_PACK)


def september_moments():
    for index, (player, card, club, opponent, name, objective, field, target, appearances) in enumerate(
            TOPPS_SEPTEMBER_PLAYERS, 1):
        start = Start(user_club=club, opponent=opponent, stadium=club, inning=1,
                      runners=(-1, 1, 2) if field == "RBI" else (-1, -1, -1))
        yield Moment(TOPPS_SEPTEMBER_SET + index, name, f"{objective} with {player}.", "batting", field, target,
                     "", 0, appearances, start, 0, 0, set_id=TOPPS_SEPTEMBER_SET, featured_card=card,
                     duration_type="plate_appearances")


TOPPS_SEPTEMBER_MOMENTS = tuple(september_moments())
