"""Opt-in player Exchanges for spare cards and repeatable pack rewards."""

import copy
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from dd import DDRequestError, request_number, response
from pack_types import BY_KEY
from progression import node
from shop import card_attributes, description, grant_pack, pack_type


GROUP = 63000
FIRST_MISSION = 630101
PAGE_SIZE = 24
POINTS_PER_COPY = 100
RARITIES = ("Common", "Bronze", "Silver", "Gold", "Diamond")
DESCRIPTION_FIELD = "description_aaaa819e____"
REPEAT_LIMIT_TAB = "repeat_limit_tab_aaaa6iaa__y8"
REPEAT_COUNT = "repeats_afaaa8tty_98"
EXCHANGE_ROUTES = {"mission.view_groups", "mission.view_group", "mission.view_exchange", "mission.advance"}


@dataclass(frozen=True)
class Recipe:
    rarity: int
    copies: int
    reward: str

    @property
    def label(self):
        return f"{RARITIES[self.rarity]} Player Exchange"

    @property
    def target(self):
        return self.copies * POINTS_PER_COPY

    @property
    def text(self):
        return f"Trade {self.copies} spare {RARITIES[self.rarity]} cards for a {BY_KEY[self.reward]['name']}."


# Local exchange rates, from lowest to highest input rarity.
RECIPES = (
    Recipe(0, 3, "exchange-bronze"),
    Recipe(1, 3, "exchange-silver"),
    Recipe(2, 3, "exchange-gold"),
    Recipe(3, 3, "exchange-diamond"),
    Recipe(4, 2, "legends"),
)
BY_RARITY = {recipe.rarity: recipe for recipe in RECIPES}


def selection(query):
    columns = []
    for key in ("item_ids", "item_qtys"):
        raw = query.get(key)
        if not isinstance(raw, str) or not 1 <= len(raw) <= 2048:
            return None
        parts = raw.removesuffix(",").split(",")
        if len(parts) > 99 or any(not part.isascii() or not part.isdecimal() or len(part) > 10 for part in parts):
            return None
        numbers = [int(part) for part in parts]
        if not all(0 < n <= 0x7fffffff for n in numbers):
            return None
        columns.append(numbers)
    ids, counts = columns
    if len(ids) != len(counts) or len(set(ids)) != len(ids):
        return None
    return [[str(item), amount] for item, amount in sorted(zip(ids, counts))]


class Exchanges:
    def __init__(self, profile, shop, log):
        self.profile = profile
        self.shop = shop
        self.log = log

    @property
    def data(self):
        return self.profile.data.get("exchanges", {})

    def groups(self):
        groups = ET.Element("mission_groups")
        node(groups, "mission_group", id=GROUP, name="Players", texture_name="EXCHANGE_PLAYERS")
        return response(groups)

    def missions(self):
        state = copy.deepcopy(self.profile.data)
        data = state.setdefault("exchanges", {})
        active = data.setdefault("active", {})
        offers = data.setdefault("offers", {})
        missions = ET.Element("missions")
        for recipe in RECIPES:
            pack = BY_KEY[recipe.reward]
            if not self.shop.available(pack):
                continue
            rarity = str(recipe.rarity)
            token = active.get(rarity)
            if token is None:
                token = str(data.get("next_id", FIRST_MISSION))
                if int(token) > 0x7fffffff:
                    raise DDRequestError("The native exchange mission ID space is exhausted.")
                active[rarity] = token
                offers[token] = {"rarity": recipe.rarity}
                data["next_id"] = int(token) + 1
            row = node(missions, "mission", id=token, name=recipe.label, description=recipe.text, criteria_id=2,
                       is_complete="false", is_repeatable=1, timed_tab=0, time_remaining=0, repeatable_tab=0,
                       **{REPEAT_LIMIT_TAB: 0, REPEAT_COUNT: data.get("counts", {}).get(rarity, 0)})
            # The reward widget shows the item at display index 1 (0 draws the unknown-item card).
            reward = node(row, "reward", display_index=1)
            kind = pack_type(pack)
            preview = node(reward, "item", id=0, item_id=0, type_id=kind, name=pack["name"],
                           texture_name=pack["texture"], description=description(pack), quantity=1, rarity_id=0,
                           rank=0, quick_sell_value=0, no_sell=1, odds_valid=0, anim_index=0, item_draft_pack_id=0,
                           quantity_tab_index=0, in_squad=0, has_rank_change=0)
            node(preview, "item_exclusives")
            node(reward, "extras")
        if len(missions):
            self.profile.save(state)
        self.log(f"[show20] exchange_missions group={GROUP} offers={len(missions)}")
        return response(missions)

    def eligible(self, recipe):
        squad = self.profile.data.get("squad", {})
        protected = {item for slots in squad.values() for item, _ in slots}
        cards = {}
        for item, quantity in self.profile.data["inventory"].items():
            entry = self.profile.catalog.get(item)
            if entry and item not in protected and quantity > 1 and int(entry[0]["rarity_id"]) == recipe.rarity:
                cards[item] = (entry[0], quantity - 1)
        return cards

    @staticmethod
    def progress(offer, recipe):
        """Points already traded towards this offer. At least one more card always finishes it."""
        return min(offer.get("progress", 0), recipe.target - POINTS_PER_COPY)

    def feed(self, token, offer, recipe, page):
        spent = "receipt" in offer
        if "step" in offer:
            # The game reloads this page after every trade; from now on the same selection is a new trade.
            state = copy.deepcopy(self.profile.data)
            del state["exchanges"]["offers"][token]["step"]
            self.profile.save(state)
        cards = {} if spent else self.eligible(recipe)
        pages = max(1, (len(cards) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = min(max(page, 1), pages)
        start = (page - 1) * PAGE_SIZE
        visible = sorted(cards, key=int)[start:start + PAGE_SIZE]
        feed = ET.Element("feed", page=str(page), total_pages=str(pages))
        text = ("Exchange complete. Reopen Players for another offer." if spent else recipe.text)
        node(feed, "mission", id=token, display_type=0, max_progress=recipe.target,
             current_progress=recipe.target if spent else self.progress(offer, recipe), description=text, **{DESCRIPTION_FIELD: text})
        items = node(feed, "items", count=len(visible), total=len(cards))
        for order, item in enumerate(visible, 1):
            card, spare = cards[item]
            fields = card_attributes(card, order, spare, False)
            fields.update(feed_value=str(POINTS_PER_COPY), is_feed="0", show_feed_value_aaadajazg_x_="1")
            ET.SubElement(items, "item", fields)
        self.log(f"[show20] exchange_feed mission={token} rarity={RARITIES[recipe.rarity]} "
                 f"page={page}/{pages} cards={len(visible)} completed={int(spent)}")
        return response(feed)

    def advance(self, token, offer, recipe, query):
        def result(success):
            return response(ET.Element("advancement_results", state_id=str(int(success))))

        rows = selection(query)
        receipt = offer.get("receipt")
        if receipt and rows == receipt["selection"]:
            self.log(f"[show20] exchange_result mission={token} replay=1 spent=0 packs=0")
            return result(True)
        if offer.get("step") == rows:
            # The same request again before the page was reloaded: its cards are already traded.
            self.log(f"[show20] exchange_partial mission={token} replay=1 spent=0")
            return result(False)
        if receipt or rows is None or not self.shop.available(BY_KEY[recipe.reward]):
            self.log(f"[show20] exchange_refused mission={token} reason=selection")
            return result(False)
        eligible = self.eligible(recipe)
        if any(item not in eligible or count > eligible[item][1] for item, count in rows):
            self.log(f"[show20] exchange_refused mission={token} reason=inventory")
            return result(False)

        # As in the original game, a smaller trade keeps its value (a recording of the real game, 12-23).
        # Every card is worth POINTS_PER_COPY and the goal is a multiple of it, so the goal can always be met
        # exactly: only the copies still needed are taken, and any extra copies stay with the player.
        before = self.progress(offer, recipe)
        needed = (recipe.target - before) // POINTS_PER_COPY
        taken = []
        for item, count in rows:
            take = min(count, needed - sum(qty for _, qty in taken))
            if take:
                taken.append([item, take])
        copies = sum(qty for _, qty in taken)
        state = copy.deepcopy(self.profile.data)
        for item, count in taken:
            state["inventory"][item] -= count
        data = state["exchanges"]
        saved = data["offers"][token]
        if copies < needed:
            saved["progress"] = before + copies * POINTS_PER_COPY
            saved["step"] = rows
            self.profile.save(state)
            self.log(f"[show20] exchange_partial mission={token} rarity={RARITIES[recipe.rarity]} replay=0 "
                     f"spent={copies} progress={saved['progress']}/{recipe.target}")
            return result(False)  # The game shows the new progress after reloading; "complete" is only for 1.
        pack = grant_pack(state, BY_KEY[recipe.reward])
        saved.pop("step", None)
        saved["receipt"] = {"selection": rows, "pack": pack}
        rarity = str(recipe.rarity)
        del data["active"][rarity]
        counts = data.setdefault("counts", {})
        counts[rarity] = counts.get(rarity, 0) + 1
        self.profile.save(state)
        self.log(f"[show20] exchange_result mission={token} rarity={RARITIES[recipe.rarity]} "
                 f"replay=0 spent={copies} packs=1 item={pack} repeats={counts[rarity]}")
        return result(True)

    def reply(self, name, query):
        if name == "mission.view_groups":
            return self.groups() if query.get("mission_group_category") == "exchange" else None
        if name == "mission.view_group":
            return self.missions() if request_number(query, "mission_group_id", -1, GROUP) == GROUP else None
        token = str(request_number(query, "mission_id", -1, 0x7fffffff, minimum=FIRST_MISSION))
        offer = self.data.get("offers", {}).get(token)
        if offer is None:
            return None
        recipe = BY_RARITY[offer["rarity"]]
        if name == "mission.view_exchange":
            return self.feed(token, offer, recipe, request_number(query, "page", 1, 0x7fffffff))
        return self.advance(token, offer, recipe, query)
