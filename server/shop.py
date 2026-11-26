"""Local Stubs shelves, purchase receipts, and unopened pack inventory."""

import copy
import random
import uuid
import xml.etree.ElementTree as ET
from collections import Counter

from dd import DDRequestError, request_number, response, squad_face


# Local prices and rarity weights in Common, Bronze, Silver, Gold, Diamond order.
REGULAR = [50, 32, 12, 5, 1]
PRODUCTS = (
    dict(name="The Show Pack", texture="PACK_THESHOW", cost=200, draws=[REGULAR] * 4),
    dict(name="Ballin' Is a Habit Pack", texture="PACK_BALLINHABIT", cost=500,
         draws=[REGULAR] * 3 + [[0, 0, 0, 90, 10]]),
)
PACK_TYPE = 4
# These ranges sit above the catalogue's player IDs and fit a signed guest integer.
OFFER_BASE = 1_600_000_000
INSTANCE_BASE = 1_700_000_000
RANDOM = random.SystemRandom()

DISABLED_REPLIES = {
    "show_shop_product.view_psn": "<response><products/><redeemables/></response>",
    "show_shop_product.redeem_all": "<response><purchases/></response>",
    "arena_tutorial.inventory.view_packs": "<response><items/></response>",
    "marketplace.view": '<response has_newly_completed_orders="false"><items/><dynamic_filters/>'
                        '<search_filters/></response>',
    "marketplace.view_listing": '<response><marketplace owned="0" sellable="0"/>'
                                '<items_to_sell/><items_to_buy/></response>',
    "marketplace.view_my_orders": "<response><orders/></response>",
    "marketplace.view_completed_orders": "<response><orders/></response>",
}
REFUSALS = {
    "show_shop_product.redeem": "Platform purchases and entitlements are disabled.",
    "arena_tutorial.inventory.open_pack": "No tutorial packs are available.",
    "inventory.draft_pack_open": "No choice packs are available.",
    "inventory.draft_pack_submit_picks": "No choice packs are available.",
    "inventory.quick_sell": "The local collection keeps all copies of each card.",
    "marketplace.submit_order": "The Marketplace is disabled.",
    "marketplace.cancel_order": "The Marketplace is disabled.",
}
SHOP_ROUTES = DISABLED_REPLIES.keys() | REFUSALS.keys() | {
    "show_shop_product.view", "show_shop_product.buy", "show_shop_product.purchase_complete",
    "inventory.view_packs", "inventory.open_pack", "inventory.check_pending_items",
}


def description(pack):
    counts = Counter(map(tuple, pack["draws"]))
    weights = ", ".join(f"{n} draw{'s' if n != 1 else ''} at {'/'.join(map(str, row))}"
                        for row, n in counts.items())
    return f"{len(pack['draws'])} MLB Live players. Local weights C/B/S/G/D: {weights}."


def instance_id(offer_id):
    return str(int(offer_id) - OFFER_BASE + INSTANCE_BASE)


def receipt(offer):
    return response(ET.Element("purchase", uuid=offer["receipt"], item_type_id=str(PACK_TYPE)))


class PackShop:
    def __init__(self, profile, log):
        self.profile = profile
        self.log = log
        self.pools = [[] for _ in range(5)]
        seen = set()
        for item, (card, _) in profile.catalog.items():
            player = card["roster_player_id"]
            if card.get("series") == "Live" and 0 <= int(card["team_id"]) < 30 and player not in seen:
                self.pools[int(card["rarity_id"])].append(item)
                seen.add(player)

    def offers(self):
        return self.profile.data.get("shop", {}).get("offers", {})

    def available(self, pack):
        return (sum(map(len, self.pools)) >= len(pack["draws"])
                and all(any(weight and pool for weight, pool in zip(weights, self.pools))
                        for weights in pack["draws"]))

    def shelf(self, params):
        products = ET.Element("products")
        if params.get("filter") != "PACKS":
            return response(products)
        state = copy.deepcopy(self.profile.data)
        offers = state.setdefault("shop", {}).setdefault("offers", {})
        for pack in PRODUCTS:
            if not self.available(pack):
                continue
            offer_id = next((key for key, offer in offers.items() if "receipt" not in offer and offer["pack"] == pack),
                            None)
            if offer_id is None:
                if len(offers) >= INSTANCE_BASE - OFFER_BASE - 1:
                    raise DDRequestError("The local pack shelf is full.")
                offer_id = str(OFFER_BASE + len(offers) + 1)
                offers[offer_id] = {"pack": copy.deepcopy(pack)}
            product = ET.SubElement(products, "product", id=offer_id, name=pack["name"],
                                    description=description(pack), texture_name=pack["texture"],
                                    cost=str(pack["cost"]), display_cost=str(pack["cost"]),
                                    time_remaining="0", timed_tab="0", purchase_limit="0", purchase_limit_used="0",
                                    purchase_limit_tab="0", quantity_remaining="2147483647", odds_valid="0")
            ET.SubElement(product, "item_exclusives")
        if len(products):
            self.profile.save(state)
        self.log(f"[show20] pack_shelf filter=PACKS products={len(products)}")
        return response(products)

    def buy(self, params):
        offer_id = str(request_number(params, "product_id", 0, INSTANCE_BASE - 1, OFFER_BASE + 1))
        if request_number(params, "quantity", 0, 1) != 1:
            raise DDRequestError("Buy one pack at a time.")
        offer = self.offers().get(offer_id)
        if offer is None:
            raise DDRequestError("That offer is unavailable. Refresh the pack shelf.")
        item_id = instance_id(offer_id)
        if "receipt" in offer:
            self.log(f"[show20] pack_purchase offer={offer_id} item={item_id} stubs=0 replay=1")
            return receipt(offer)
        price = offer["pack"]["cost"]
        if self.profile.wallet["stubs"] < price:
            raise DDRequestError("Not enough Stubs for this pack.")
        if not self.available(offer["pack"]):
            raise DDRequestError("That pack has too few eligible local cards.")
        state = copy.deepcopy(self.profile.data)
        purchased = state["shop"]["offers"][offer_id]
        purchased["receipt"] = str(uuid.uuid4())
        state["wallet"]["stubs"] -= price
        self.profile.save(state)
        self.log(f"[show20] pack_purchase offer={offer_id} item={item_id} stubs={price} "
                 f"balance={state['wallet']['stubs']} replay=0")
        return receipt(purchased)

    def complete(self, params):
        key = params.get("purchase_uuid")
        if not isinstance(key, str) or not any(row.get("receipt") == key for row in self.offers().values()):
            raise DDRequestError("Unknown local pack receipt.")
        return response()

    def unopened(self, pending=False):
        items = ET.Element("items")
        for offer_id, offer in self.offers().items():
            if "receipt" not in offer or "reveal" in offer:
                continue
            pack = offer["pack"]
            item_id = instance_id(offer_id)
            item = ET.SubElement(items, "item", id=item_id, item_id=item_id, type_id=str(PACK_TYPE),
                                 quantity="1", rarity_id="0", anim_index="0", item_draft_pack_id="0",
                                 name=pack["name"], description=description(pack), texture_name=pack["texture"],
                                 odds_valid="0", no_sell="1", quantity_tab_index="0", is_live_set="0",
                                 has_rank_change="0", in_squad="0")
            ET.SubElement(item, "item_exclusives")
        self.log(f"[show20] pack_list pending={int(pending)} count={len(items)}")
        if pending:
            # A negative winning index keeps the rewards reader from queuing any pack as a card award.
            return response(items, ET.Element("final_result", winning_index="-1" if len(items) else "0",
                                              last_index="0", has_more="false"))
        return response(items)

    def draw(self, pack):
        inventory = self.profile.data["inventory"]
        pools = [[item for item in pool if inventory.get(item, 0) < 999] for pool in self.pools]
        draws = pack["draws"]
        selected = [""] * len(draws)
        # Reserve the constrained slot first, then keep the configured reveal order.
        order = sorted(range(len(draws)), key=lambda index: sum(weight > 0 for weight in draws[index]))
        for slot in order:
            weights = [weight if pool else 0 for weight, pool in zip(draws[slot], pools)]
            if not any(weights):
                raise DDRequestError("There are too few eligible local players to open this pack.")
            rarity = RANDOM.choices(range(5), weights=weights, k=1)[0]
            item = RANDOM.choice(pools[rarity])
            pools[rarity].remove(item)
            selected[slot] = item
        return selected

    def open(self, params):
        item = request_number(params, "item_id", 0, 0x7fffffff, INSTANCE_BASE + 1)
        key = str(item - INSTANCE_BASE + OFFER_BASE)
        offer = self.offers().get(key)
        if offer is None or "receipt" not in offer:
            raise DDRequestError("That pack is unavailable in the local inventory.")
        if "reveal" in offer:
            self.log(f"[show20] pack_open item={item} replay=1")
            return offer["reveal"]
        cards = self.draw(offer["pack"])
        state = copy.deepcopy(self.profile.data)
        inventory = state["inventory"]
        items = ET.Element("items")
        duplicates = 0
        for index, item_id in enumerate(cards, 1):
            card = self.profile.catalog[item_id][0]
            old_quantity = inventory.get(item_id, 0)
            inventory[item_id] = old_quantity + 1
            duplicates += int(old_quantity > 0)
            attrs = squad_face(card, int(card["position"]), index)
            attrs.update(quantity=str(old_quantity + 1), is_new=str(int(old_quantity == 0)), no_sell="1",
                         type_id="0", anim_index="0", quick_sell_value="0", marketplace_best_buy="0",
                         quantity_tab_index="0", legend="0", series_year=card.get("series_year", "2020"),
                         long_position=card.get("display_position", ""), league_logo="", series_texture_name="",
                         has_augment="0", has_matchup="0", has_rank_change="0", sequence="0", seq_level="0",
                         stars="0", new_rank=card.get("rank", "0"), in_squad="0", is_live_set="1")
            ET.SubElement(items, "item", attrs)
        revealed = response(items)
        state["shop"]["offers"][key]["reveal"] = revealed
        self.profile.save(state)
        self.log(f"[show20] pack_open item={item} cards={len(cards)} duplicates={duplicates} replay=0")
        return revealed

    def reply(self, name, params):
        if name in DISABLED_REPLIES:
            return DISABLED_REPLIES[name]
        if name in REFUSALS:
            raise DDRequestError(REFUSALS[name])
        if name == "show_shop_product.view":
            return self.shelf(params)
        if name == "show_shop_product.buy":
            return self.buy(params)
        if name == "show_shop_product.purchase_complete":
            return self.complete(params)
        if name == "inventory.open_pack":
            return self.open(params)
        return self.unopened(pending=name == "inventory.check_pending_items")
