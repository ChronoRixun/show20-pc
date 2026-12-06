"""Show 20 pack shelf prices, draw rules, and artwork."""

from card_import import stand_in_id

# Ordinary draw weights are Common, Bronze, Silver, Gold, Diamond.
REGULAR = [50, 32, 12, 5, 1]
BELOW_DIAMOND = [50, 32, 12, 6, 0]
GOLD_PLUS = [0, 0, 0, 90, 10]
DIAMOND = [0, 0, 0, 0, 100]
HEADLINER_INSERT = [0, 0, 75, 15, 10]
HEADLINER_FEATURE_WEIGHT = 50  # Out of 100 given a Diamond insert.
LIVE = {"series": ["Live"]}
SPECIAL = {"non_live": True}


def slot(weights, pool=LIVE, **fields):
    return dict(weights=weights, pool=pool, **fields)


def regular(key, name, art, price, draws, detail=""):
    return dict(key=key, name=name, texture=art, cost=price, draws=draws, detail=detail)


def tier(weight, pool, fallback=None):
    return dict(weight=weight, pool=pool, fallback=fallback)


def choice(key, name, art, price, offers, tiers, *, picks=1, detail=""):
    return dict(key=key, name=name, texture=art, cost=price, offers=offers, picks=picks,
                tiers=tiers, detail=detail)


def bundle(key, name, art, price, children, detail=""):
    return dict(key=key, name=name, texture=art, cost=price, children=children, detail=detail)


def named(names, **fields):
    return dict(names=names.split("|"), **fields)


def special_diamonds(minimum=85, maximum=99):
    return dict(SPECIAL, rarity=[4], minimum=minimum, maximum=maximum)


# Entries with no verified old shop price use the local price shown here.
# Keep Show and Ballin' first for existing XP and program reward references.
PRODUCTS = [
    regular("show", "The Show Pack", "PACK_THESHOW", 200, [slot(REGULAR)] * 4),
    regular("ballin", "Ballin' Is a Habit Pack", "PACK_BALLINHABIT", 500,
            [slot(REGULAR)] * 3 + [slot(GOLD_PLUS)], "At least one Gold or Diamond Live player."),
    bundle("box-5", "The Show 5-Pack Box", "BOX05_THESHOW", 1000, ["show"] * 5),
    bundle("box-10", "The Show 10-Pack Box", "BOX10_THESHOW", 1900, ["show"] * 10),
    bundle("box-20", "The Show 20-Pack Box", "BOX20_THESHOW", 3600, ["show"] * 20),
    bundle("box-50", "The Show 50-Pack Box", "BOX50_THESHOW", 8500, ["show"] * 50),
    bundle("ballin-5", "Ballin' Is a Bundle", "BOX5_BALLIN", 2400, ["ballin"] * 5),
    regular("flashbacks", "Flashbacks & Legends Pack", "PACK_LEGENDS", 1200,
            [slot([18, 21, 23, 23, 15], SPECIAL)] * 4, "Four non-Live catalogue cards from all available series."),
    regular("flash", "Flash Sale Diamond Pack", "PACK_DIAMONDPLAYERS", 25_000,
            [slot(DIAMOND, {})], "One Diamond player."),
    regular("flash-live", "Flash Sale Live Series Diamond", "CPACK_DIAMONDLIVESERIES", 4500,
            [slot(DIAMOND)], "One Live Series Diamond."),
    regular("opening", "Opening Day Live Diamond", "CPACK_XP_DIAMONDLIVESERIES", 3500,
            [slot(DIAMOND, dict(LIVE, minimum=85, maximum=89))], "One 85–89 Live Series Diamond."),
]

CLUBS = (
    ("Baltimore Orioles", "ORIOLES"), ("Boston Red Sox", "REDSOX"), ("New York Yankees", "YANKEES"),
    ("Tampa Bay Rays", "RAYS"), ("Toronto Blue Jays", "BLUEJAYS"), ("Chicago White Sox", "WHITESOX"),
    ("Cleveland Indians", "INDIANS"), ("Detroit Tigers", "TIGERS"), ("Kansas City Royals", "ROYALS"),
    ("Minnesota Twins", "TWINS"), ("Los Angeles Angels", "ANGELS"), ("Oakland Athletics", "ATHLETICS"),
    ("Seattle Mariners", "MARINERS"), ("Texas Rangers", "RANGERS"), ("Houston Astros", "ASTROS"),
    ("Atlanta Braves", "BRAVES"), ("Miami Marlins", "MARLINS"), ("Washington Nationals", "NATIONALS"),
    ("New York Mets", "METS"), ("Philadelphia Phillies", "PHILLIES"), ("Chicago Cubs", "CUBS"),
    ("Cincinnati Reds", "REDS"), ("Milwaukee Brewers", "BREWERS"), ("Pittsburgh Pirates", "PIRATES"),
    ("St. Louis Cardinals", "CARDINALS"), ("Arizona Diamondbacks", "DIAMONDBACKS"),
    ("Colorado Rockies", "ROCKIES"), ("Los Angeles Dodgers", "DODGERS"), ("San Diego Padres", "PADRES"),
    ("San Francisco Giants", "GIANTS"),
)
for team_id, (name, texture) in enumerate(CLUBS):
    PRODUCTS.append(regular(f"club-{team_id}", f"{name} Team Pack", f"PACK_{texture}", 300,
                            [slot(REGULAR, dict(LIVE, team=team_id))] * 4, "Club-specific Live Series players."))

# Published featured players. Sets 27 and 30 have no verified feature in the retained material.
HEADLINERS = (
    ("Jeff Bagwell", "All-Star"), ("Jimmy Rollins", ""), ("Eric Gagne", "Breakout"), ("Johnny Bench", "Postseason"),
    ("Ty Cobb", "Breakout"), ("John Franco", "Signature"), ("Vida Blue", "Breakout"), ("Dale Murphy", "All-Star"),
    ("Robb Nen", "Veteran"), ("Miguel Cabrera", "All-Star"), ("Christy Mathewson", "Postseason"),
    ("Nick Madrigal", "Future Stars"), ("Luis Patino", "Future Stars"), ("Ozzie Smith", "Awards"),
    ("Cy Young", "Veteran"), ("Jason Heyward", "Awards"), ("Spencer Howard", "Future Stars"),
    ("Paul Molitor", "Awards"), ("Rob Dibble", "Prime"), ("Matt Kemp", "Prime"), ("Cole Hamels", "Signature"),
    ("Carter Kieboom", "Future Stars"), ("Bret Saberhagen", "Awards"), ("Jake McGee", "Prime"),
    ("Matt Wieters", "Awards"), ("Sixto Sanchez", "Future Stars"), ("", ""),
    ("Michael Brantley", "Prime"), ("Mike Scott", "Awards"), ("", ""), ("Dylan Carlson", "Future Stars"),
    ("Kris Bryant", "Awards"), ("Charlie Blackmon", "Awards"), ("Alan Trammell", "Signature"),
    ("Brendan McKay", "Future Stars"), ("Yadier Molina", ""), ("J.D. Martinez", ""), ("Don Sutton", ""),
    ("Jose Altuve", ""), ("Christian Pache", "Future Stars"), ("Trevor Story", "Awards"),
    ("Noah Syndergaard", "Prime"), ("Joey Bart", "Future Stars"), ("Matt Chapman", "Awards"),
    ("John Smoltz", "Signature"), ("Jesus Luzardo", "Future Stars"), ("Todd Helton", "Signature"),
    ("Duke Snider", "Signature"), ("Royce Lewis", "Future Stars"), ("Max Scherzer", "Awards"),
)
for number, (player, series) in enumerate(HEADLINERS, 1):
    preferred = named(player, rarity=[4], **({"series": [series]} if series else SPECIAL)) if player else None
    detail = f"Featured in 2020: {player}. 1 in 10 any Diamond." if player else "1 in 10 any Diamond."
    PRODUCTS.append(regular(f"headliners-{number}", f"Headliners Set {number}", "PACK_SET1", 900,
                            [slot(BELOW_DIAMOND)] * 3 + [slot(HEADLINER_INSERT, {}, preferred=preferred,
                                                             feature_weight=HEADLINER_FEATURE_WEIGHT)], detail))

HEADLINER_KEYS = [f"headliners-{n}" for n in range(1, 51)]
FLASH_HEADLINERS = "|".join(player for player, _ in HEADLINERS[:23] if player)
PRODUCTS.extend([
    bundle("headliners-2-launch", "Headliners 2-Pack Bundle (Sets 1–31)", "PACK_SET1", 1650,
           [HEADLINER_KEYS[:31]] * 2),
    bundle("headliners-box-2", "Headliners 2-Pack Bundle (Sets 1–50)", "PACK_SET1", 1700, [HEADLINER_KEYS] * 2),
    bundle("headliners-box-3", "Headliners 3-Pack Bundle", "PACK_SET1", 2400, [HEADLINER_KEYS] * 3),
    regular("headliners-flash", "Flash Sale Headliners Diamond (Sets 1–23)", "PACK_SET1", 6000,
            [slot(DIAMOND, named(FLASH_HEADLINERS, non_live=True), fallback=SPECIAL)],
            "One historical featured player where represented, with a local Diamond fallback."),
    choice("headliners-choice", "Headliners Choice Pack", "PACK_SET1", 6500, 3,
           [tier(100, named("|".join(player for player, _ in HEADLINERS if player), non_live=True, rarity=[4]),
                 special_diamonds())], detail="Historical featured players with local catalogue editions."),
])

PROSPECTS = (
    "Luis Robert|Jarred Kelenic|Nate Pearson|Leody Taveras|Justin Dunn|Cristian Pache",
    "Jesus Luzardo|Royce Lewis|Julio Rodriguez|Michael Kopech|Nick Madrigal",
    "Casey Mize|Jarred Kelenic|Andrew Vaughn|Brendan McKay|Brendan Rodgers|Sixto Sanchez|Sean Murphy",
)
for number, players in enumerate(PROSPECTS, 1):
    bands = ((200, 86, 86), (70, 87, 88), (30, 89, 99))
    PRODUCTS.append(choice(
        f"prospect-{number}", f"Prospect Series Set {number} Choice Pack", "CPACK_XP_HIGHDIAMOND", 3200, 3,
        [tier(weight, named(players, series=["Prospect", "Future Stars"], minimum=lo, maximum=hi),
              special_diamonds(lo, hi)) for weight, lo, hi in bands],
        detail="One Diamond in a rolled 86, 87–88 or 89+ tier. Local replacements fill unavailable prospects.",
    ))

DUCKS_BASE = "Daniel Murphy|Salvador Perez|Fernando Rodney|Orlando Hernandez|Dave Kingman"
DUCKS_RARE = "Andrew McCutchen|Wade Boggs|Zack Greinke"
DUCKS_ELITE = "Aroldis Chapman|Ernie Banks|Jo Adell"
# Rating bands protect the documented tiers even when a named edition is absent.
duck_base = tier(75, named(DUCKS_BASE, non_live=True, minimum=92, maximum=96), special_diamonds(92, 96))
duck_rare = tier(25, named(DUCKS_RARE, non_live=True, minimum=97, maximum=98), special_diamonds(97, 98))
PRODUCTS.extend([
    choice("ducks", "Ducks on the Pond Choice Pack", "CPACK_XP_HIGHDIAMOND", 35_000, 3,
           [duck_base, duck_rare], detail="One 92+ Diamond. 1 in 4 for a 97–98 tier."),
    choice("ducks-elite", "Elite Ducks on the Pond Choice Pack", "CPACK_XP_HIGHDIAMOND", 35_000, 3,
           [duck_base, dict(duck_rare, weight=15),
            tier(10, named(DUCKS_ELITE, non_live=True, minimum=97), special_diamonds(97))],
           detail="One 92+ Diamond. 1 in 10 for the elite tier, local partition between base and rare."),
    choice("beach", "Beach Ball Choice Pack", "CPACK_XP_HIGHDIAMOND", 40_000, 3,
           [tier(75, named("Kenny Lofton|Eric Gagne|Jorge Posada", non_live=True, minimum=96, maximum=98),
                 special_diamonds(96, 98)),
            tier(25, named("Luis Robert|Nolan Ryan|Rogers Hornsby", non_live=True, minimum=99),
                 special_diamonds(99))],
           detail="Choose one Diamond. 1 in 4 for the 99 OVR tier."),
])

DERBY = (
    ("Luis Gonzalez|Jason Giambi|Dave Parker", "Yoenis Cespedes|Giancarlo Stanton|Robinson Cano"),
    ("Garret Anderson|Todd Frazier|Tino Martinez", "Aaron Judge|Pete Alonso|Cal Ripken Jr."),
)
for number, (base, rare) in enumerate(DERBY, 1):
    PRODUCTS.append(choice(
        f"derby-{number}", f"Home Run Derby Set {number} Choice Pack", "CPACK_DIAMOND", 4500, 3,
        [tier(75, named(base, series=["Home Run Derby"], rarity=[4]), special_diamonds(90, 95)),
         tier(25, named(rare, series=["Home Run Derby"], rarity=[4]), special_diamonds(96))],
        detail="One Diamond. 1 in 4 rare round. Missing Derby editions use local Diamond substitutes.",
    ))

PROGRAM_CHOICES = (
    ("Todd Helton|Roy Oswalt|Duke Snider", "Adam Dunn", "CPACK_1ST_C", "CPACK_1ST_B", 91, 80),
    ("Hanley Ramirez|Joe Carter|Bob Feller", "", "CPACK_2ND_C", "CPACK_2ND_B", 91, 80),
    ("Chipper Jones|Brian Roberts|Shane Victorino", "", "CPACK_DIAMOND", "CPACK_DIAMOND", 92, 85),
    ("Jacoby Ellsbury|Joe Torre|Felix Hernandez", "Ted Williams|Chris Archer|Ryan Braun",
     "CPACK_DIAMOND", "CPACK_DIAMOND", 95, 85),
    ("Mariano Rivera|David Ortiz|Larry Walker", "", "CPACK_DIAMOND", "CPACK_DIAMOND", 98, 85),
    ("Greg Maddux|Jimmy Rollins|Stan Musial", "", "CPACK_DIAMOND", "CPACK_DIAMOND", 98, 85),
    ("Walter Johnson|Frank Thomas|Bryce Harper", "", "CPACK_DIAMOND", "CPACK_DIAMOND", 98, 85),
    ("Ivan Rodriguez|Clayton Kershaw|Ty Cobb", "", "CPACK_DIAMOND", "CPACK_DIAMOND", 98, 85),
    ("Honus Wagner|Kenley Jansen|Jimmie Foxx", "Steve Finley|Vida Blue", "CPACK_DIAMOND", "CPACK_DIAMOND", 98, 85),
)
ORDINALS = ("1st", "2nd", "3rd", "4th", "5th", "6th", "7th", "8th", "9th")
for number, (boss, hench, boss_art, hench_art, boss_rating, hench_rating) in enumerate(PROGRAM_CHOICES, 1):
    for level, players, art, rating, price in (
            ("Boss", boss, boss_art, boss_rating, 6000), ("Henchman", hench, hench_art, hench_rating, 2200)):
        fallback = dict(SPECIAL, minimum=rating, maximum=93 if level == "Henchman" else 99)
        pool = named(players, non_live=True, minimum=rating) if players else fallback
        PRODUCTS.append(choice(
            f"inning-{number}-{level.lower()}", f"{ORDINALS[number-1]} Inning {level} Choice Pack", art,
            price, 3, [tier(100, pool, fallback)], detail="Historical names where available, with local replacements.",
        ))

PRODUCTS.extend([
    regular("inning-10-boss", "10th Inning Griffey Reward Pack", "CPACK_DIAMOND", 8500,
            [slot(DIAMOND, named("Ken Griffey Jr.", non_live=True, minimum=98), fallback=special_diamonds(98))],
            "A local sale of the earned boss card, with a substitute if unavailable."),
    choice("topps-launch", "Topps Now Launch Choice Pack", "CPACK_DIAMOND", 1600, 3,
           [tier(100, named("Ji-Man Choi|Kyle Hendricks", series=["Topps Now"], rarity=[4]), special_diamonds(85, 94))],
           picks=2, detail="Local picks reproduce the two-of-three format."),
    choice("topps-weekly", "Topps Now Weekly Choice Pack", "CPACK_DIAMOND", 2800, 6,
           [tier(100, {"series": ["Topps Now"], "rarity": [4]}, special_diamonds(85, 96))],
           picks=3, detail="Local weekly pool in the published three-of-six format."),
    choice("month-awards", "Monthly Awards Choice Pack", "CPACK_DIAMOND", 3700, 3,
           [tier(100, {"series": ["Monthly Awards"], "rarity": [4]}, special_diamonds(90, 97))],
           detail="Local player equivalent for the Monthly Awards reward path."),
    choice("postseason", "2020 Postseason Round Choice Pack", "CPACK_DIAMOND", 3600, 3,
           [tier(100, {"series": ["Postseason", "2020 Postseason"], "rarity": [4]}, special_diamonds(88, 95))],
           detail="Available Postseason editions with local Diamond replacements."),
    choice("postseason-ws", "2020 World Series Program Choice Pack", "CPACK_DIAMOND", 4600, 3,
           [tier(100, {"series": ["Postseason", "2020 Postseason"], "minimum": 95}, special_diamonds(95))],
           detail="Local high Postseason tier."),
    choice("players-qf", "Players League Quarterfinals Choice Pack", "CPACK_DIAMOND", 2300, 3,
           [tier(100, {"series": ["Players League"], "maximum": 88}, special_diamonds(85, 88))]),
    choice("players-sf", "Players League Semifinals Choice Pack", "CPACK_DIAMOND", 3000, 3,
           [tier(100, {"series": ["Players League"], "minimum": 89}, special_diamonds(89, 95))]),
    choice("rib", "Run It Back Choice Pack", "CPACK_DIAMOND", 3900, 5,
           [tier(100, named("Andruw Jones|Elvis Andrus|Lee Smith|Greg Holland|Jim Edmonds|Cliff Lee",
                            non_live=True, rarity=[4]), special_diamonds(90))],
           detail="Five options. Local roster matches where available."),
    choice("rib-expanded", "Run It Back Expanded Choice Pack", "CPACK_DIAMOND", 4500, 5,
           [tier(100, named("Dennis Eckersley|Adam Dunn|Johnny Damon|Bruce Sutter|Fergie Jenkins|Orlando Cepeda|"
                            "Luis Aparicio|Warren Spahn|Josh Hader|Chris Davis|Carlos Gonzalez|Andruw Jones|"
                            "Elvis Andrus|Lee Smith|Greg Holland|Jim Edmonds|Cliff Lee", non_live=True, rarity=[4]),
                 special_diamonds(90))],
           detail="Five options from archived players and local replacements."),
    choice("finest", "2020 Finest Choice Pack", "CPACK_DIAMOND", 5200, 3,
           [tier(100, {"series": ["Finest"], "rarity": [4]})]),
    choice("legends", "Legends Choice Pack", "PACK_LEGENDS", 3500, 3,
           [tier(100, {"series": ["Disc Legends"], "rarity": [4]}, special_diamonds())]),
    bundle("jump-start", "Jump Start Choice Pack Bundle", "CPACK_JUMPSTART_LAUNCH", 32_000,
           ["finest", ["derby-1", "derby-2"], ["prospect-1", "prospect-2", "prospect-3"], "legends",
            "headliners-choice", "headliners-choice", "headliners-choice"]),
])

# Player-only earned and edition equivalents. Equipment, stadiums, and cosmetics are outside the player catalogue.
REWARD_CHOICES = (
    ("xp-silver", "XP Silver Player Choice", "CPACK_XP_SILVER", 600, 2, LIVE),
    ("xp-silver-bundle", "XP Silver Bundle Choice", "CPACK_XP_SILVERBUNDLE", 900, 2, LIVE),
    ("xp-gold-live", "XP Gold Live Series Choice", "CPACK_XP_GOLDLIVESERIES", 1200, 3, LIVE),
    ("xp-gold", "XP Gold Player Choice", "CPACK_XP_GOLD", 1200, 3, {}),
    ("xp-gold-bundle", "XP Gold Bundle Choice", "CPACK_XP_GOLDBUNDLE", 1600, 3, {}),
    ("xp-gold-legacy", "Gold Legacy Choice", "CPACK_GOLDLEGACY", 1300, 3, SPECIAL),
    ("xp-gold-batter", "XP Gold Batter Choice", "CPACK_XP_GOLDBATTER", 1200, 3, {"batter": True}),
    ("xp-gold-pitcher", "XP Gold Pitcher Choice", "CPACK_XP_GOLDPITCHER", 1200, 3, {"batter": False}),
    ("xp-gold-both", "XP Gold Batter or Pitcher Choice", "CPACK_XP_GOLDBOTH", 1300, 3, {}),
    ("xp-diamond-live", "XP Diamond Live Series Choice", "CPACK_XP_DIAMONDLIVESERIES", 4800, 4, LIVE),
    ("xp-high-live", "XP High Diamond Live Series Choice", "CPACK_XP_HIGHDIAMONDLIVESERIES", 5900, 4,
     dict(LIVE, minimum=90)),
    # CONFIRMED Level 80 names (content-extract.md §2). The local catalogue supplies the available editions.
    ("xp-high", "XP Level 80 High Diamond Choice", "CPACK_XP_HIGHDIAMOND", 7000, 4,
     named("Hal Newhouser|Corey Kluber|Rollie Fingers|Willie McCovey|Rickey Henderson", non_live=True, minimum=90)),
    ("xp-nostalgia", "XP Nostalgia Choice", "CPACK_XP_NOSTALGIA", 5500, 4, special_diamonds(88)),
    ("xp-endgame", "XP Endgame Choice", "CPACK_XP_NOSTALGIA_ENDGAME", 8500, 4, special_diamonds(98)),
    ("xp-starter", "XP Program Starter Choice", "CPACK_XP_PROGRAMSTARTER", 1900, 4, special_diamonds(85, 89)),
    ("xp-prestige", "Prestige XP Choice", "CPACK_XPREWARD_PRESTIGE", 9000, 4, special_diamonds(98)),
    ("xp-reward", "XP Reward Choice", "CPACK_XPREWARD", 4000, 4, special_diamonds(85, 96)),
    ("ranked-pennant", "Ranked Pennant Race Choice", "CPACK_RANKEDSEASONS_P", 4400, 4, special_diamonds(88, 96)),
    ("ranked-ws", "Ranked World Series Choice", "CPACK_RANKEDSEASONS_WS", 8900, 4, special_diamonds(97)),
    ("br-flawless", "Battle Royale Flawless Choice", "CPACK_BR_FLAWLESS", 9200, 4, special_diamonds(97)),
    ("preorder", "Preorder Diamond Player Choice", "CPACK_DIAMOND_PREORDER", 2600, 4, special_diamonds(85, 94)),
    ("diamond-7", "One-of-Seven Diamond Choice", "CPACK_DIAMONDPLAYER1OF7", 4600, 4, special_diamonds()),
)
for key, name, art, price, rarity, pool in REWARD_CHOICES:
    fallback = special_diamonds(90) if key == "xp-high" else None
    PRODUCTS.append(choice(key, name, art, price, 7 if key == "diamond-7" else 5 if key == "xp-high" else 3,
                           [tier(100, dict(pool, rarity=[rarity]), fallback)], detail="Local player reward pool."))

for key, name, art, price, rarity, pool, count in (
        ("exchange-bronze", "Bronze Live Exchange Pack", "PACK_EXCHANGE_BRONZE_LIVE", 350, 1, LIVE, 1),
        ("exchange-silver", "Silver Live Exchange Pack", "PACK_EXCHANGE_SILVER_LIVE", 650, 2, LIVE, 1),
        ("exchange-gold", "Gold Live Exchange Pack", "PACK_EXCHANGE_GOLD_LIVE", 1250, 3, LIVE, 1),
        ("exchange-diamond", "Diamond Exchange Pack", "PACK_EXCHANGEDIAMOND", 4400, 4, {}, 1),
        ("silver-topper-1", "Silver Topper Pack", "PACK_SILVERTOPPERS_1", 650, 2, LIVE, 1),
        ("silver-topper-3", "3-Silver Topper Pack", "PACK_SILVERTOPPERS_3", 1800, 2, LIVE, 3),
        ("silver-topper-8", "8-Silver Topper Pack", "PACK_SILVERTOPPERS_8", 4400, 2, LIVE, 8),
        ("gold-topper", "Gold Topper Pack", "PACK_GOLDTOPPERS_1", 1250, 3, LIVE, 1),
        ("intro-pitcher", "Intro Gold Pitcher Pack", "PACK_DD_INTROGOLDPITCHER", 1200, 3, {"batter": False}, 1),
):
    PRODUCTS.append(regular(key, name, art, price, [slot([int(i == rarity) * 100 for i in range(5)], pool)] * count,
                            "Local player reward pool."))

for key, name, art, price, children in (
        ("edition-standard", "Standard Edition Player Bundle", "BOX_STANDARD", 1200, ["show"] * 5),
        ("edition-mvp", "MVP Edition Player Bundle", "BOX_MVP", 3600, ["show"] * 10 + ["preorder"]),
        ("edition-deluxe", "Digital Deluxe Player Bundle", "BOX_DIGITALDELUXE", 5800, ["show"] * 20 + ["preorder"]),
        ("edition-15th", "15th Anniversary Player Bundle", "BOX_15THANNIVERSARYGAMESTOP", 5800,
         ["show"] * 20 + ["preorder"]),
):
    PRODUCTS.append(bundle(key, name, art, price, children, "Local player-only edition equivalent."))

for key, name, art in (
        ("conquest", "Conquest Reward Pack", "PACK_CONQUEST"), ("drops", "Twitch Drops Player Pack", "PACK_TWITCHDROPS"),
        ("beta", "Beta Player Reward Pack", "PACK_BETA"), ("profile", "Universal Profile Player Pack",
         "PACK_UNIVERSAL_PROFILE"), ("cotw", "Challenge of the Week Player Pack", "PACK_COTW"),
):
    PRODUCTS.append(regular(key, name, art, 250, [slot(REGULAR)] * 4, "Local player-only reward equivalent."))

for code, name, art, rank in (
        ("st", "Spring Training", "ST", REGULAR), ("rs", "Regular Season", "RS", REGULAR),
        ("as", "All-Star", "AS", REGULAR), ("wc", "Wild Card", "WC", GOLD_PLUS),
        ("ds", "Division Series", "DS", GOLD_PLUS), ("cs", "Championship Series", "CS", GOLD_PLUS),
        ("p", "Pennant Race", "P", GOLD_PLUS), ("ws", "World Series", "WS", DIAMOND),
):
    PRODUCTS.append(regular(f"ranked-pack-{code}", f"Ranked {name} Reward Pack", f"PACK_RANKEDSEASONS_{art}", 950,
                            [slot(REGULAR)] * 3 + [slot(rank)], "Local player reward tier."))

# INFERRED local packs for imported special cards (card_import.py). "imported" limits a pool to the
# stand-ins, so these stay off the shelf until an import supplies cards of their series. Imported
# cards also join the series and name pools above (Topps Now, Monthly Awards, Postseason, Players
# League, Derby and inning names, Flashbacks and the special Diamond fallbacks) by their edition.
IMPORTED = {"imported": True}
PRODUCTS.extend([
    choice("imported-prestige", "Prestige Choice Pack", "CPACK_XPREWARD_PRESTIGE", 9000, 3,
           [tier(100, dict(IMPORTED, series=["Prestige"]))], detail="Archived Prestige editions."),
    choice("imported-prospects", "Future Stars and Prospect Choice Pack", "CPACK_XP_HIGHDIAMOND", 3200, 3,
           [tier(100, dict(IMPORTED, series=["Future Stars", "Prospect"]))],
           detail="Archived Future Stars and Prospect editions."),
    choice("imported-derby", "Home Run Derby Archive Choice Pack", "CPACK_DIAMOND", 4500, 3,
           [tier(100, dict(IMPORTED, series=["Home Run Derby"]))], detail="Archived Home Run Derby editions."),
    choice("imported-editions", "Special Editions Choice Pack", "CPACK_DIAMOND", 4000, 5,
           [tier(100, IMPORTED)], detail="Any archived special edition."),
])

BY_KEY = {product["key"]: product for product in PRODUCTS}
if len(BY_KEY) != len(PRODUCTS):
    raise ValueError("Duplicate pack product key.")

# CONFIRMED choose two from the six named August 17–23 players (content-extract.md §3).
# INFERRED catalogue fallback stays within Topps Now editions. This is earned only.
AUGUST_TOPPS_REWARD = choice(
    "topps-august-17-23", "August 17–23 Topps Now Choice Pack", "CPACK_DIAMOND", 0, 6,
    [tier(100, named("Lucas Giolito|Jose Abreu|Kenta Maeda|Trent Grisham|Dansby Swanson|Triston McKenzie",
                     series=["Topps Now"]), {"series": ["Topps Now"]})],
    picks=2, detail="Choose two Topps Now cards. The local pool fills missing weekly editions from the same series.",
)
BY_KEY[AUGUST_TOPPS_REWARD["key"]] = AUGUST_TOPPS_REWARD

# CONFIRMED choose three of the six Diamond players SDS listed for September 11.
# Each slot prefers the player's Topps Now edition: Turner's is in the local
# catalogue and Suarez's comes from the opt-in import. The four others have no
# archived card data, so each slot falls back to the same player's disc Live card
# (INFERRED). Earned only, behind the topps-content switch.
SEPTEMBER_TOPPS_REWARD = choice(
    "topps-september-11", "September 11 Topps Now Choice Pack", "CPACK_DIAMOND", 0, 6,
    [tier(100, {"item_options": [
        ["137951794", "1015887"],
        ["1015534"],
        [stand_in_id("424a86714113e18879e2ddd853473aa8"), "1015506"],
        ["1015216"],
        ["1016725"],
        ["1015873"],
    ]})],
    picks=3, detail="Choose three players. Local catalogue editions fill the named choices.",
)
BY_KEY[SEPTEMBER_TOPPS_REWARD["key"]] = SEPTEMBER_TOPPS_REWARD
BY_KEY["april-show-3"] = bundle("april-show-3", "The Show 3-Pack Bundle", "PACK_THESHOW", 0, ["show"] * 3)

# CONFIRMED choice names. Each slot prefers its documented edition where the
# catalogue has it. The same player's other listed editions are INFERRED fallbacks.
for key, name, art, item_options in (
    ("april-inning-henchmen", "2nd Inning Henchman Choice Pack", "CPACK_2ND_B",
     [["323994451", "1015297"],
      [stand_in_id("0a3c2b2b0922d062bea48a0172f8025f"), "1017147"],
      [stand_in_id("19476197eb1991bedc8ce1c956fc9829"), "1015888"]]),
    ("april-inning-bosses", "2nd Inning Boss Choice Pack", "CPACK_2ND_C",
     # Both Hanley editions are INFERRED substitutes for the unresolved launch edition.
     [[stand_in_id("4e4dfebee38dd25062b6888505bcca50"), "1016857"],
      ["166595569", "1015644"],
      ["705564818", "1003047"]]),
):
    BY_KEY[key] = choice(key, name, art, 0, 3, [tier(100, {"item_options": item_options})],
                         detail="Pick one player. Local catalogue editions fill the named choices.")

# Third Inning rewards (May 1). CONFIRMED names. The henchman series are PARTIAL:
# the guide says only Gold. The imported Rookie Sutter and All-Star Griffey Sr. are
# each player's only Gold edition in the archive, with their disc cards as INFERRED
# fallbacks. Gold (Veteran) Trammell has no archived card data, so he is omitted.
# Chipper and Victorino use INFERRED disc editions. Roberts uses the local archived Prime.
# No 1.08 choice-pack art exists for this inning, so the generic Diamond face is used.
BY_KEY["show-2"] = bundle("show-2", "The Show 2-Pack Bundle", "PACK_THESHOW", 0, ["show"] * 2)
for key, name, art, item_options in (
    ("may-inning-henchmen", "3rd Inning Henchman Choice Pack", "CPACK_DIAMOND",
     [[stand_in_id("5f68d79da98d5ad7e2fa873c8c8c0383"), "1008029"],
      [stand_in_id("5810733635b8629df4a4badaaef78f6c"), "1016281"]]),
    ("may-inning-bosses", "3rd Inning Boss Choice Pack", "CPACK_DIAMOND",
     [["1000761"],
      ["970870121", "1017155"],
      ["1017201"]]),
):
    BY_KEY[key] = choice(key, name, art, 0, len(item_options), [tier(100, {"item_options": item_options})],
                         detail="Pick one player. Local catalogue editions fill the named choices.")

PACK_ART_108 = {
    **{f"headliners-{number}": f"PACK_SET{number}" for number in range(2, 26)},
    **{f"prospect-{number}": f"CPACK_PROSPECTS_SET{number}" for number in range(1, 4)},
}
