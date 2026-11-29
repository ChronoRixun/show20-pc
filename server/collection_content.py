"""Live Series collection rewards and their local catalogue item IDs."""

# CONFIRMED launch reward names and published ratings (content-extract.md §7).
# The pins use the local catalogue. Where the historical edition is missing,
# the same-player edition is an INFERRED local substitute.
# Division order also defines the child collections.
DIVISIONS = (
    ("AL East", (0, 1, 2, 3, 4), ("Roberto Alomar", 91, "1000915")),
    ("AL Central", (5, 6, 7, 8, 9), ("Walter Johnson", 90, "1003013")),
    ("AL West", (14, 10, 11, 12, 13), ("Billy Wagner", 94, "1001126")),
    ("NL East", (15, 16, 18, 19, 17), ("Mike Schmidt", 92, "1003078")),
    ("NL Central", (20, 21, 22, 23, 24), ("Willie Stargell", 90, "1003083")),
    ("NL West", (25, 26, 27, 28, 29), ("Tony Gwynn", 93, "1002492")),
)
CLUB_REWARDS = (
    ("Mark Trumbo", 80, "1014236"),
    ("Shane Victorino", 86, "1017201"),
    ("Jason Giambi", 92, "1016827"),
    ("Evan Longoria", 85, "1016842"),
    ("A.J. Burnett", 84, "1000789"),
    ("Mark Buehrle", 82, "1017188"),
    ("Cody Allen", 88, "1014984"),
    ("Jack Morris", 81, "1015890"),
    ("Mike Minor", 80, "1014276"),
    ("Torii Hunter", 86, "1000511"),
    ("Garret Anderson", 85, "1000555"),
    ("Sean Doolittle", 88, "927052620"),
    ("Robinson Canó", 81, "1016822"),
    ("Michael Young", 84, "1000720"),
    ("Nolan Ryan", 92, "1003077"),
    ("Ryan Klesko", 87, "1017213"),
    ("Al Leiter", 81, "1017195"),
    ("Vladimir Guerrero", 91, "1000857"),
    ("John Olerud", 89, "1017198"),
    ("Robin Roberts", 86, "1017199"),
    ("Mark Prior", 86, "1016995"),
    ("George Foster", 85, "1017190"),
    ("Dan Plesac", 87, "1017153"),
    ("Andrew McCutchen", 83, "1016848"),
    ("Jason Isringhausen", 85, "1017193"),
    ("Luis González", 87, "1001367"),
    ("Adam Ottavino", 85, "1014384"),
    ("Mike Piazza", 92, "1000916"),
    ("Steve Finley", 87, "1001369"),
    ("Matt Williams", 83, "1016875"),
)
LEAGUE_REWARDS = (
    ("American League", ("Craig Biggio", 99, "1017148")),
    ("National League", ("Gary Sheffield", 99, "1017302")),
)
MLB_REWARD = ("Mickey Mantle", 99, "259886942")
