"""Read-only catalogue for the base title's Showdown Select screen."""

import xml.etree.ElementTree as ET

from dd import response
from progression import node
from shop import card_attributes


ENTER = "raids.enter"
RAID_ID = 64001
COVER = "SHOWDOWN_STARTER"
FEATURED_CARD = "1003011"


def catalogue(profile, log, *, art_108=False):
    available = ET.Element("AvailableRaids")
    cover = "SHOWDOWN_1STINNING" if art_108 else COVER
    raid = node(available, "Raid", Id=RAID_ID, Name="Starter Showdown", Description="Preview the starter Showdown.",
               CoverTexture=cover, Timed="false", TimeText="", IsCoop="false", EntryPrice=0, DraftData="{}")
    featured = profile.catalog.get(FEATURED_CARD)
    for kind, runs, stubs, xp in ((3, 1, 100, 0), (4, 0, 300, 500)):
        stage = node(raid, "Node", type=kind, fail="true")
        rewards = node(stage, "Rewards", stubs=stubs, xp=xp, score_modifier=runs,
                       item_quantity=int(kind == 4 and featured is not None))
        node(rewards, "RaidItems")
        players = node(rewards, "PlayerItems")
        if kind == 4 and featured is not None:
            card = featured[0]
            attrs = card_attributes(card, 1, 1, False)
            attrs.update(bat_hand=card.get("bat_hand", "0"), throw_hand=card.get("throw_hand", "0"))
            ET.SubElement(players, "item", attrs)
    log(f"[show20] showdown_select raid={RAID_ID} available=1 in_progress=0 featured={int(featured is not None)}")
    return response(available, ET.Element("InProgressRaids"))
